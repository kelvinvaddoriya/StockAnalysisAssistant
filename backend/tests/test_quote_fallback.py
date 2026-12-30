from unittest.mock import MagicMock

import httpx
import pandas as pd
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


def test_history_uses_session_price_instead_of_final_hourly_trade(offline, monkeypatch):
    instrument = MagicMock()
    monkeypatch.setattr(yf, 'Ticker', lambda ticker: instrument)
    last = pd.Timestamp('2026-12-29 15:30', tz='America/New_York')
    instrument.history.return_value = pd.DataFrame({'Close': [17.22]}, index=[last])
    instrument.history_metadata = {
        'symbol': 'NGL', 'currency': 'USD', 'regularMarketPrice': 17.29,
        'regularMarketTime': int(last.timestamp()) + 1800, 'previousClose': 15.39,
        'chartPreviousClose': 15.70, 'range': '5d',
    }
    q = market_data.lookup_stock_overview('NGL')
    assert q['price'] == 17.29 and q['previousClose'] == 15.39
    assert q['quoteSource'] == 'Yahoo Finance history'
    offline.assert_not_called()
    instrument.history_metadata['regularMarketTime'] -= 86400
    offline.side_effect = httpx.ReadTimeout('unavailable')
    with pytest.raises(QuoteUnavailable):
        fallback_quote('NGL')


def test_cnbc_recovers_regular_close_without_using_after_hours_price(offline):
    offline.return_value = response({'FormattedQuoteResult': {'FormattedQuote': [{
        'symbol': 'NGL', 'name': 'NGL Energy Partners LP', 'currencyCode': 'USD',
        'code': 0, 'curmktstatus': 'REG_MKT', 'last': '17.29', 'last_time': '2026-12-28',
        'previous_day_closing': '15.39', 'volume': '436,117',
        'ExtendedMktQuote': {'type': 'POST_MKT_PREV', 'last': '16.50', 'change': '-0.79',
                             'last_time': '2026-12-29T16:03:30.517-0500'},
    }]}})
    q = market_data.lookup_stock_overview('NGL')
    assert q['price'] == 17.29 and q['previousClose'] == 15.39 and q['volume'] == 436117
    assert q['quoteDate'] == '2026-12-29' and q['quoteTime'] is None
    assert q['quoteSource'] == 'CNBC'
    assert get_stock_price('ngl') == 17.29
    offline.assert_called_once()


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
    assert offline.call_count == 2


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
    offline.side_effect = [response({}), response({'data': None}), response({'chart': {'error': {'code': 'Not Found'}}}, 404)]
    assert fallback_quote('APPLE') is None
    offline.side_effect = httpx.ReadTimeout('unavailable')
    with pytest.raises(QuoteUnavailable):
        fallback_quote('AAPL')


def test_mismatched_symbols_or_missing_price_never_return_a_quote(offline):
    offline.side_effect = [
        response({'FormattedQuoteResult': {'FormattedQuote': [{'symbol': 'MSFT', 'code': 0}]}}),
        response({'data': {'symbol': 'MSFT', 'primaryData': {'lastSalePrice': '$100'}}}),
        response({'chart': {'result': [{'meta': {'symbol': 'AAPL', 'currency': 'USD', 'chartPreviousClose': 100}}]}}),
    ]
    with pytest.raises(QuoteUnavailable):
        fallback_quote('AAPL')


def test_throttled_watchlist_uses_cnbc_then_cached_distinct_nasdaq_target(offline):
    cnbc = response({'FormattedQuoteResult': {'FormattedQuote': [{
        'symbol': 'NVDA', 'currencyCode': 'USD', 'code': 0, 'curmktstatus': 'REG_MKT',
        'last': '125', 'last_time': '2026-12-30T10:40:05.057-0500', 'previous_day_closing': '120',
        'mktcapView': '3.304T', 'pe': '14.79', 'fpe': '9.52',
    }]}})
    offline.side_effect = [cnbc, response({'data': {
        'symbol': 'NVDA', 'summaryData': {'OneYrTarget': {'value': '$220.00'}},
    }}), cnbc]
    for _ in range(2):
        quote, = market_data.get_quotes_batch(['NVDA', 'nvda'])
        assert quote['marketCap'] == 3_304_000_000_000
        assert quote['trailingPE'] == 14.79 and quote['forwardPE'] == 9.52
        assert quote['price'] == 125 and quote['quoteSource'] == 'CNBC'
        assert quote['nasdaqOneYearTarget'] == 220 and quote['targetMeanPrice'] is None
        market_data._quote_info.cache_clear()
    assert offline.call_count == 3
    yf.Ticker.assert_called_once_with('NVDA')


@pytest.mark.parametrize('symbol, value', [('AMD', '$150'), ('NVDA', '€150'), ('NVDA', '$0'), ('NVDA', 'N/A')])
def test_nasdaq_rejects_mismatched_target(offline, symbol, value):
    from quote_fallback import nasdaq_target
    offline.return_value = response({'data': {
        'symbol': symbol, 'summaryData': {'OneYrTarget': {'value': value}},
    }})
    assert nasdaq_target('NVDA') is None


def test_target_timeout_keeps_the_valid_quote(offline):
    offline.side_effect = [response({'FormattedQuoteResult': {'FormattedQuote': [{
        'symbol': 'INTC', 'currencyCode': 'USD', 'code': 0, 'curmktstatus': 'REG_MKT',
        'last': '55', 'last_time': '2026-12-30', 'mktcapView': '303.5B', 'pe': '-23.83',
    }]}}), httpx.ReadTimeout('unavailable')]
    quote, = market_data.get_quotes_batch(['INTC'])
    assert quote['price'] == 55 and quote['nasdaqOneYearTarget'] is None
    assert quote['marketCap'] == 303_500_000_000 and quote['trailingPE'] == -23.83
