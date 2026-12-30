"""Tests for market_data.py, expanded AI tools, and market/watchlist REST endpoints."""
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pandas as pd
import pytest
import yfinance as yf

import market_data
from agents.tools import (
    get_analyst_forecast,
    get_cash_flow,
    get_company_overview,
    get_dividends,
    get_income_statement,
    get_insider_and_holders,
    get_sec_filings,
    get_stock_news,
)
from main import app, require_user


def _fake_user():
    return {'id': '00000000-0000-0000-0000-000000000001', 'email': 'test@example.com'}


@pytest.fixture(autouse=True)
def _clear_caches(monkeypatch):
    monkeypatch.setattr(market_data, "fallback_quote", lambda ticker, **kwargs: None)
    market_data.clear_all_caches()


@pytest.fixture
def client():
    app.dependency_overrides[require_user] = _fake_user
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()


def _fake_df(columns, index, matrix):
    """Minimal pandas-like DataFrame stub for offline statement tests."""
    df = MagicMock()
    df.empty = False
    df.columns = columns
    df.index = index
    loc = MagicMock()
    loc.__getitem__.side_effect = lambda key: matrix[key[0]][key[1]]
    df.loc = loc
    return df


# ── market_data helpers & functions ──────────────────────────────────────────

class TestMarketData:
    def test_clean_num_filters_nan_inf_and_bool(self):
        assert market_data._clean_num(None) is None
        assert market_data._clean_num(True) is None
        assert market_data._clean_num(float('nan')) is None
        assert market_data._clean_num(float('inf')) is None
        assert market_data._clean_num(12.5) == 12.5
        assert market_data._clean_num(10) == 10

    def test_df_to_table_orders_newest_first_and_drops_empty_rows(self):
        df = _fake_df(
            columns=['2024-12-31', '2025-12-31'],
            index=['Total Revenue', 'Empty Row'],
            matrix={
                'Total Revenue': {'2024-12-31': 100.0, '2025-12-31': 125.0},
                'Empty Row': {'2024-12-31': float('nan'), '2025-12-31': None},
            },
        )
        tbl = market_data._df_to_table(df)
        assert tbl == {
            'periods': ['2025-12-31', '2024-12-31'],
            'rows': [{'label': 'Total Revenue', 'values': [125.0, 100.0]}],
        }

    def test_get_stock_overview_extracts_fields(self):
        info = {
            'symbol': 'AAPL',
            'longName': 'Apple Inc.',
            'currentPrice': 225.0,
            'previousClose': 220.0,
            'marketCap': 3_400_000_000_000,
            'trailingPE': 32.5,
            'freeCashflow': 105_000_000_000,
        }
        yf.Ticker = MagicMock(return_value=MagicMock(info=info))
        ov = market_data.get_stock_overview('aapl')
        assert ov['symbol'] == 'AAPL'
        assert ov['price'] == 225.0
        assert ov['change'] == 5.0
        assert ov['trailingPE'] == 32.5

    def test_get_stock_overview_missing_price_returns_none(self):
        yf.Ticker = MagicMock(return_value=MagicMock(info={'symbol': 'BAD'}))
        assert market_data.get_stock_overview('BAD') is None

    def test_compare_tickers_normalizes_pct(self, monkeypatch):
        monkeypatch.setattr(
            market_data,
            'get_stock_overview',
            lambda sym: {'symbol': sym, 'price': 120.0 if sym == 'AAPL' else 200.0},
        )
        monkeypatch.setattr(
            market_data,
            'get_price_chart',
            lambda sym, rng: [
                {'date': '2026-01-01', 'close': 100.0, 'open': 100.0, 'high': 101.0, 'low': 99.0, 'volume': 10},
                {
                    'date': '2026-01-02',
                    'close': 125.0 if sym == 'AAPL' else 90.0,
                    'open': 100.0,
                    'high': 126.0,
                    'low': 89.0,
                    'volume': 12,
                },
            ],
        )
        res = market_data.compare_tickers(['aapl', 'msft'], '1y')
        assert res['tickers'] == ['AAPL', 'MSFT']
        assert res['series']['AAPL'][-1]['pct'] == 25.0
        assert res['series']['MSFT'][-1]['pct'] == -10.0

    def test_get_screener_results_preset_and_custom_query(self):
        yf.screen = MagicMock(return_value={
            'quotes': [{'symbol': 'NVDA', 'shortName': 'NVIDIA', 'regularMarketPrice': 140.0}]
        })
        rows = market_data.get_screener_results('day_gainers', count=10)
        assert len(rows) == 1
        assert rows[0]['symbol'] == 'NVDA'
        assert yf.screen.call_args[0][0] == 'day_gainers'

        yf.EquityQuery = MagicMock(side_effect=lambda op, args: {'op': op, 'args': args})
        rows2 = market_data.get_screener_results(None, sector='Technology', max_pe=30)
        assert len(rows2) == 1
        assert yf.EquityQuery.called

    def test_search_tickers(self):
        yf.Search = MagicMock(return_value=MagicMock(quotes=[
            {'symbol': 'MSFT', 'shortname': 'Microsoft', 'exchDisp': 'NASDAQ', 'quoteType': 'EQUITY'}
        ]))
        res = market_data.search_tickers('microsoft')
        assert res[0]['symbol'] == 'MSFT'
        assert res[0]['name'] == 'Microsoft'


# ── New AI desk tools ─────────────────────────────────────────────────────────

class TestExpandedTools:
    def test_new_tools_return_data_and_never_raise(self, monkeypatch):
        monkeypatch.setattr(market_data, 'get_stock_overview', lambda sym: {'symbol': sym, 'price': 100.0, 'summary': 'Long'})
        assert get_company_overview('AAPL')['symbol'] == 'AAPL'

        monkeypatch.setattr(
            market_data,
            'get_financial_statements',
            lambda sym, period: {
                'income': {'periods': ['2025'], 'rows': [{'label': 'Revenue', 'values': [100]}]},
                'cashflow': {'periods': ['2025'], 'rows': [{'label': 'FCF', 'values': [25]}]},
            },
        )
        assert get_income_statement('AAPL')['rows'][0]['label'] == 'Revenue'
        assert get_cash_flow('AAPL')['rows'][0]['label'] == 'FCF'

        monkeypatch.setattr(
            market_data,
            'get_analyst_forecast',
            lambda sym: {'ticker': sym, 'priceTargets': {'mean': 250.0}, 'recommendations': [], 'earningsEstimate': []},
        )
        assert get_analyst_forecast('AAPL')['priceTargets']['mean'] == 250.0

        monkeypatch.setattr(
            market_data,
            'get_dividends_history',
            lambda sym: {'ticker': sym, 'dividendRate': 1.0, 'history': []},
        )
        assert get_dividends('AAPL')['dividendRate'] == 1.0

        # Exception safety ("never raise")
        monkeypatch.setattr(market_data, 'get_stock_overview', MagicMock(side_effect=RuntimeError('boom')))
        assert 'No overview data' in get_company_overview('AAPL')
        monkeypatch.setattr(market_data, 'get_financial_statements', MagicMock(side_effect=RuntimeError('boom')))
        assert 'No income statement' in get_income_statement('AAPL')
        assert 'No cash flow' in get_cash_flow('AAPL')
        monkeypatch.setattr(market_data, 'get_analyst_forecast', MagicMock(side_effect=RuntimeError('boom')))
        assert 'No analyst forecast' in get_analyst_forecast('AAPL')
        monkeypatch.setattr(market_data, 'get_dividends_history', MagicMock(side_effect=RuntimeError('boom')))
        assert 'No dividend data' in get_dividends('AAPL')


# ── Market & Watchlist REST API ──────────────────────────────────────────────

class TestMarketAndWatchlistApi:
    def test_market_search_and_movers_validation(self, client, monkeypatch):
        monkeypatch.setattr('routes_market.search_tickers', lambda q, lim: [{'symbol': 'AAPL', 'name': 'Apple'}])
        assert client.get('/api/market/search?q=apple').json() == [{'symbol': 'AAPL', 'name': 'Apple'}]
        assert client.get('/api/market/search?q=   ').json() == []

        assert client.get('/api/market/movers?preset=invalid_preset').status_code == 422
        monkeypatch.setattr('routes_market.get_screener_results', lambda *a, **kw: [{'symbol': 'NVDA'}])
        r = client.get('/api/market/movers?preset=day_gainers')
        assert r.status_code == 200
        assert r.json()['quotes'] == [{'symbol': 'NVDA'}]

        assert client.get('/api/market/screener?sector=BogusSector').status_code == 422

    def test_compare_validation_and_success(self, client, monkeypatch):
        assert client.get('/api/market/compare?tickers=AAPL').status_code == 422
        assert client.get('/api/market/compare?tickers=A,B,C,D,E').status_code == 422
        assert client.get('/api/market/compare?tickers=AAPL,MSFT&range=bad').status_code == 422

        monkeypatch.setattr(
            'routes_market.compare_tickers',
            lambda tickers, rng: {'tickers': tickers, 'range': rng, 'overviews': {}, 'series': {}},
        )
        r = client.get('/api/market/compare?tickers=aapl,msft&range=1y')
        assert r.status_code == 200
        assert r.json()['tickers'] == ['AAPL', 'MSFT']

    def test_stock_endpoints_validation_and_responses(self, client, monkeypatch):
        assert client.get('/api/stocks/bad$ticker!/overview').status_code == 422
        monkeypatch.setattr('routes_market.lookup_stock_overview', lambda sym: None)
        assert client.get('/api/stocks/MISSING/overview').status_code == 404

        monkeypatch.setattr('routes_market.lookup_stock_overview', lambda sym: {'symbol': sym, 'price': 150.0})
        assert client.get('/api/stocks/aapl/overview').json()['symbol'] == 'AAPL'

        assert client.get('/api/stocks/AAPL/chart?range=100y').status_code == 422
        monkeypatch.setattr('routes_market.get_price_chart', lambda sym, rng: [{'date': '2026-01-01', 'close': 150.0}])
        assert client.get('/api/stocks/AAPL/chart?range=3m').json()['points'][0]['close'] == 150.0

        assert client.get('/api/stocks/AAPL/financials?period=weekly').status_code == 422
        monkeypatch.setattr('routes_market.get_financial_statements', lambda sym, p: {'ticker': sym, 'period': p})
        assert client.get('/api/stocks/AAPL/financials?period=quarterly').json()['period'] == 'quarterly'

    def test_watchlist_crud_and_cap(self, client, monkeypatch):
        # Without DB configured, degrades gracefully
        assert client.get('/api/watchlist').json() == []
        assert client.post('/api/watchlist', json={'ticker': 'AAPL'}).json()['ok'] is False

        import main as m
        fake_db = MagicMock()
        tbl = MagicMock()
        for method in ('select', 'eq', 'order', 'delete', 'upsert'):
            getattr(tbl, method).return_value = tbl
        tbl.execute.return_value = MagicMock(data=[{'ticker': 'AAPL', 'notes': '', 'created_at': '2026-12-08'}])
        fake_db.table.return_value = tbl
        monkeypatch.setattr(m, 'db', fake_db)
        monkeypatch.setattr('routes_market.get_quotes_batch', lambda syms: [{'symbol': 'AAPL', 'price': 220.0}])

        r = client.get('/api/watchlist')
        assert r.status_code == 200
        assert r.json()[0]['ticker'] == 'AAPL'
        assert r.json()[0]['quote']['price'] == 220.0

        assert client.post('/api/watchlist', json={'ticker': 'msft'}).json() == {'ok': True, 'ticker': 'MSFT'}
        assert client.delete('/api/watchlist/aapl').json() == {'ok': True, 'ticker': 'AAPL'}

        # Enforce 50-item cap for new tickers
        tbl.execute.return_value = MagicMock(data=[{'ticker': f'T{i}'} for i in range(50)])
        assert client.post('/api/watchlist', json={'ticker': 'NEW1'}).status_code == 400


class TestNeymanFeatures:
    def test_historical_stats_computes_up_down_days_and_turnover(self, monkeypatch):
        monkeypatch.setattr(
            market_data,
            'get_price_chart',
            lambda sym, rng: [
                {'date': '2026-01-01', 'open': 100.0, 'high': 102.0, 'low': 99.0, 'close': 100.0, 'volume': 1000},
                {'date': '2026-01-02', 'open': 101.0, 'high': 112.0, 'low': 100.0, 'close': 110.0, 'volume': 2000},
                {'date': '2026-01-03', 'open': 109.0, 'high': 110.0, 'low': 98.0, 'close': 99.0, 'volume': 1500},
            ],
        )
        res = market_data.get_historical_stats('AAPL', '3m')
        assert res['stats']['upDays'] == 1
        assert res['stats']['downDays'] == 1
        assert res['stats']['periodHigh'] == 110.0
        assert res['stats']['periodLow'] == 99.0
        assert res['rows'][0]['date'] == '2026-01-03'
        assert res['rows'][0]['turnover'] == 99.0 * 1500

    def test_holders_and_sec_filings_and_discover(self, monkeypatch):
        fake_ticker = MagicMock()
        fake_ticker.major_holders = None
        fake_ticker.institutional_holders = None
        fake_ticker.insider_transactions = None
        fake_ticker.upgrades_downgrades = None
        fake_ticker.sec_filings = [
            {'date': '2026-10-30', 'type': '10-K', 'title': 'Annual Report', 'edgarUrl': 'https://sec.gov/10k'}
        ]
        yf.Ticker = MagicMock(return_value=fake_ticker)

        holders = market_data.get_holders_and_insiders('AAPL')
        assert holders['ticker'] == 'AAPL'
        assert holders['institutionalHolders'] == []

        filings = market_data.get_sec_filings('AAPL')
        assert filings == [
            {'date': '2026-10-30', 'type': '10-K', 'title': 'Annual Report', 'edgarUrl': 'https://sec.gov/10k'}
        ]

        monkeypatch.setattr(
            market_data,
            'get_stock_news_list',
            lambda sym: [{'title': f'{sym} earnings beat', 'summary': 'Strong quarter', 'pubDate': '2026-12-01',
                          'provider': 'Reuters', 'url': f'https://example.com/{sym}'}],
        )
        feed = market_data.get_discover_feed(limit=4)
        assert len(feed) == 4
        assert len(feed[0]['relatedQuestions']) == 3

    def test_new_insider_and_filing_tools_never_raise(self, monkeypatch):
        monkeypatch.setattr(
            market_data,
            'get_holders_and_insiders',
            lambda sym: {'ticker': sym, 'majorHolders': [{'a': 1}], 'institutionalHolders': [],
                         'insiderTransactions': [], 'upgradesDowngrades': []},
        )
        assert get_insider_and_holders('AAPL')['ticker'] == 'AAPL'
        monkeypatch.setattr(market_data, 'get_sec_filings', lambda sym: [{'type': '10-K'}])
        assert get_sec_filings('AAPL') == [{'type': '10-K'}]

        monkeypatch.setattr(market_data, 'get_holders_and_insiders', MagicMock(side_effect=RuntimeError('boom')))
        assert 'No holder or insider data' in get_insider_and_holders('AAPL')
        monkeypatch.setattr(market_data, 'get_sec_filings', MagicMock(side_effect=RuntimeError('boom')))
        assert 'No SEC filings' in get_sec_filings('AAPL')

    def test_neyman_rest_endpoints(self, client, monkeypatch):
        assert client.get('/api/stocks/AAPL/history?range=bad').status_code == 422
        monkeypatch.setattr('routes_market.get_historical_stats', lambda sym, rng: {'ticker': sym, 'range': rng, 'rows': []})
        assert client.get('/api/stocks/aapl/history?range=1y').json()['ticker'] == 'AAPL'

        monkeypatch.setattr('routes_market.get_holders_and_insiders', lambda sym: {'ticker': sym})
        assert client.get('/api/stocks/aapl/holders').json()['ticker'] == 'AAPL'

        monkeypatch.setattr('routes_market.get_sec_filings', lambda sym: [{'type': '10-K'}])
        assert client.get('/api/stocks/aapl/filings').json()['filings'] == [{'type': '10-K'}]

        monkeypatch.setattr('routes_market.get_discover_feed', lambda lim: [{'id': '1', 'title': 'Story'}])
        assert client.get('/api/market/discover?limit=5').json()['stories'][0]['id'] == '1'

    def test_news_fallback_shared_by_api_and_agent(self, monkeypatch):
        flat = [{
            'title': 'Apple Rally',
            'publisher': 'Reuters',
            'link': 'https://example.com/aapl',
            'providerPublishTime': 1796746321,
        }]
        compacted = market_data.compact_news(flat)
        assert compacted[0]['provider'] == 'Reuters'
        assert compacted[0]['url'] == 'https://example.com/aapl'
        assert compacted[0]['pubDate'].startswith('2026-')

        # get_stock_news_list falls back to yf.Search when Ticker.news raises
        bad_ticker = MagicMock()
        type(bad_ticker).news = property(lambda self: (_ for _ in ()).throw(RuntimeError('down')))
        monkeypatch.setattr(yf, 'Ticker', MagicMock(return_value=bad_ticker))
        monkeypatch.setattr(yf, 'Search', MagicMock(return_value=MagicMock(news=flat)))
        items = market_data.get_stock_news_list('AAPL')
        assert len(items) == 1 and items[0]['title'] == 'Apple Rally'

        assert get_stock_news(' aapl ') == items
        yf.Ticker.assert_called_once_with('AAPL')
        yf.Search.assert_called_once()

    def test_format_epoch_converts_unix_time_and_rejects_invalid_values(self):
        assert market_data._format_epoch(1794441600) == '2026-11-12'

        assert market_data._format_epoch(float('nan')) is None
        assert market_data._format_epoch(10**20) is None

    def test_custom_screener_respects_count(self, monkeypatch):
        monkeypatch.setattr(yf, 'EquityQuery', MagicMock(side_effect=lambda op, args: {'op': op, 'args': args}))
        monkeypatch.setattr(yf, 'screen', MagicMock(return_value={
            'quotes': [{'symbol': f'T{i}', 'shortName': f'Co {i}'} for i in range(10)]
        }))
        assert len(market_data.get_screener_results(None, sector='Technology', count=4)) == 4

        assert yf.screen.call_args.kwargs['size'] == 4

    def test_records_omit_numeric_index_and_empty_urls(self):
        df_range = MagicMock()
        df_range.empty = False
        df_range.columns = ['Date Reported', 'Holder', 'URL']
        df_range.head.return_value = df_range
        df_range.iterrows.return_value = [
            (0, {'Date Reported': '2026-09-30 00:00:00', 'Holder': 'Blackrock', 'URL': ''})
        ]
        df_range.head.return_value.index = [0]
        recs = market_data._df_to_records(df_range)
        assert recs == [{'Date Reported': '2026-09-30', 'Holder': 'Blackrock'}]


def test_unfiltered_screener_uses_standalone_region_clause(monkeypatch):
    query = MagicMock()
    monkeypatch.setattr(yf, 'EquityQuery', query)
    monkeypatch.setattr(yf, 'screen', MagicMock(return_value={'quotes': [{'symbol': 'AAPL'}]}))
    assert market_data.get_screener_results(None)[0]['symbol'] == 'AAPL'
    query.assert_called_once_with('eq', ['region', 'us'])
    assert yf.screen.call_args.args[0] is query.return_value


def test_overview_never_reports_previous_close_as_current(monkeypatch):
    info = {'previousClose': 90, 'currentPrice': float('nan')}
    monkeypatch.setattr(yf, 'Ticker', MagicMock(return_value=MagicMock(info=info)))
    assert market_data.get_stock_overview('ABC') is None
    info['regularMarketPrice'] = 91
    assert market_data.get_stock_overview('ABC')['price'] == 91


def test_recover_daily_ohlc_only_for_matching_exchange_date(monkeypatch):
    dates = pd.date_range('2026-12-28', periods=2, tz='Asia/Tokyo')
    hist = pd.DataFrame({'Open': [10, 11], 'Close': [11, None], 'High': [11, None]}, index=dates)
    info = {
        'regularMarketTime': int(dates[-1].timestamp()),  # Still Dec 28 in UTC.
        'regularMarketPrice': 12, 'regularMarketOpen': 10, 'regularMarketDayHigh': 13,
    }
    instrument = MagicMock(info=info)
    instrument.history.return_value = hist
    monkeypatch.setattr(yf, 'Ticker', MagicMock(return_value=instrument))
    assert market_data.get_price_chart('7203.T', '1m')[-1] == {
        'date': '2026-12-29', 'open': 11, 'close': 12, 'high': 13, 'low': None, 'volume': None,
    }
    assert len(market_data.get_price_chart('7203.T', '1d')) == 1
    info['regularMarketTime'] -= 86400
    assert len(market_data.get_price_chart('7203.T', '3m')) == 1


@pytest.mark.parametrize('window,interval', [('1d', '5m'), ('1w', '30m'), ('5y', '1wk')])
def test_history_stats_use_daily_bars_independent_of_chart_cache(monkeypatch, window, interval):
    instrument = MagicMock()
    instrument.history.return_value = pd.DataFrame({'Close': [10]}, index=pd.to_datetime(['2026-12-29']))
    monkeypatch.setattr(yf, 'Ticker', MagicMock(return_value=instrument))
    market_data.get_price_chart('AAPL', window)
    market_data.get_historical_stats('AAPL', window)
    assert [call.kwargs['interval'] for call in instrument.history.call_args_list] == [interval, '1d']


def test_company_news_requires_matching_listing_or_exact_company_name(monkeypatch):
    instrument = MagicMock(news=[], info={'longName': 'Toyota Motor Corporation', 'currentPrice': 3554})
    monkeypatch.setattr(yf, 'Ticker', MagicMock(return_value=instrument))
    company = MagicMock(
        quotes=[
            {'symbol': 'TM', 'longname': 'Toyota Motor Corporation'},
            {'symbol': 'OTHER', 'longname': 'Toyota Industries'},
        ],
        news=[
            {'title': 'Matched', 'link': 'https://example.com/news', 'relatedTickers': ['TM']},
            {'title': 'Unrelated', 'link': 'https://example.com/other', 'relatedTickers': ['OTHER']},
        ],
    )
    monkeypatch.setattr(yf, 'Search', MagicMock(side_effect=[MagicMock(news=[]), company]))
    assert market_data.get_stock_news_list('7203.T') == [{'title': 'Matched', 'url': 'https://example.com/news'}]


def test_identical_watchlist_add_skips_upsert_and_preserves_notes():
    from routes_market import _handle_add_watchlist, WatchlistItemIn
    db = MagicMock()
    table = db.table.return_value
    table.select.return_value.eq.return_value.execute.return_value.data = [{'ticker': 'AAPL', 'notes': 'keep'}]
    assert _handle_add_watchlist(db, 'user', WatchlistItemIn(ticker='aapl'))['ok']
    table.upsert.assert_not_called()


def test_quote_outage_returns_503_and_batch_keeps_working(client, monkeypatch):
    from quote_fallback import QuoteUnavailable
    monkeypatch.setattr(yf, 'Ticker', MagicMock(side_effect=RuntimeError('429')))
    monkeypatch.setattr(market_data, 'fallback_quote', MagicMock(side_effect=QuoteUnavailable('AAPL')))
    assert client.get('/api/stocks/AAPL/overview').status_code == 503
    assert market_data.get_quotes_batch(['AAPL']) == []


def test_overview_coalesces_parallel_profile_requests(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    release = Event()

    def load(sym):
        assert release.wait(3)
        return MagicMock(info={'symbol': sym, 'currentPrice': 100})

    provider = MagicMock(side_effect=load)
    monkeypatch.setattr(yf, 'Ticker', provider)
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(market_data.get_stock_overview, 'aapl') for _ in range(5)]
        release.set()
        assert [f.result()['price'] for f in futures] == [100] * 5
    provider.assert_called_once_with('AAPL')


def test_watchlist_backs_off_across_symbols_and_probes_once(monkeypatch):
    clock = [0]
    monkeypatch.setattr(market_data, 'monotonic', lambda: clock[0])
    provider = MagicMock(side_effect=[
        RuntimeError('429 Too Many Requests'), RuntimeError('Invalid Crumb'),
        MagicMock(info={'currentPrice': 123}), RuntimeError('429'), MagicMock(info={'currentPrice': 100}),
    ])
    monkeypatch.setattr(yf, 'Ticker', provider)
    fallback = MagicMock(side_effect=lambda sym, **kw: {'symbol': sym, 'quoteSource': 'other', 'regularMarketPrice': 95})
    monkeypatch.setattr(market_data, 'fallback_quote', fallback)

    quotes = market_data.get_quotes_batch([' nvda', 'SNDK', 'INTC', 'NVDA', 'AMD'])
    assert [q['symbol'] for q in quotes] == ['NVDA', 'SNDK', 'INTC', 'AMD']
    assert [q['price'] for q in quotes] == [95] * 4
    assert provider.call_count == 1 and fallback.call_count == 4
    clock[0] = 299
    assert market_data.lookup_stock_overview('MSFT')['price'] == 95
    assert provider.call_count == 1
    clock[0] = 300
    assert len(market_data.get_quotes_batch(['GOOG', 'TSLA', 'F'])) == 3
    assert provider.call_count == 2
    clock[0] = 899
    assert market_data.lookup_stock_overview('IBM')['price'] == 95
    clock[0] = 900
    assert market_data.lookup_stock_overview('AMD2')['price'] == 123
    assert market_data.lookup_stock_overview('PLTR')['price'] == 95
    clock[0] = 1200
    assert market_data.lookup_stock_overview('AAPL')['price'] == 100


def test_missing_symbol_does_not_pause_other_profiles(monkeypatch):
    missing = TypeError("argument of type 'NoneType' is not iterable")
    provider = MagicMock(side_effect=[missing, MagicMock(info={'currentPrice': 100}), missing, missing])
    monkeypatch.setattr(yf, 'Ticker', provider)
    assert market_data.get_stock_overview('MISSING') is None
    assert market_data.get_stock_overview('MSFT')['price'] == 100
    for sym in ['INTC', 'NVDA', 'SNDK']:
        assert market_data.get_stock_overview(sym) is None
    assert provider.call_count == 4


def test_profile_cache_never_reuses_old_price_or_session(monkeypatch):
    from quote_fallback import QuoteUnavailable
    provider = MagicMock(side_effect=[MagicMock(info={
        'currentPrice': 103, 'regularMarketChange': 3, 'regularMarketTime': 1720000000,
        'volume': 77, 'marketCap': 500, 'sector': 'Technology',
    }), RuntimeError('429')])
    monkeypatch.setattr(yf, 'Ticker', provider)
    monkeypatch.setattr(market_data, 'fallback_quote', MagicMock(side_effect=[
        {'regularMarketPrice': 98, 'previousClose': 100, 'quoteSource': 'test'},
        QuoteUnavailable('AMD'),
    ]))
    assert market_data.lookup_stock_overview('AMD')['price'] == 103
    market_data._quote_info.cache_clear()
    current = market_data.lookup_stock_overview('AMD')
    assert current['price'] == 98 and current['change'] == -2
    assert current['quoteTime'] is None and current['volume'] is None
    assert current['marketCap'] == 500 and current['sector'] == 'Technology'
    provider.assert_called_once_with('AMD')
    market_data._quote_info.cache_clear()
    with pytest.raises(QuoteUnavailable):
        market_data.lookup_stock_overview('AMD')


def test_forecast_and_profile_share_backoff_without_caching_an_outage(monkeypatch):
    from agents.tools import get_stock_price
    clock = [0]
    monkeypatch.setattr(market_data, 'monotonic', lambda: clock[0])
    fetch = MagicMock(side_effect=[RuntimeError('429'), {'ticker': 'NVDA', 'priceTargets': {'mean': 125}}])
    monkeypatch.setattr(market_data, '_load_forecast', fetch)
    profile = MagicMock()
    monkeypatch.setattr(market_data, '_load_profile', profile)
    monkeypatch.setattr(market_data, 'fallback_quote', MagicMock(return_value={
        'regularMarketPrice': 100, 'quoteSource': 'CNBC',
    }))
    get_stock_price.cache_clear()
    assert 'Do not retry' in get_analyst_forecast('NVDA')
    assert get_stock_price('NVDA') == 100
    assert market_data.get_analyst_forecast('AMD')['priceTargets'] == {}
    profile.assert_not_called()
    fetch.assert_called_once_with('NVDA')
    clock[0] = 301
    assert get_analyst_forecast('NVDA')['priceTargets']['mean'] == 125
    assert fetch.call_count == 2
    get_stock_price.cache_clear()
