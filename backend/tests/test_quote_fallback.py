from unittest.mock import MagicMock

import httpx
import pytest
import yfinance as yf

import market_data
from agents.tools import get_stock_price
from quote_fallback import QuoteUnavailable, fallback_quote


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    market_data.clear_all_caches()
    get_stock_price.cache_clear()
    monkeypatch.setattr(yf, 'Ticker', MagicMock(side_effect=RuntimeError('rate limited')))
    get = MagicMock()
    monkeypatch.setattr(httpx.Client, 'get', get)
    return get


def response(payload, status=200):
    return httpx.Response(status, json=payload, request=httpx.Request('GET', 'https://example.com'))


def test_nasdaq_uses_regular_close_during_extended_hours(offline):
    offline.return_value = response({'data': {
        'symbol': 'NGL', 'marketStatus': 'Global Trading Session',
        'primaryData': {'lastSalePrice': '$17.28'},
        'secondaryData': {'lastSalePrice': '$17.29', 'netChange': '+1.90',
                          'lastTradeTimestamp': 'Closed at Dec 29, 2026 4:00 PM ET'},
    }})
    q = market_data.get_stock_overview('NGL')
    assert q['price'] == 17.29 and q['previousClose'] == 15.39
    assert q['quoteTime'] == '2026-12-29T21:00:00Z' and q['quoteSource'] == 'Nasdaq'
    assert get_stock_price('ngl') == 17.29
    offline.assert_called_once()


def test_nasdaq_date_only_has_no_invented_time(offline):
    offline.return_value = response({'data': {
        'symbol': 'AAPL', 'marketStatus': 'Closed',
        'primaryData': {'lastSalePrice': '$343.40', 'lastTradeTimestamp': 'Dec 29, 2026'},
    }})
    q = market_data.get_stock_overview('AAPL')
    assert q['quoteDate'] == '2026-12-29' and q['quoteTime'] is None


def test_non_us_chart_price_with_currency(offline):
    offline.return_value = response({'chart': {'result': [{'meta': {
        'symbol': '7203.T', 'currency': 'JPY', 'regularMarketPrice': 3554, 'chartPreviousClose': 3551,
    }}]}})
    q = market_data.get_stock_overview('7203.T')
    assert q['currency'] == 'JPY' and q['change'] == 3
    assert offline.call_count == 1


def test_bad_symbol_and_outage_are_distinct(offline):
    offline.side_effect = [response({'data': None}), response({'chart': {'error': {'code': 'Not Found'}}}, 404)]
    assert fallback_quote('APPLE') is None
    offline.side_effect = httpx.ReadTimeout('unavailable')
    with pytest.raises(QuoteUnavailable):
        fallback_quote('AAPL')


def test_mismatched_symbols_or_missing_price_never_return_a_quote(offline):
    offline.side_effect = [
        response({'data': {'symbol': 'MSFT', 'primaryData': {'lastSalePrice': '$100'}}}),
        response({'chart': {'result': [{'meta': {'symbol': 'AAPL', 'currency': 'USD', 'chartPreviousClose': 100}}]}}),
    ]
    with pytest.raises(QuoteUnavailable):
        fallback_quote('AAPL')
