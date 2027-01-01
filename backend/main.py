import re
import os
import html
import time
import atexit
import logging
import threading
from contextlib import asynccontextmanager
from collections import defaultdict, deque
from datetime import datetime, timezone
from uuid import UUID

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

import uvicorn
from fastapi import FastAPI, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from supabase import create_client, Client as SupabaseClient

# The multi-agent "analyst desk" — supervisor → specialists → synthesizer.
from agents.state import SUPERVISOR, SYNTHESIZER
from buybacks.api import router as buybacks_router
from buybacks.setup import install as install_buybacks
from db_reads import execute_select
from market_data import quote_fallback_healthy
from routes_market import create_market_router

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
log = logging.getLogger(__name__)

load_dotenv()

# ---------------------------------------------------------------------------
# Supabase — optional; if env vars are absent the app runs without persistence
# ---------------------------------------------------------------------------
_sb_url = os.getenv('SUPABASE_URL', '')
_sb_key = os.getenv('SUPABASE_KEY', '')
if _sb_url and _sb_key:
    db: SupabaseClient | None = create_client(_sb_url, _sb_key)
    log.info('Supabase connected: %s', _sb_url)
else:
    db = None
    log.warning('SUPABASE_URL / SUPABASE_KEY not set — chat history disabled')


@asynccontextmanager
async def lifespan(app):
    stop = threading.Event()
    if _db_url and len(os.getenv('BUYBACK_SYNC_TOKEN', '')) >= 32:
        from buybacks.sync import keep_current
        threading.Thread(target=keep_current, args=(_pool, stop), daemon=True, name='buyback-sync').start()
    try:
        yield
    finally:
        stop.set()


app = FastAPI(lifespan=lifespan)


def _clean_origin(raw: str) -> str:
    # Dashboard paste artifacts: surrounding quotes and a trailing slash both
    # produce a value that silently never matches, since CORS compares origins
    # byte-for-byte. Normalise rather than fail closed with no explanation.
    return raw.strip().strip('"').strip("'").rstrip('/')


_extra_origins = [c for o in os.getenv('ALLOWED_ORIGINS', '').split(',') if (c := _clean_origin(o))]
_origins = ["http://localhost:3000", "http://127.0.0.1:3000"] + _extra_origins
# Logged so a CORS failure can be diagnosed from the deploy log alone.
log.info('CORS allowlist: %s', _origins)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=['GET', 'POST', 'DELETE', 'OPTIONS'],
    allow_headers=['Authorization', 'Content-Type'],
)


@app.middleware('http')
async def _security_and_timing(request: Request, call_next):
    """Attach security headers and Timing-Allow-Origin for allowlisted origins.

    Now that the SPA and API are on different origins, responseStart/transferSize
    are zeroed out in the browser unless the response opts in. Without this you
    cannot tell a slow server from a proxy buffering the SSE stream — the symptom
    looks identical from the client. Scoped to allowlisted origins only.
    """
    response = await call_next(request)
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    origin = _clean_origin(request.headers.get('origin', ''))
    if origin and origin in _origins:
        response.headers['Timing-Allow-Origin'] = origin
    return response

# ---------------------------------------------------------------------------
# Analyst desk (multi-agent graph)
# ---------------------------------------------------------------------------
# Per-thread conversation memory lives in this checkpointer keyed on thread_id.
# It has to outlive the process: Render's free tier spins the service down after
# 15 minutes idle, and an in-process saver would drop the agent's context every
# time that happens — the user would still see their chat history (that comes
# from Supabase) but the desk would answer follow-ups with no memory of them.
# Falls back to in-memory when DATABASE_URL is unset, which keeps local dev and
# the test suite working without a database.
_db_url = os.getenv('DATABASE_URL', '')
if _db_url:
    from psycopg_pool import ConnectionPool
    from langgraph.checkpoint.postgres import PostgresSaver
    from watchlist_schema import ensure_watchlist

    # Supabase's pooler runs pgbouncer in transaction mode, which cannot hold
    # server-side prepared statements across checkouts — hence prepare_threshold=0.
    _pool = ConnectionPool(
        conninfo=_db_url,
        max_size=5,
        kwargs={'autocommit': True, 'prepare_threshold': 0},
        open=True,                # explicit: implicit opening is deprecated
        # Supabase's pooler hangs up on idle connections, and Render's free tier
        # leaves the service idle for long stretches. Without `check` (which
        # defaults to None — no validation) the pool happily hands out a dead
        # socket and the next chat dies mid-stream with
        # "SSL error: unexpected eof while reading".
        check=ConnectionPool.check_connection,
        max_idle=120,             # recycle well before the pooler drops us
        max_lifetime=1800,
    )
    checkpointer = PostgresSaver(_pool)
    checkpointer.setup()          # idempotent — creates the checkpoint tables
    # setup() creates them in `public` with RLS off, exposing them to the Data API.
    # RLS with no policies denies anon/authenticated; we connect as the owner, so
    # we bypass it. Idempotent, so it's safe on every boot.
    with _pool.connection() as _conn:
        for _t in ('checkpoint_migrations', 'checkpoints', 'checkpoint_blobs', 'checkpoint_writes'):
            _conn.execute(f'ALTER TABLE IF EXISTS public.{_t} ENABLE ROW LEVEL SECURITY')
        log.info('Tender tables protected, admin enabled=%s', install_buybacks(_conn))
        if db is not None and ensure_watchlist(_conn):
            log.info('Watchlist migration committed with RLS, four policies and service_role access')
    log.info('Checkpointer: Postgres')

    # Render sends SIGTERM on every spin-down and redeploy; uvicorn exits cleanly
    # on it, so atexit fires and the pool's worker threads shut down quietly.
    atexit.register(_pool.close)
else:
    checkpointer = InMemorySaver()
    log.warning('DATABASE_URL not set — agent memory is in-process and will not survive a restart')

# Keep the AI SDKs and graph compilation off the path to liveness. Concurrent
# first chats still share one graph and the existing persistent checkpointer.
desk = None
_desk_lock = threading.Lock()


def _get_desk():
    global desk
    with _desk_lock:
        if desk is None:
            from agents.graph import build_desk_graph
            desk = build_desk_graph(checkpointer)
        return desk


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------
MAX_PROMPT_CHARS = 8000


class PromptObject(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    id: str = Field(max_length=128)
    role: str = Field(max_length=32)


class RequestObject(BaseModel):
    prompt: PromptObject
    threadId: str
    responseId: str = Field(max_length=128)

    @field_validator('threadId')
    @classmethod
    def _thread_id_must_be_uuid(cls, v: str) -> str:
        try:
            UUID(v)
        except (ValueError, AttributeError, TypeError):
            raise ValueError('threadId must be a UUID')
        return v


# ---------------------------------------------------------------------------
# Title extraction helper
# ---------------------------------------------------------------------------
_COMMON = {'A', 'I', 'AT', 'BY', 'IN', 'ON', 'OF', 'TO', 'AN', 'IT', 'OR', 'DO', 'US', 'MY', 'ME', 'IS'}


def extract_text(content) -> str:
    """Normalise a single token.content for streaming — returns the raw string chunk."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(
            b if isinstance(b, str) else (b.get('text') or b.get('content') or '')
            for b in content
        )
    return str(content) if content else ''


# Ephemeral status lines shown while the desk works. C1Chat renders
# <thinkitem ephemeral> live during streaming and drops it from the saved
# message, so these never get persisted (we also keep them out of `chunks`).
_STATUS = {
    'fundamentals': 'Analysing fundamentals',
    'news': 'Checking recent news',
    'market': 'Pulling market data',
}


def thinkitem(title: str) -> str:
    """Wrap a status line as a thesys ephemeral think-item."""
    return (
        f'<thinkitem ephemeral="true">'
        f'<thinkitemtitle>{html.escape(title)}</thinkitemtitle>'
        f'</thinkitem>'
    )


_XML_WRAPPER = re.compile(r'<content[^>]*>(.*?)</content>', re.DOTALL | re.IGNORECASE)


def strip_thesys_xml(text: str) -> str:
    """C1Chat wraps messages as <content thesys="true">…</content> — extract the inner text."""
    m = _XML_WRAPPER.search(text)
    return m.group(1).strip() if m else text.strip()


def extract_title(text: str) -> str:
    # $NVDA or $AAPL style
    tickers = re.findall(r'\$([A-Z]{1,5})\b', text)
    if not tickers:
        # bare uppercase 2-5 char words that look like tickers
        tickers = [w for w in re.findall(r'\b([A-Z]{2,5})\b', text) if w not in _COMMON]
    if tickers:
        seen, unique = set(), []
        for t in tickers:
            if t not in seen:
                seen.add(t)
                unique.append(t)
            if len(unique) == 3:
                break
        return ' · '.join(unique)
    return text[:52].strip() + ('…' if len(text) > 52 else '')


# ---------------------------------------------------------------------------
# Auth & validation helpers
# ---------------------------------------------------------------------------

def require_user(authorization: str | None = Header(default=None)) -> dict:
    """Validate the Supabase access token on the Authorization header and
    return the authenticated user. Raises 401 if missing/invalid."""
    if not db:
        raise HTTPException(status_code=503, detail='Auth backend unavailable')
    if not authorization or not authorization.lower().startswith('bearer '):
        raise HTTPException(status_code=401, detail='Missing bearer token')
    token = authorization.split(' ', 1)[1].strip()
    try:
        result = db.auth.get_user(token)
    except Exception as e:
        log.warning('Token validation failed: %s', e)
        raise HTTPException(status_code=401, detail='Invalid token')
    user = getattr(result, 'user', None)
    if not user or not user.id:
        raise HTTPException(status_code=401, detail='Invalid token')
    return {'id': user.id, 'email': user.email}


def _require_valid_thread_id(thread_id: str) -> None:
    """Path-param counterpart of RequestObject.threadId; returns 404 on non-UUID."""
    try:
        UUID(thread_id)
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=404, detail='Chat not found')


def _checkpoint_thread_id(user_id: str, thread_id: str) -> str:
    """Namespace LangGraph checkpoints per user to prevent cross-user leaks."""
    return f'{user_id}:{thread_id}'


def _delete_checkpoints(thread_id: str, user_id: str) -> None:
    """Purge LangGraph checkpoint state when a thread is deleted."""
    delete_fn = getattr(checkpointer, 'delete_thread', None)
    if not callable(delete_fn):
        return
    for key in (_checkpoint_thread_id(user_id, thread_id), thread_id):
        try:
            delete_fn(key)
        except Exception as e:
            log.error('Delete checkpoint failed for %s: %s', key, e)


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------
# Every /api/chat call spends real OpenAI + Thesys tokens, and anyone can sign
# up. Without a cap, one account (or one script) can drain the API budget.
#
# In-process on purpose: the service runs as a single Render instance, so a
# dict is authoritative. The cost is that counters reset on restart, which
# only ever errs in the user's favour. Move this to Postgres/Redis if the
# service is ever scaled to more than one instance.
_CHAT_LIMITS = (
    (int(os.getenv('CHAT_LIMIT_PER_10_MIN', '20')), 600),
    (int(os.getenv('CHAT_LIMIT_PER_DAY', '150')), 86_400),
)
_CHAT_WINDOW_MAX = max(w for _, w in _CHAT_LIMITS)
_chat_hits: dict[str, deque[float]] = defaultdict(deque)
_chat_hits_lock = threading.Lock()


def _prune_stale_rate_entries(now: float) -> None:
    """Evict user keys whose most recent request is older than the max window."""
    stale = [uid for uid, q in _chat_hits.items() if not q or now - q[-1] >= _CHAT_WINDOW_MAX]
    for uid in stale:
        del _chat_hits[uid]


def _check_chat_rate(user_id: str) -> None:
    """Record one chat request for user_id, or raise 429 if a limit is hit."""
    now = time.monotonic()
    with _chat_hits_lock:
        if len(_chat_hits) > 500:
            _prune_stale_rate_entries(now)
        hits = _chat_hits[user_id]
        while hits and now - hits[0] >= _CHAT_WINDOW_MAX:
            hits.popleft()
        for limit, window in _CHAT_LIMITS:
            in_window = [t for t in hits if now - t < window]
            if len(in_window) >= limit:
                retry_after = int(window - (now - in_window[0])) + 1
                log.warning('Rate limit hit — user=%s limit=%d/%ds', user_id, limit, window)
                raise HTTPException(
                    status_code=429,
                    detail=f'Too many enquiries. Please try again in {_human_wait(retry_after)}.',
                    headers={'Retry-After': str(retry_after)},
                )
        hits.append(now)


def _human_wait(seconds: int) -> str:
    if seconds < 90:
        return f'{seconds} seconds'
    if seconds < 5400:
        return f'{round(seconds / 60)} minutes'
    return f'{round(seconds / 3600)} hours'


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get('/api/health')
def health(deep: int = 0, market: bool = False):
    """Liveness by default, database with ?deep=1, fixed quote probe with ?market=1.

    Render polls this every few seconds. Probing Supabase on every poll cost
    roughly 34k needless REST queries a day and told us nothing the process
    being up didn't already — the probe is opt-in now.
    """
    checks_extra = {'quote_fallback': quote_fallback_healthy('AAPL')} if market else {}
    if not deep:
        return {'status': 'ok', 'db_configured': db is not None, **checks_extra}

    status = {'db': False, 'tables': [], **checks_extra}
    if db:
        checks = {
            'chats': 'id',
            'messages': 'id',
            'watchlist': 'user_id,ticker,notes,created_at',
        }
        for table, columns in checks.items():
            try:
                db.table(table).select(columns).limit(0).execute()
                status['tables'].append(table)
            except Exception:
                log.error('Health check failed for %s', table)
        status['db'] = len(status['tables']) == len(checks)
    return status


@app.get('/api/chats')
def list_chats(user: dict = Depends(require_user)):
    if not db:
        return []
    try:
        result = execute_select(
            db.table('chats')
            .select('id, title, updated_at')
            .eq('user_id', user['id'])
            .order('updated_at', desc=True)
            .limit(50)
        )
        return [
            {'thread_id': r['id'], 'title': r['title'], 'updated_at': r['updated_at']}
            for r in result.data
        ]
    except Exception as e:
        log.error('List chats failed for user %s: %s', user['id'], e)
        raise HTTPException(status_code=503, detail='Database temporarily unavailable')


def _chat_owner(thread_id: str) -> str | None:
    """Return the user_id of the chat, or None if it doesn't exist."""
    result = db.table('chats').select('user_id').eq('id', thread_id).limit(1).execute()
    return result.data[0]['user_id'] if result.data else None


def _resolve_chat_owner(thread_id: str) -> str | None:
    """Fail-closed owner lookup for HTTP handlers."""
    try:
        return _chat_owner(thread_id)
    except Exception as e:
        log.error('Owner lookup failed for thread %s: %s', thread_id, e)
        raise HTTPException(status_code=503, detail='Database temporarily unavailable')


@app.delete('/api/chats/{thread_id}')
def delete_chat(thread_id: str, user: dict = Depends(require_user)):
    _require_valid_thread_id(thread_id)
    if not db:
        return {'ok': False, 'error': 'no db'}
    if _resolve_chat_owner(thread_id) != user['id']:
        raise HTTPException(status_code=404, detail='Chat not found')
    try:
        # messages cascade-delete via FK, but be explicit
        db.table('messages').delete().eq('chat_id', thread_id).execute()
        db.table('chats').delete().eq('id', thread_id).eq('user_id', user['id']).execute()
        _delete_checkpoints(thread_id, user['id'])
        log.info('Deleted thread %s for user %s', thread_id, user['id'])
        return {'ok': True}
    except Exception as e:
        log.error('Delete thread failed: %s', e)
        raise HTTPException(status_code=500, detail='Failed to delete chat')


@app.get('/api/chats/{thread_id}')
def get_chat(thread_id: str, user: dict = Depends(require_user)):
    _require_valid_thread_id(thread_id)
    if not db:
        return []
    if _resolve_chat_owner(thread_id) != user['id']:
        raise HTTPException(status_code=404, detail='Chat not found')
    try:
        result = (
            db.table('messages')
            .select('role, content')
            .eq('chat_id', thread_id)
            .order('created_at')
            .execute()
        )
        return result.data
    except Exception as e:
        log.error('Get chat failed for thread %s: %s', thread_id, e)
        raise HTTPException(status_code=503, detail='Database temporarily unavailable')


def _ensure_chat_row(thread_id: str, user_id: str, user_content: str, ts: str) -> bool:
    """Create or touch the parent chat row, returning False if ownership fails."""
    try:
        existing_owner = _chat_owner(thread_id)
    except Exception as e:
        log.error('DB owner check failed during save for thread %s: %s', thread_id, e)
        return False

    if existing_owner is None:
        try:
            db.table('chats').insert({
                'id': thread_id,
                'title': extract_title(user_content),
                'updated_at': ts,
                'user_id': user_id,
            }).execute()
            return True
        except Exception as e:
            log.error('DB create chat failed: %s', e)
            return False

    if existing_owner != user_id:
        log.warning('Refusing to write to thread %s — owned by %s, request from %s',
                    thread_id, existing_owner, user_id)
        return False

    try:
        db.table('chats').update({'updated_at': ts}).eq('id', thread_id).eq('user_id', user_id).execute()
    except Exception as e:
        log.error('DB touch chat failed: %s', e)
    return True


def _insert_message(thread_id: str, role: str, content: str) -> bool:
    """Insert a single chat message row, logging errors instead of raising."""
    try:
        db.table('messages').insert({'chat_id': thread_id, 'role': role, 'content': content}).execute()
        return True
    except Exception as e:
        log.error('DB save %s msg failed: %s', role, e)
        return False


def _save_to_db(thread_id: str, user_id: str, user_content: str, assistant_content: str):
    """Runs in background after streaming completes."""
    if not db:
        return
    ts = datetime.now(timezone.utc).isoformat()
    # Decode any HTML entities the model may have streamed (e.g. &quot; → ")
    # but preserve the full thesys component JSON so C1ChatViewer can render it.
    clean = html.unescape(assistant_content).strip() if assistant_content else ''
    log.info('Saving thread %s — assistant response: %d characters', thread_id, len(clean))

    if not _ensure_chat_row(thread_id, user_id, user_content, ts):
        return
    _insert_message(thread_id, 'user', user_content)
    if clean and _insert_message(thread_id, 'assistant', clean):
        log.info('Thread %s saved OK', thread_id)


def _route_thinkitems(payload: dict):
    """Yield ephemeral think-item strings for the specialists picked by supervisor."""
    supervisor_update = payload.get(SUPERVISOR)
    if not supervisor_update:
        return
    for name in supervisor_update.get('route') or []:
        title = _STATUS.get(name)
        if title:
            yield thinkitem(title)


def _extract_synth_text(payload) -> str:
    """Return user-facing synthesizer token text, filtering specialists and tools."""
    token, meta = payload
    if meta.get('langgraph_node') != SYNTHESIZER or isinstance(token, ToolMessage):
        return ''
    return extract_text(token.content)


def _stream_desk_events(user_content: str, config: dict, chunks: list[str], stream_ok: list[bool],
                        thread_id: str, user_id: str):
    """Stream supervisor think-items and synthesizer tokens, guarding mid-stream faults."""
    try:
        for mode, payload in _get_desk().stream(
            {'query': user_content, 'messages': [HumanMessage(user_content)]},
            stream_mode=['updates', 'messages'],
            config=config,
        ):
            if mode == 'updates':
                yield from _route_thinkitems(payload)
                continue
            text = _extract_synth_text(payload)
            if text:
                chunks.append(text)
                yield text
        stream_ok[0] = True
    except Exception:
        log.exception('Desk stream failed — thread=%s user=%s', thread_id, user_id)
        # Deliberately not appended to `chunks`: this must not be persisted as
        # if it were the assistant's answer.
        yield '\n\n_The analyst desk hit an error generating this answer. Please try again._'


@app.post('/api/chat')
def chat(request: RequestObject, background_tasks: BackgroundTasks, user: dict = Depends(require_user)):
    thread_id = request.threadId
    user_content = strip_thesys_xml(request.prompt.content)
    if not user_content:
        raise HTTPException(status_code=422, detail='Prompt content must not be empty')

    # Block before spending tokens if the thread exists and isn't theirs.
    if db:
        owner = _resolve_chat_owner(thread_id)
        if owner is not None and owner != user['id']:
            raise HTTPException(status_code=404, detail='Chat not found')

    _check_chat_rate(user['id'])

    log.info('Chat request received (%d characters)', len(user_content))

    config = {'configurable': {'thread_id': _checkpoint_thread_id(user['id'], thread_id)}}
    chunks: list[str] = []
    stream_ok = [False]

    # Closure captures `chunks` and `stream_ok` by reference.
    # BackgroundTasks runs AFTER StreamingResponse is fully sent,
    # so both are complete by then. Skip saving on stream error/disconnect.
    def save():
        if stream_ok[0] and chunks:
            _save_to_db(thread_id, user['id'], user_content, ''.join(chunks))

    background_tasks.add_task(save)

    return StreamingResponse(
        _stream_desk_events(user_content, config, chunks, stream_ok, thread_id, user['id']),
        media_type='text/event-stream',
        # X-Accel-Buffering tells nginx-based proxies (Render's included) not to
        # buffer the stream. Replaces the EB-only .platform/nginx override.
        headers={
            'Cache-Control': 'no-cache, no-transform',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
        },
    )


app.include_router(create_market_router(require_user, lambda: db))
app.include_router(buybacks_router(require_user, _pool if _db_url else None))


def _check_desk_stream():
    """Run a fixed synthetic turn without a user, DB writes or a checkpointer."""
    from agents.graph import build_desk_graph
    from market_data import get_stock_overview
    try:
        question = 'What is the latest AAPL regular-session price in USD? Give just the symbol and price.'
        quote = get_stock_overview('AAPL')
        stream = build_desk_graph().stream(
            {'query': question, 'messages': [HumanMessage(question)]}, stream_mode='messages',
        )
        answer = ''.join(_extract_synth_text(event) for event in stream)
        numbers = re.findall(r'\b\d+(?:\.\d+)?\b', answer)
        matched = bool(quote and any(abs(float(n) - quote['price']) < 0.005 for n in numbers))
        log.info('Desk smoke check: characters=%d c1=%s price_match=%s',
                 len(answer), '<content' in answer and 'thesys' in answer, matched)
    except Exception as exc:
        log.error('Desk smoke check failed (%s)', type(exc).__name__)


def _start_desk_check():
    # Explicit operator opt-in for one deployment. Ignore stale configuration
    # on subsequent cold starts. Never run this billable test via an HTTP route.
    requested = os.getenv('BOURSE_DESK_CHECK_AT', '')
    if re.fullmatch(r'[0-9]{10}', requested) and 0 <= time.time() - int(requested) < 180:
        threading.Thread(target=_check_desk_stream, daemon=True).start()


_start_desk_check()


if __name__ == '__main__':
    uvicorn.run(app, host='0.0.0.0', port=8888)
