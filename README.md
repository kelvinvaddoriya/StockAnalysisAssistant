# Bourse

See the [Tender Buyback Tracker guide](docs/BUYBACKS.md) for German issuer coverage, database setup, hourly synchronization, review and calculator assumptions.

A full-stack AI stock-analysis assistant. Ask a question in plain English — a small desk of specialist agents fans out over live market data, a synthesizer merges their findings, and the answer streams back as rich, rendered UI.

> **Looking for how it actually works?** See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — request pipeline, agent graph, auth, data model, hosting topology, CI/CD.

---

## How it works

The backend runs a LangGraph **multi-agent desk** rather than a single agent:

```
supervisor  →  [ fundamentals ‖ news ‖ market ]  →  synthesizer
```

- **Supervisor** (`gpt-4o-mini`) reads the question and routes it to the minimal set of specialists — possibly none, for a greeting or a general concept question.
- **Specialists** are `create_react_agent` ReAct loops, each with its own slice of the `yfinance` toolbelt, running in parallel and writing a findings note to graph state.
- **Synthesizer** (Thesys-routed GPT-5.2) merges the notes, cross-checks the figures, and emits C1 DSL — the renderable UI the frontend draws.

| Tool | Used by | What it does |
|---|---|---|
| `get_stock_price` | market | Current closing price for a ticker |
| `get_historical_stock_price` | market, fundamentals | Price history between two dates |
| `get_company_overview` | fundamentals | Valuation ratios (P/E, EV/EBITDA), margins, ROE, 52w range |
| `get_income_statement` | fundamentals | Annual income statement (revenue, margins, net income) |
| `get_balance_sheet` | fundamentals | Balance sheet data |
| `get_cash_flow` | fundamentals | Annual cash flow statement (operating CF, capex, FCF) |
| `get_dividends` | fundamentals | Dividend rate, yield, payout ratio, payout history |
| `get_insider_and_holders` | fundamentals, news | Major/institutional holders, insider trades, analyst upgrades |
| `get_sec_filings` | fundamentals | Recent SEC filings (`10-K`, `10-Q`, `8-K`) with EDGAR links |
| `get_analyst_forecast` | news, market | Analyst price targets, consensus ratings, EPS/revenue estimates |
| `get_stock_news` | news | Recent news articles |

The default synthesizer is `c1/openai/gpt-5.2/v-20251230` for the installed C1 SDK.
Set `SYNTHESIZER_MODEL` to choose another compatible model. Retired GPT-5 routes
use the default. If C1 reports an unavailable model, the desk retries in plain
text using its existing OpenAI specialist model.

If Yahoo's full profile is unavailable, the backend uses regular-session
metadata from price history, then CNBC and Nasdaq for US stocks and the direct Yahoo
chart feed. These sources provide regular-session quotes
with limited metadata. The profile labels the source and leaves missing
fundamentals blank. A temporary outage returns HTTP 503 for the overview.
Use `/api/health?market=1` to check the fallback from the deployed server.
It tests AAPL and reports only a boolean, cached for five minutes even on failure.

For a billable deployment test, an operator can set `BOURSE_DESK_CHECK_AT`
to the current Unix time in seconds immediately before a single-instance deploy.
Each process starting within three minutes runs one synthetic AAPL question
in the background without saving a chat or checkpoint. Clear the variable
after deployment. Look for `Desk smoke check` in the logs for the streamed
character count, C1 markup check and comparison against the overview price.

Only synthesizer tokens reach the browser; specialist chatter and tool JSON are filtered out and surfaced as ephemeral "Analysing fundamentals…" status lines. Multi-turn context lives in a LangGraph checkpointer — Postgres-backed in production, in-memory locally.

The frontend is a React 19 + TypeScript SPA (Vite) built around the [`@thesysai/genui-sdk`](https://www.thesys.dev/) `C1Chat` component. Auth and chat history are backed by Supabase.

---

## Tech stack

**Backend**
- Python 3.11 · FastAPI + Uvicorn (port `8888`), SSE streaming
- LangGraph `StateGraph` — supervisor / specialists / synthesizer
- Two model tiers: Thesys-routed GPT-5.2 (synthesizer) + OpenAI `gpt-4o-mini` (supervisor, specialists)
- `yfinance` — market data
- Supabase (`service_role`) — auth verification + chat persistence
- `langgraph-checkpoint-postgres` — durable conversation memory

**Frontend**
- React 19 + TypeScript, Vite (port `3000`, proxies `/api/*` → `localhost:8888`)
- `@thesysai/genui-sdk` — streaming chat UI
- `@supabase/supabase-js` — login/signup direct from the browser
- Vitest + Testing Library

**Hosting** — Render (backend), Vercel (frontend), Supabase (auth + Postgres). All free tier.

---

## Project structure

```
StockAnalysisAssistant/
├── backend/
│   ├── main.py              # FastAPI app, auth, SSE endpoint, persistence
│   ├── agents/
│   │   ├── graph.py         # StateGraph wiring + fan-out edges
│   │   ├── supervisor.py    # Cheap router → `route` in state
│   │   ├── specialists.py   # ReAct sub-agents + per-domain tool slices
│   │   ├── synthesizer.py   # Merge + self-check → C1 DSL
│   │   ├── tools.py         # yfinance tools
│   │   ├── prompts.py       # System prompts
│   │   ├── models.py        # Two-tier model clients / API keys
│   │   └── state.py         # DeskState TypedDict
│   ├── tests/               # pytest (42 tests, desk + DB mocked)
│   ├── requirements.txt     # Also pyproject.toml + uv.lock (uv is the prod path)
│   └── pytest.ini
├── frontend/
│   ├── src/
│   │   ├── App.tsx          # Auth routing (login vs chat)
│   │   ├── ChatPage.tsx     # Sidebar, theme, C1Chat
│   │   ├── LoginPage.tsx    # Login / register
│   │   ├── SettingsPage.tsx # Profile (display name, avatar)
│   │   ├── chatApi.ts       # processMessage for C1Chat → POST /api/chat
│   │   ├── supabase.ts      # Supabase client + authedFetch
│   │   ├── utils.ts
│   │   └── __tests__/       # vitest
│   ├── vite.config.ts
│   └── package.json
├── supabase/migrations/     # chats + messages tables, RLS policies
├── docs/ARCHITECTURE.md
├── render.yaml              # Backend service definition (Render blueprint)
└── .github/workflows/python-app.yml
```

---

## Setup

### Prerequisites

- Python 3.11+
- Node.js 18+
- A Thesys API key and an OpenAI API key
- A Supabase project (optional locally — without it, auth and chat history are disabled)

### Backend

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux

pip install -r requirements.txt
python main.py                # http://localhost:8888
```

With live reload:

```bash
uvicorn main:app --host 0.0.0.0 --port 8888 --reload
```

With [uv](https://github.com/astral-sh/uv) — this is what Render uses, and it installs from the lockfile:

```bash
cd backend
uv sync --frozen
uv run python main.py
```

### Frontend

```bash
cd frontend
npm install
npm run dev                   # http://localhost:3000
```

### Environment variables

`backend/.env`:

```
OPENAI_API_KEY=sk-th-...        # Thesys-routed key — synthesizer
DESK_OPENAI_API_KEY=sk-proj-... # Real OpenAI key — supervisor + specialists
SUPABASE_URL=...                # optional locally
SUPABASE_KEY=...                # service_role JWT — never ship to the browser
```

Root `.env` (Vite reads it via `envDir: '..'`):

```
VITE_SUPABASE_URL=...
VITE_SUPABASE_ANON_KEY=...      # public anon key, baked into the bundle
```

Production-only vars (`DATABASE_URL`, `ALLOWED_ORIGINS`, `VITE_API_BASE`) are set in the Render and Vercel dashboards and are deliberate no-ops locally. Full table in [`docs/ARCHITECTURE.md` §8](docs/ARCHITECTURE.md).

> The two keys are not interchangeable. `OPENAI_API_KEY` must be the Thesys key; relying on the default env lookup for the specialists would grab it and 401 against OpenAI — hence the separate `DESK_OPENAI_API_KEY`.

---

## API

All `/api/chat*`, `/api/market/*`, `/api/stocks/*`, and `/api/watchlist*` endpoints require `Authorization: Bearer <supabase access_token>`.

| Endpoint | Purpose |
|---|---|
| `POST /api/chat` | Send a message, receive an SSE stream |
| `GET /api/chats` | List the caller's threads |
| `GET /api/chats/{thread_id}` | Fetch one thread's messages |
| `DELETE /api/chats/{thread_id}` | Delete a thread |
| `GET /api/market/search` | Search tickers / company names |
| `GET /api/market/movers` | Preset movers (`day_gainers`, `day_losers`, `most_actives`, …) |
| `GET /api/market/screener` | Custom EquityQuery stock screener |
| `GET /api/market/compare` | Compare 2–4 tickers with normalized `%` series |
| `GET /api/market/discover` | Market briefings feed with follow-up questions |
| `GET /api/stocks/{ticker}/overview` | Company profile, live quote, valuation ratios, margins |
| `GET /api/stocks/{ticker}/chart` | Historical OHLCV series (`1d`–`5y`) |
| `GET /api/stocks/{ticker}/history` | Up/down days, turnover stats, and OHLCV history table |
| `GET /api/stocks/{ticker}/financials` | Income, balance sheet, cash flow (`annual`/`quarterly`) |
| `GET /api/stocks/{ticker}/forecast` | Analyst price targets, consensus, EPS/revenue estimates |
| `GET /api/stocks/{ticker}/holders` | Major/institutional holders, insider trades, upgrades |
| `GET /api/stocks/{ticker}/filings` | Recent SEC filings with EDGAR links |
| `GET /api/stocks/{ticker}/dividends` | Dividend metrics and cash payout history |
| `GET /api/stocks/{ticker}/news` | Recent compacted news items |
| `GET / POST / DELETE /api/watchlist` | Manage user's saved stock watchlist |
| `GET /api/health` | Liveness (unauthenticated). `?deep=1` also probes Supabase |

**`POST /api/chat` request body:**

```json
{
  "prompt": {
    "content": "What is the current price of AAPL?",
    "id": "<client-generated-id>",
    "role": "user"
  },
  "threadId": "<thread-id>",
  "responseId": "<response-id>"
}
```

**Response:** `text/event-stream`. Interactive docs: [http://localhost:8888/docs](http://localhost:8888/docs)

---

## Tests

```bash
cd backend && pytest           # 42 tests — desk graph and DB are mocked
cd frontend && npm run test    # vitest
```

## Frontend scripts

```bash
npm run dev            # Dev server on :3000
npm run build          # tsc -b + production build
npm run preview        # Preview the production build
npm run lint           # ESLint
npm run test           # Vitest (single run)
npm run test:coverage  # Vitest with coverage
```

---

## Deployment

Push to `main` — Render and Vercel both auto-deploy from their own Git integrations, so no cloud credentials live in CI.

| What | Where | Config |
|---|---|---|
| Backend | Render web service (`bourse-backend`, frankfurt) | `render.yaml`; secrets in the Render dashboard |
| Frontend | Vercel (Hobby, root dir `frontend/`) | Vercel dashboard |
| Auth + DB | Supabase | `supabase/migrations/` |

When both Supabase and `DATABASE_URL` are configured, point them at the same project.
On startup the backend runs `supabase/migrations/20261208000000_create_watchlist.sql`
in a transaction if `public.watchlist` is missing. It skips existing tables and
doesn't update the Supabase CLI migration history. Check `GET /api/health?deep=1`
for `db: true` and all three tables (`chats`, `messages`, `watchlist`).

GitHub Actions ([`python-app.yml`](.github/workflows/python-app.yml)) runs flake8 + pytest on `backend/` and vitest on `frontend/` for every push and PR to `main`. It has no deploy rights. The frontend build is not duplicated there — Vercel builds every push and is the gate for that.

Two things worth knowing before you touch deployment: the free Render tier spins down after ~15 minutes idle, so the first request after a lull pays a 30–60s cold start — [`keep-warm.yml`](.github/workflows/keep-warm.yml) pings `/api/health` roughly every 7–8 minutes on a best-effort schedule, which uses most of the 750 free instance-hours a month; and Vercel preview deployments get unique URLs that aren't in the backend's `ALLOWED_ORIGINS`, so they'll fail CORS. See [`docs/ARCHITECTURE.md` §6–§7](docs/ARCHITECTURE.md).
