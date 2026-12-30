"""Tests for the market-data tools.

conftest.py stubs `yfinance` with a MagicMock and `@tool` with a passthrough,
so the tool functions are callable directly and every Yahoo call is countable.
"""
import math
from unittest.mock import MagicMock

import pandas as pd
import pytest
import yfinance as yf          # the conftest stub

from market_data import compact_news
from agents.tools import (
    ALL_TOOLS,
    _sanitize_balance_sheet,
    get_balance_sheet,
    get_historical_stock_price,
    get_stock_news,
    get_stock_price,
)


@pytest.fixture(autouse=True)
def _clear_tool_caches(monkeypatch):
    import market_data
    market_data.clear_all_caches()
    monkeypatch.setattr(market_data, "fallback_quote", lambda ticker, **kwargs: None)
    for t in ALL_TOOLS:
        if hasattr(t, 'cache_clear'):
            t.cache_clear()


def _price_ticker(close: float) -> MagicMock:
    """A yf.Ticker whose .history() returns one non-empty Close row."""
    hist = MagicMock()
    hist.empty = False
    hist.__getitem__.return_value.iloc.__getitem__.return_value = close
    ticker = MagicMock()
    ticker.history.return_value = hist
    return ticker


class TestTtlCache:
    def test_repeat_call_does_not_refetch(self):
        # The whole point: three specialists asking for the same ticker in
        # parallel must hit Yahoo once, not three times.
        yf.Ticker = MagicMock(return_value=_price_ticker(101.5))
        assert get_stock_price('CACHE1') == 101.5
        assert get_stock_price('CACHE1') == 101.5
        assert yf.Ticker.call_count == 1

    def test_ticker_lookup_is_case_insensitive(self):
        yf.Ticker = MagicMock(return_value=_price_ticker(55.0))
        assert get_stock_price('aapl') == 55.0
        assert get_stock_price(' AAPL ') == 55.0
        assert yf.Ticker.call_count == 1

    def test_different_ticker_refetches(self):
        yf.Ticker = MagicMock(return_value=_price_ticker(7.0))
        get_stock_price('CACHE2')
        get_stock_price('CACHE3')
        assert yf.Ticker.call_count == 2

    def test_cache_is_per_tool(self):
        bs = MagicMock()
        bs.empty = False
        bs.to_dict.return_value = {'assets': 1}
        yf.Ticker = MagicMock(return_value=MagicMock(balance_sheet=bs))
        # Same ticker as a cached price lookup — must not collide across tools.
        assert get_balance_sheet('CACHE1') == {'assets': 1}
        assert yf.Ticker.call_count == 1

    def test_no_data_and_error_responses_are_not_cached(self):
        empty = MagicMock()
        empty.empty = True
        yf.Ticker = MagicMock(return_value=MagicMock(**{'history.return_value': empty}))
        first = get_stock_price('RETRY1')
        assert 'No data' in first
        yf.Ticker = MagicMock(return_value=_price_ticker(42.0))
        assert get_stock_price('RETRY1') == 42.0


class TestNoDataPath:
    def test_empty_history_returns_hint_not_raise(self):
        empty = MagicMock()
        empty.empty = True
        yf.Ticker = MagicMock(return_value=MagicMock(**{'history.return_value': empty}))
        result = get_stock_price('NODATA1')
        assert isinstance(result, str)
        assert 'No data' in result

    def test_exceptions_return_no_data_string_not_raise(self):
        yf.Ticker = MagicMock(side_effect=RuntimeError('429 Too Many Requests'))
        assert 'No data' in get_stock_price('ERR1')
        assert 'No data' in get_historical_stock_price('ERR1', '2026-01-01', '2026-02-01')
        assert 'No balance sheet' in get_balance_sheet('ERR1')
        assert 'No news' in get_stock_news('ERR1')


class TestSanitizers:
    def test_sanitize_balance_sheet_drops_nan_and_stringifies_keys(self):
        raw = {2025: {'Assets': 100.0, 'Goodwill': float('nan')}, 'Empty': {'X': math.nan}}
        assert _sanitize_balance_sheet(raw) == {'2025': {'Assets': 100.0}}

    def test_compact_news_extracts_nested_content(self):
        raw = [
            {
                'id': '1',
                'content': {
                    'title': 'Headline',
                    'summary': 'Summary',
                    'pubDate': '2026-09-01',
                    'provider': {'displayName': 'Reuters'},
                    'canonicalUrl': {'url': 'https://example.com/a'},
                    'thumbnail': {'resolutions': ['huge']},
                },
            }
        ]
        assert compact_news(raw) == [
            {
                'title': 'Headline',
                'summary': 'Summary',
                'pubDate': '2026-09-01',
                'provider': 'Reuters',
                'url': 'https://example.com/a',
            }
        ]


def test_history_uses_iso_dates_and_omits_nonfinite_closes(monkeypatch):
    hist = pd.DataFrame(
        {'Close': [33.5, math.nan, 34.0]},
        index=pd.date_range('2026-12-01', periods=3, tz='Asia/Tokyo'),
    )
    instrument = MagicMock()
    instrument.history.return_value = hist
    monkeypatch.setattr(yf, 'Ticker', MagicMock(return_value=instrument))
    assert get_historical_stock_price('7203.T', '2026-12-01', '2026-12-04') == {
        '2026-12-01': 33.5, '2026-12-03': 34.0,
    }


def test_missing_close_never_returns_or_caches_nan(monkeypatch):
    hist = pd.DataFrame({'Close': [math.nan]}, index=pd.date_range('2026-12-29', periods=1, tz='Asia/Tokyo'))
    instrument = MagicMock(info={'regularMarketTime': 0, 'regularMarketPrice': 10.0})
    instrument.history.return_value = hist
    monkeypatch.setattr(yf, 'Ticker', MagicMock(return_value=instrument))
    assert 'No data' in get_stock_price('7203.T')
    instrument.info['regularMarketTime'] = int(hist.index[0].timestamp())
    assert get_stock_price('7203.T') == 10.0
