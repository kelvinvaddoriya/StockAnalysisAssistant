"""Regular-session quotes for when the full Yahoo profile is unavailable."""
from datetime import datetime
import logging
import math
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)


class QuoteUnavailable(Exception):
    """No provider could establish a price or confirm a missing symbol."""


def _number(raw):
    try:
        n = float(str(raw).replace('$', '').replace(',', '').strip())
        return n if math.isfinite(n) else None
    except ValueError:
        return None


def _nasdaq(data, ticker):
    if data.get('symbol') != ticker:
        return None
    # In extended hours the primary quote is a different session and its
    # net change is relative to today's close, not the previous day's close.
    primary = data.get('primaryData') or {}
    secondary = data.get('secondaryData') or {}
    if (secondary.get('lastTradeTimestamp') or '').startswith('Closed at'):
        trade = secondary
    elif data.get('marketStatus') in ('Market Open', 'Market Closed', 'Open', 'Closed'):
        trade = primary
    else:
        return None
    price = _number(trade.get('lastSalePrice'))
    if price is None or price <= 0:
        return None
    timestamp = (trade.get('lastTradeTimestamp') or '').removeprefix('Closed at ').removesuffix(' ET')
    # Nasdaq can report just the session date when markets are closed.
    has_time = ':' in timestamp
    session = datetime.strptime(timestamp, '%b %d, %Y %I:%M %p' if has_time else '%b %d, %Y')
    session = session.replace(tzinfo=ZoneInfo('America/New_York'))
    change = _number(trade.get('netChange'))
    info = {
        'symbol': ticker, 'longName': data.get('companyName'), 'exchange': data.get('exchange'),
        'currency': 'USD', 'regularMarketPrice': price, 'quoteDate': session.date().isoformat(),
        'regularMarketTime': int(session.timestamp()) if has_time else None,
        'regularMarketChange': change, 'regularMarketVolume': _number(trade.get('volume')),
        'regularMarketPreviousClose': round(price - change, 6) if change is not None else None,
        'quoteSource': 'Nasdaq',
    }
    for key, prefix in [('dayrange', 'regularMarketDay'), ('fiftyTwoWeekHighLow', 'fiftyTwoWeek')]:
        value = ((data.get('keyStats') or {}).get(key) or {}).get('value') or ''
        low, _, high = value.partition(' - ')
        low, high = _number(low), _number(high)
        if low is not None and high is not None and low <= price <= high:
            info[prefix + 'Low'] = low
            info[prefix + 'High'] = high
    return info


def _market_cap(raw):
    match = re.fullmatch(r'\$?([0-9,]+(?:\.[0-9]+)?)([KMBT]?)', str(raw).strip().upper())
    if not match:
        return None
    scale = {'': 1, 'K': 1e3, 'M': 1e6, 'B': 1e9, 'T': 1e12}
    amount = _number(match[1])
    return amount * scale[match[2]] if amount and amount > 0 else None


def nasdaq_target(ticker):
    """Nasdaq's one-year target is distinct from Yahoo's analyst mean."""
    if not re.fullmatch(r'[A-Z]{1,5}', ticker):
        return None
    try:
        with httpx.Client(timeout=1.5, headers={'User-Agent': 'Bourse/2.0 stock research'}) as client:
            response = client.get(f'https://api.nasdaq.com/api/quote/{ticker}/summary',
                                  params={'assetclass': 'stocks'})
            data = response.raise_for_status().json()['data']
            if data['symbol'] != ticker:
                return None
            value = data['summaryData']['OneYrTarget']['value']
            price = _number(value)
            if str(value).startswith('$') and price and price > 0:
                return price
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as exc:
        log.info('Nasdaq target unavailable for %s (%s)', ticker, type(exc).__name__)
    return None


def _cnbc(payload, ticker):
    row = payload['FormattedQuoteResult']['FormattedQuote'][0]
    if row.get('code') != 0 or row.get('symbol') != ticker or row.get('currencyCode') != 'USD':
        return None
    price = _number(row.get('last'))
    if price is None or price <= 0 or row.get('curmktstatus') != 'REG_MKT':
        return None
    session = datetime.fromisoformat(row['last_time'])
    eastern = ZoneInfo('America/New_York')
    day = session.astimezone(eastern).date() if session.tzinfo else session.date()
    # A date-only label can lag by a trading day. Accept a newer post-market
    # date only when its change independently confirms the regular close.
    extended = row.get('ExtendedMktQuote') or {}
    if not session.tzinfo and (extended.get('type') or '').startswith('POST_MKT'):
        trade = _number(extended.get('last'))
        delta = _number(extended.get('change'))
        if trade is not None and delta is not None and math.isclose(trade - delta, price, abs_tol=0.005):
            stamp = datetime.fromisoformat(extended['last_time'])
            if stamp.tzinfo:
                day = max(day, stamp.astimezone(eastern).date())
    return {
        'symbol': ticker, 'longName': row.get('name'), 'exchange': row.get('exchange'),
        'marketCap': _market_cap(row.get('mktcapView')),
        'trailingPE': _number(row.get('pe')), 'forwardPE': _number(row.get('fpe')),
        'quoteSource': 'CNBC', 'currency': 'USD', 'regularMarketPrice': price,
        'quoteDate': day.isoformat(), 'regularMarketTime': int(session.timestamp()) if session.tzinfo else None,
        'regularMarketPreviousClose': _number(row.get('previous_day_closing')),
        'regularMarketOpen': _number(row.get('open')), 'regularMarketVolume': _number(row.get('volume')),
        'regularMarketDayLow': _number(row.get('low')), 'regularMarketDayHigh': _number(row.get('high')),
        'fiftyTwoWeekLow': _number(row.get('yrloprice')), 'fiftyTwoWeekHigh': _number(row.get('yrhiprice')),
    }


def _session_quote(meta, ticker, source):
    price = _number(meta.get('regularMarketPrice'))
    if meta.get('symbol') != ticker or not meta.get('currency') or price is None or price <= 0:
        return None
    # Both chart requests span exactly one session. chartPreviousClose refers
    # to the start of the entire range and is unsafe on a multi-day response.
    previous = meta.get('previousClose')
    if previous is None and meta.get('range', '1d') == '1d':
        previous = meta.get('chartPreviousClose')
    return dict(meta, quoteSource=source, regularMarketPrice=price,
                regularMarketPreviousClose=_number(previous))


def _history_quote(ticker):
    import yfinance as yf

    instrument = yf.Ticker(ticker)
    bars = instrument.history(period='1d', interval='1h', auto_adjust=False, timeout=4)
    if bars.empty:
        return None
    # An hourly bar can end before the closing auction. Use the exchange's
    # regular-session price and verify the date against the last trading bar.
    meta = instrument.history_metadata
    last = bars.index[-1]
    timestamp = meta.get('regularMarketTime')
    if not timestamp or last.tzinfo is None or datetime.fromtimestamp(timestamp, last.tzinfo).date() != last.date():
        return None
    return _session_quote(meta, ticker, 'Yahoo Finance history')


def _chart(payload, ticker):
    result = payload['chart']['result'][0]
    info = _session_quote(result['meta'], ticker, 'Yahoo Finance chart')
    if not info:
        return None
    bars = result.get('indicators', {}).get('quote') or []
    if bars and bars[0].get('open'):
        info['regularMarketOpen'] = bars[0]['open'][-1]
    return info


def _try_history(ticker):
    try:
        info = _history_quote(ticker)
        if info:
            return info
    except Exception as exc:
        log.info('History quote unavailable for %s (%s)', ticker, type(exc).__name__)
    return None


def fallback_quote(ticker: str, *, prefer_cnbc: bool = False) -> dict | None:
    """Return None only for a confirmed unknown symbol. Bound each provider call."""
    if not re.fullmatch(r'[A-Z0-9.^=-]{1,15}', ticker):
        return None
    us = re.fullmatch(r'[A-Z]{1,5}', ticker)
    # After an explicit profile limit, try an independent US quote with
    # valuation metrics before making another request to Yahoo.
    history_first = not (us and prefer_cnbc)
    if history_first and (info := _try_history(ticker)):
        return info
    headers = {'User-Agent': 'Bourse/2.0 stock research'}
    with httpx.Client(timeout=4, headers=headers) as client:
        if us:
            try:
                res = client.get('https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol',
                                 params={'symbols': ticker, 'requestMethod': 'quick', 'noform': 1,
                                         'exthrs': 1, 'output': 'json'})
                info = _cnbc(res.raise_for_status().json(), ticker)
                if info:
                    return info
            except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError, AttributeError) as exc:
                log.info('CNBC quote unavailable for %s (%s)', ticker, type(exc).__name__)
            if not history_first and (info := _try_history(ticker)):
                return info
            try:
                res = client.get(f'https://api.nasdaq.com/api/quote/{ticker}/info', params={'assetclass': 'stocks'})
                info = _nasdaq(res.raise_for_status().json().get('data') or {}, ticker)
                if info:
                    return info
            except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
                log.info('Nasdaq quote unavailable for %s (%s)', ticker, type(exc).__name__)

        # This endpoint serves international listings, ETFs and indices without
        # needing the quote-summary session. One day gives the prior close.
        try:
            res = client.get(f'https://query1.finance.yahoo.com/v8/finance/chart/{quote(ticker, safe="")}',
                             params={'interval': '1d', 'range': '1d'})
            if res.status_code == 404 and res.json()['chart']['error']['code'] == 'Not Found':
                return None
            info = _chart(res.raise_for_status().json(), ticker)
            if info:
                return info
        except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError, AttributeError) as exc:
            log.info('Chart quote unavailable for %s (%s)', ticker, type(exc).__name__)
    raise QuoteUnavailable(ticker)
