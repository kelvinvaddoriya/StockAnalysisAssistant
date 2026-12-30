"""Tests for FastAPI endpoints (Supabase-disabled path + mocked agent)."""
import sys
import pytest
from unittest.mock import MagicMock
from fastapi.testclient import TestClient

# conftest.py stubs heavy deps before this import
from main import app, require_user  # noqa: E402

# Grab the fake message classes injected by conftest
_lc_messages = sys.modules['langchain_core.messages']
AIMessage = _lc_messages.AIMessage
ToolMessage = _lc_messages.ToolMessage


def _fake_user():
    return {'id': '00000000-0000-0000-0000-000000000001', 'email': 'test@example.com'}


@pytest.fixture
def client():
    import main as m
    m._chat_hits.clear()          # rate-limit counters must not leak between tests
    app.dependency_overrides[require_user] = _fake_user
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()


# ── /api/health ───────────────────────────────────────────────────────────────

def test_desk_smoke_requires_fresh_operator_opt_in(monkeypatch):
    import main
    thread = MagicMock()
    monkeypatch.setattr(main.threading, 'Thread', thread)
    monkeypatch.setattr(main.time, 'time', lambda: 1800000000)
    for value in ('', 'true', '1799999820', '1800000100'):
        monkeypatch.setenv('BOURSE_DESK_CHECK_AT', value)
        main._start_desk_check()
    thread.assert_not_called()
    monkeypatch.setenv('BOURSE_DESK_CHECK_AT', '1799999940')
    main._start_desk_check()
    thread.assert_called_once_with(target=main._check_desk_stream, daemon=True)
    thread.return_value.start.assert_called_once()


def test_desk_smoke_uses_isolated_graph_and_only_checks_synthesis(monkeypatch, caplog):
    import main
    factory = MagicMock()
    monkeypatch.setattr('agents.graph.build_desk_graph', factory)
    monkeypatch.setattr('market_data.get_stock_overview', lambda sym: {'price': 123.45})
    factory.return_value.stream.return_value = [
        (AIMessage('private note'), {'langgraph_node': 'market'}),
        (AIMessage('<content thesys="true">AAPL $123.45</content>'), {'langgraph_node': 'synthesizer'}),
    ]
    with caplog.at_level('INFO'):
        main._check_desk_stream()
    factory.assert_called_once_with()
    assert 'c1=True price_match=True' in caplog.text
    assert 'private note' not in caplog.text and '123.45' not in caplog.text


class TestHealth:
    def test_optional_quote_probe_caches_outage_and_accepts_no_symbol(self, client, monkeypatch):
        import market_data
        from quote_fallback import QuoteUnavailable
        market_data.quote_fallback_healthy.cache_clear()
        quote = MagicMock(side_effect=QuoteUnavailable('outage'))
        monkeypatch.setattr(market_data, 'fallback_quote', quote)
        assert 'quote_fallback' not in client.get('/api/health').json()
        quote.assert_not_called()
        for _ in range(2):
            assert client.get('/api/health?market=1&ticker=TSLA').json()['quote_fallback'] is False
        quote.assert_called_once_with('AAPL')
        market_data.quote_fallback_healthy.cache_clear()

    def test_returns_200(self, client):
        r = client.get('/api/health')
        assert r.status_code == 200

    def test_shallow_probe_does_not_touch_db(self, client):
        # The default path is what Render polls every few seconds — it must stay
        # free of dependency calls.
        data = client.get('/api/health').json()
        assert data['status'] == 'ok'
        assert 'tables' not in data

    def test_db_false_when_no_credentials(self, client):
        data = client.get('/api/health?deep=1').json()
        assert data['db'] is False

    def test_tables_empty_when_no_credentials(self, client):
        data = client.get('/api/health?deep=1').json()
        assert data['tables'] == []

    def test_deep_probe_checks_watchlist_columns_without_reading_rows(self, client, monkeypatch):
        db = MagicMock()
        monkeypatch.setattr('main.db', db)
        assert client.get('/api/health?deep=1').json() == {
            'db': True, 'tables': ['chats', 'messages', 'watchlist'],
        }
        db.table.assert_called_with('watchlist')
        db.table.return_value.select.assert_called_with('user_id,ticker,notes,created_at')
        db.table.return_value.select.return_value.limit.assert_called_with(0)

    def test_missing_watchlist_marks_deep_probe_unhealthy(self, client, monkeypatch):
        db = MagicMock()
        db.table.side_effect = [MagicMock(), MagicMock(), RuntimeError('missing table')]
        monkeypatch.setattr('main.db', db)
        assert client.get('/api/health?deep=1').json() == {
            'db': False, 'tables': ['chats', 'messages'],
        }


# ── /api/chats ────────────────────────────────────────────────────────────────

class TestListChats:
    def test_returns_empty_list_without_db(self, client):
        r = client.get('/api/chats')
        assert r.status_code == 200
        assert r.json() == []


# ── /api/chats/{thread_id} ────────────────────────────────────────────────────

THREAD_UUID = '11111111-1111-4111-8111-111111111111'
OTHER_USER_ID = '99999999-9999-4999-8999-999999999999'


class TestGetChat:
    def test_returns_empty_list_without_db(self, client):
        r = client.get(f'/api/chats/{THREAD_UUID}')
        assert r.status_code == 200
        assert r.json() == []

    def test_non_uuid_thread_id_returns_404(self, client):
        r = client.get('/api/chats/not-a-uuid')
        assert r.status_code == 404


class TestDeleteChat:
    def test_non_uuid_thread_id_returns_404(self, client):
        r = client.delete('/api/chats/not-a-uuid')
        assert r.status_code == 404


# ── /api/chat ─────────────────────────────────────────────────────────────────

CHAT_PAYLOAD = {
    'prompt': {'content': 'What is the price of AAPL?', 'id': 'msg-1', 'role': 'user'},
    'threadId': THREAD_UUID,
    'responseId': 'resp-1',
}


class TestChat:
    @staticmethod
    def _synth(text: str):
        """A 'messages' stream event tagged as the synthesizer (user-facing)."""
        return ('messages', (AIMessage(text), {'langgraph_node': 'synthesizer'}))

    def _mock_desk(self, events):
        """Return a mock desk whose stream() yields the given (mode, payload) events."""
        def _stream(*args, **kwargs):
            for ev in events:
                yield ev

        mock_desk = MagicMock()
        mock_desk.stream.side_effect = _stream
        return mock_desk

    def test_returns_streaming_response(self, client):
        import main as m
        original = m.desk
        m.desk = self._mock_desk([self._synth("Hello "), self._synth("world!")])
        try:
            r = client.post('/api/chat', json=CHAT_PAYLOAD)
            assert r.status_code == 200
            assert 'text/event-stream' in r.headers['content-type']
        finally:
            m.desk = original

    def test_mid_stream_failure_is_surfaced_not_silent(self, client):
        """A dead pooled DB connection used to kill the generator after the 200
        headers were flushed, leaving the user an empty assistant bubble."""
        import main as m
        original = m.desk

        def _boom(*args, **kwargs):
            yield self._synth('Partial answer')
            raise RuntimeError('SSL error: unexpected eof while reading')

        mock_desk = MagicMock()
        mock_desk.stream.side_effect = _boom
        m.desk = mock_desk
        try:
            r = client.post('/api/chat', json=CHAT_PAYLOAD)
            assert r.status_code == 200          # headers already sent — can't 500
            body = r.content.decode()
            assert 'Partial answer' in body      # what streamed before the fault survives
            assert 'hit an error' in body        # and the user is told something broke
        finally:
            m.desk = original

    def test_streams_synthesizer_text(self, client):
        import main as m
        original = m.desk
        m.desk = self._mock_desk([self._synth("Stock "), self._synth("price: "), self._synth("$182")])
        try:
            r = client.post('/api/chat', json=CHAT_PAYLOAD)
            assert b'Stock price: $182' in r.content
        finally:
            m.desk = original

    def test_tool_messages_are_filtered(self, client):
        """ToolMessage tokens should never appear in the response."""
        import main as m
        original = m.desk
        m.desk = self._mock_desk([
            ('messages', (ToolMessage('{"raw": "tool data"}'), {'langgraph_node': 'synthesizer'})),
            self._synth('Clean answer'),
        ])
        try:
            r = client.post('/api/chat', json=CHAT_PAYLOAD)
            assert b'tool data' not in r.content
            assert b'Clean answer' in r.content
        finally:
            m.desk = original

    def test_specialist_tokens_not_streamed(self, client):
        """Only the synthesizer's tokens reach the user; specialist findings don't."""
        import main as m
        original = m.desk
        m.desk = self._mock_desk([
            ('messages', (AIMessage('internal market note'), {'langgraph_node': 'market'})),
            self._synth('Final answer'),
        ])
        try:
            r = client.post('/api/chat', json=CHAT_PAYLOAD)
            assert b'internal market note' not in r.content
            assert b'Final answer' in r.content
        finally:
            m.desk = original

    def test_supervisor_route_emits_status_thinkitems(self, client):
        """When the supervisor picks a route, an ephemeral status line per
        specialist is streamed (and is not part of the saved answer)."""
        import main as m
        original = m.desk
        m.desk = self._mock_desk([
            ('updates', {'supervisor': {'route': ['fundamentals', 'news']}}),
            self._synth('<content thesys="true">done</content>'),
        ])
        try:
            body = client.post('/api/chat', json=CHAT_PAYLOAD).content.decode()
            assert 'ephemeral="true"' in body
            assert 'Analysing fundamentals' in body
            assert 'Checking recent news' in body
            assert 'Pulling market data' not in body   # market wasn't routed
        finally:
            m.desk = original

    def test_rejects_missing_fields(self, client):
        r = client.post('/api/chat', json={'threadId': 'x'})
        assert r.status_code == 422

    def test_xml_wrapper_stripped_before_desk(self, client):
        """C1Chat wraps user content in <content> — the desk should receive plain text."""
        import main as m
        original = m.desk

        received: dict = {}

        def _capture_stream(input_dict, *args, **kwargs):
            received['query'] = input_dict.get('query', '')
            received['messages'] = [getattr(msg, 'content', '') for msg in input_dict.get('messages', [])]
            yield self._synth('ok')

        mock_desk = MagicMock()
        mock_desk.stream.side_effect = _capture_stream
        m.desk = mock_desk

        wrapped_payload = {**CHAT_PAYLOAD, 'prompt': {
            **CHAT_PAYLOAD['prompt'],
            'content': '<content thesys="true">What is AAPL?</content>',
        }}

        try:
            client.post('/api/chat', json=wrapped_payload)
            # Both the query and the HumanMessage handed to the desk must be stripped.
            assert 'What is AAPL?' in received['query']
            assert '<content' not in received['query']
            assert any('What is AAPL?' in c for c in received['messages'])
            assert all('<content' not in c for c in received['messages'])
        finally:
            m.desk = original


# ── /api/chat rate limiting ───────────────────────────────────────────────────

class TestChatRateLimit:

    def _quiet_desk(self):
        desk = MagicMock()
        desk.stream.side_effect = lambda *a, **kw: iter(())
        return desk

    def test_429_after_short_window_limit(self, client, monkeypatch):
        import main as m
        monkeypatch.setattr(m, '_CHAT_LIMITS', ((3, 600), (100, 86_400)))
        monkeypatch.setattr(m, 'desk', self._quiet_desk())
        for _ in range(3):
            assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 200
        r = client.post('/api/chat', json=CHAT_PAYLOAD)
        assert r.status_code == 429
        assert int(r.headers['Retry-After']) > 0
        assert 'Too many enquiries' in r.json()['detail']

    def test_rejected_request_does_not_reach_desk(self, client, monkeypatch):
        import main as m
        monkeypatch.setattr(m, '_CHAT_LIMITS', ((1, 600),))
        desk = self._quiet_desk()
        monkeypatch.setattr(m, 'desk', desk)
        client.post('/api/chat', json=CHAT_PAYLOAD)
        client.post('/api/chat', json=CHAT_PAYLOAD)
        assert desk.stream.call_count == 1        # no tokens spent on the blocked call

    def test_limits_are_per_user(self, client, monkeypatch):
        import main as m
        monkeypatch.setattr(m, '_CHAT_LIMITS', ((1, 600),))
        monkeypatch.setattr(m, 'desk', self._quiet_desk())
        assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 200
        app.dependency_overrides[require_user] = lambda: {'id': 'someone-else', 'email': 'b@example.com'}
        assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 200

    def test_old_hits_expire(self, client, monkeypatch):
        import main as m
        monkeypatch.setattr(m, '_CHAT_LIMITS', ((1, 600),))
        monkeypatch.setattr(m, '_CHAT_WINDOW_MAX', 600)
        monkeypatch.setattr(m, 'desk', self._quiet_desk())
        clock = [1000.0]
        monkeypatch.setattr(m.time, 'monotonic', lambda: clock[0])
        assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 200
        assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 429
        clock[0] += 601
        assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 200


# ── Security, validation, ownership & checkpoint isolation ────────────────────

def _mock_db_with_owner(owner_id: str | None = None, owner_exc: Exception | None = None):
    """Build a minimal Supabase mock supporting chats/messages/auth calls."""
    db = MagicMock()

    def _table(name: str):
        tbl = MagicMock()
        for method in ('select', 'eq', 'order', 'limit', 'delete', 'insert', 'update'):
            getattr(tbl, method).return_value = tbl
        if owner_exc is not None and name == 'chats':
            tbl.execute.side_effect = owner_exc
        elif name == 'chats':
            data = [{'user_id': owner_id, 'id': THREAD_UUID, 'title': 'T', 'updated_at': '2026-01-01'}] if owner_id else []
            tbl.execute.return_value = MagicMock(data=data)
        else:
            tbl.execute.return_value = MagicMock(data=[])
        return tbl

    db.table.side_effect = _table
    return db


class TestSecurityAndValidation:
    def test_security_headers_present(self, client):
        r = client.get('/api/health')
        assert r.headers['x-content-type-options'] == 'nosniff'
        assert r.headers['x-frame-options'] == 'DENY'
        assert r.headers['referrer-policy'] == 'no-referrer'

    def test_oversized_prompt_rejected(self, client):
        payload = {
            **CHAT_PAYLOAD,
            'prompt': {**CHAT_PAYLOAD['prompt'], 'content': 'x' * 8001},
        }
        assert client.post('/api/chat', json=payload).status_code == 422

    def test_empty_stripped_xml_prompt_rejected(self, client):
        payload = {
            **CHAT_PAYLOAD,
            'prompt': {**CHAT_PAYLOAD['prompt'], 'content': '<content thesys="true">   </content>'},
        }
        assert client.post('/api/chat', json=payload).status_code == 422

    def test_non_uuid_thread_id_rejected(self, client):
        payload = {**CHAT_PAYLOAD, 'threadId': 'not-a-uuid'}
        assert client.post('/api/chat', json=payload).status_code == 422

    def test_require_user_hides_raw_auth_exception(self, monkeypatch):
        import main as m
        fake_db = MagicMock()
        fake_db.auth.get_user.side_effect = RuntimeError('secret internal JWT stack trace')
        monkeypatch.setattr(m, 'db', fake_db)
        with TestClient(app) as c:
            r = c.get('/api/chats', headers={'Authorization': 'Bearer bad-token'})
        assert r.status_code == 401
        assert r.json()['detail'] == 'Invalid token'
        assert 'secret internal' not in r.text

    def test_health_deep_hides_db_exceptions(self, client, monkeypatch):
        import main as m
        fake_db = MagicMock()
        fake_db.table.side_effect = RuntimeError('postgres://user:secret@host/db')
        monkeypatch.setattr(m, 'db', fake_db)
        r = client.get('/api/health?deep=1')
        assert r.status_code == 200
        body = r.json()
        assert body['db'] is False
        assert 'chats_error' not in body
        assert 'messages_error' not in body
        assert 'secret' not in r.text

    def test_mid_stream_failure_skips_db_save(self, client, monkeypatch):
        import main as m
        save_mock = MagicMock()
        monkeypatch.setattr(m, '_save_to_db', save_mock)

        def _boom(*args, **kwargs):
            yield ('messages', (AIMessage('Partial'), {'langgraph_node': 'synthesizer'}))
            raise RuntimeError('stream boom')

        mock_desk = MagicMock()
        mock_desk.stream.side_effect = _boom
        monkeypatch.setattr(m, 'desk', mock_desk)

        r = client.post('/api/chat', json=CHAT_PAYLOAD)
        assert r.status_code == 200
        assert save_mock.call_count == 0

    def test_cross_user_access_returns_404(self, client, monkeypatch):
        import main as m
        monkeypatch.setattr(m, 'db', _mock_db_with_owner(owner_id=OTHER_USER_ID))
        assert client.get(f'/api/chats/{THREAD_UUID}').status_code == 404
        assert client.delete(f'/api/chats/{THREAD_UUID}').status_code == 404
        assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 404

    def test_chat_owner_db_error_fails_closed_with_503(self, client, monkeypatch):
        import main as m
        monkeypatch.setattr(m, 'db', _mock_db_with_owner(owner_exc=RuntimeError('db down')))
        assert client.get(f'/api/chats/{THREAD_UUID}').status_code == 503
        assert client.delete(f'/api/chats/{THREAD_UUID}').status_code == 503
        assert client.post('/api/chat', json=CHAT_PAYLOAD).status_code == 503

    def test_delete_chat_purges_checkpoints(self, client, monkeypatch):
        import main as m
        monkeypatch.setattr(m, 'db', _mock_db_with_owner(owner_id=_fake_user()['id']))
        cp = MagicMock()
        monkeypatch.setattr(m, 'checkpointer', cp)
        r = client.delete(f'/api/chats/{THREAD_UUID}')
        assert r.status_code == 200
        assert r.json() == {'ok': True}
        expected_scoped = f"{_fake_user()['id']}:{THREAD_UUID}"
        cp.delete_thread.assert_any_call(expected_scoped)
        cp.delete_thread.assert_any_call(THREAD_UUID)

    def test_chat_scopes_langgraph_thread_id_by_user(self, client, monkeypatch):
        import main as m
        captured = {}

        def _capture(*args, **kwargs):
            captured['config'] = kwargs.get('config')
            yield ('messages', (AIMessage('ok'), {'langgraph_node': 'synthesizer'}))

        mock_desk = MagicMock()
        mock_desk.stream.side_effect = _capture
        monkeypatch.setattr(m, 'desk', mock_desk)

        r = client.post('/api/chat', json=CHAT_PAYLOAD)
        assert r.status_code == 200
        assert captured['config'] == {
            'configurable': {'thread_id': f"{_fake_user()['id']}:{THREAD_UUID}"}
        }


def test_concurrent_first_chats_share_one_graph(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import main
    factory = MagicMock()
    monkeypatch.setattr(main, 'desk', None)
    monkeypatch.setattr('agents.graph.build_desk_graph', factory)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: main._get_desk(), range(4)))
    assert all(graph is factory.return_value for graph in results)
    factory.assert_called_once_with(main.checkpointer)


@pytest.mark.parametrize('path', ['/api/chats', '/api/watchlist'])
def test_first_reads_recover_once_from_disconnect(client, monkeypatch, path):
    import httpx
    import main
    db = MagicMock()
    query = db.table.return_value
    for method in ('select', 'eq', 'order', 'limit'):
        getattr(query, method).return_value = query
    monkeypatch.setattr(main, 'db', db)
    query.execute.side_effect = [httpx.RemoteProtocolError('Server disconnected'), MagicMock(data=[])]
    assert client.get(path).status_code == 200
    assert query.execute.call_count == 2
    query.eq.assert_called_once_with('user_id', _fake_user()['id'])
    query.execute.reset_mock()
    query.execute.side_effect = httpx.ReadError('disconnected')
    assert client.get(path).status_code == 503
    assert query.execute.call_count == 2
    query.execute.reset_mock()
    query.execute.side_effect = RuntimeError('invalid query')
    assert client.get(path).status_code == 503
    query.execute.assert_called_once()
