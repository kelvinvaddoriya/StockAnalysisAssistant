"""
Market-data tools — thin wrappers over yfinance.

Single source of truth for the four tools the desk shares.

Contract: never raise on user input or transient Yahoo errors. On missing data
or errors, return a human-readable "no data" string so the calling agent can
recover (e.g. retry with a suffix).

Every call is TTL-cached. Up to three specialists fan out in parallel per
question and routinely ask for the same ticker, so without this Yahoo gets hit
2-3x for one answer — slower, and a good way to get throttled. TTLs are set by
how fast the data actually moves: quotes seconds, filings quarterly. The lock
protects only cache reads/writes, never the network call itself.
"""
import functools
import logging
import math
import threading

import yfinance as yf
from cachetools import TTLCache
from langchain_core.tools import tool

import market_data

log = logging.getLogger(__name__)

_MINUTE = 60
_HOUR = 3600


def _ttl_cached(maxsize: int, ttl: int):
    """Thread-safe TTL cache that normalizes tickers, never holds the lock
    across I/O, and skips caching error / "No data" string responses."""
    cache = TTLCache(maxsize=maxsize, ttl=ttl)
    lock = threading.Lock()

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(ticker: str, *args, **kwargs):
            norm = ticker.strip().upper() if isinstance(ticker, str) else ticker
            key = (norm, *args, *sorted(kwargs.items()))
            with lock:
                if key in cache:
                    return cache[key]
            result = fn(norm, *args, **kwargs)
            if not isinstance(result, str):
                with lock:
                    cache[key] = result
            return result

        def cache_clear():
            with lock:
                cache.clear()

        wrapper.cache_clear = cache_clear
        return wrapper

    return decorator


def _sanitize_balance_sheet(obj):
    """Drop NaN floats and stringify non-JSON keys (e.g. pandas Timestamps)."""
    if not isinstance(obj, dict):
        return obj
    out = {}
    for k, v in obj.items():
        if isinstance(v, float) and math.isnan(v):
            continue
        clean_v = _sanitize_balance_sheet(v) if isinstance(v, dict) else v
        if isinstance(clean_v, dict) and not clean_v:
            continue
        out[k if isinstance(k, str) else str(k)] = clean_v
    return out


_TICKER_HELP = (
    'Use the Yahoo Finance ticker convention: US-listed stocks use the plain '
    'symbol (AAPL, MSFT). Non-US listings require an exchange suffix — examples: '
    'India NSE ".NS" (RELIANCE.NS, TCS.NS), India BSE ".BO", London ".L" '
    '(BARC.L), Tokyo ".T" (7203.T), Hong Kong ".HK" (0700.HK), Frankfurt ".DE" '
    '(SAP.DE), Paris ".PA", Toronto ".TO", Australia ".AX". '
    'If a call returns "no data", retry once with the most likely exchange suffix '
    'based on the company\'s primary listing.'
)


@tool('get_stock_price',
      description='Returns the current closing price for a ticker symbol. ' + _TICKER_HELP)
@_ttl_cached(maxsize=256, ttl=_MINUTE)
def get_stock_price(ticker: str):
    try:
        hist = market_data.fetch_history(ticker, period='5d')
        if not hist.empty:
            price = market_data._clean_num(hist['Close'].iloc[-1])
            if price is not None:
                return price
            # fetch_history already tried a quote matching the missing bar.
            return f'No data for ticker "{ticker}" for the latest session.'
    except Exception as e:
        log.info('Price history unavailable for %s (%s)', ticker, type(e).__name__)
    overview = market_data.get_stock_overview(ticker)
    if overview:
        return overview['price']
    return f'No data for ticker "{ticker}". If non-US, retry with the exchange suffix.'


@tool('get_historical_stock_price',
      description='Returns closing prices from start_date inclusive to end_date exclusive (YYYY-MM-DD). ' + _TICKER_HELP)
@_ttl_cached(maxsize=256, ttl=_HOUR)
def get_historical_stock_price(ticker: str, start_date: str, end_date: str):
    try:
        hist = market_data.fetch_history(ticker, start=start_date, end=end_date)
        prices = {
            day.strftime('%Y-%m-%d'): price for day, close in hist['Close'].items()
            if (price := market_data._clean_num(close)) is not None
        }
        if not prices:
            return f'No data for ticker "{ticker}" between {start_date} and {end_date}. If non-US, retry with exchange suffix.'
        return prices
    except Exception as e:
        log.warning('get_historical_stock_price failed for %s: %s', ticker, e)
        return f'No data for ticker "{ticker}" between {start_date} and {end_date} (market data lookup failed).'


@tool('get_balance_sheet',
      description='Returns the latest balance sheet for a ticker symbol. ' + _TICKER_HELP)
@_ttl_cached(maxsize=256, ttl=24 * _HOUR)
def get_balance_sheet(ticker: str):
    try:
        bs = yf.Ticker(ticker).balance_sheet
        if bs.empty:
            return f'No balance sheet data for "{ticker}". If non-US, retry with exchange suffix.'
        return _sanitize_balance_sheet(bs.to_dict())
    except Exception as e:
        log.warning('get_balance_sheet failed for %s: %s', ticker, e)
        return f'No balance sheet data for "{ticker}" (market data lookup failed).'


@tool('get_stock_news',
      description='Returns recent news articles for a ticker symbol. ' + _TICKER_HELP)
def get_stock_news(ticker: str):
    ticker = ticker.strip().upper()
    news = market_data.get_stock_news_list(ticker)
    if news:
        return news
    return f'No news for "{ticker}". If non-US, retry with exchange suffix.'


@tool('get_company_overview',
      description='Returns key valuation ratios (P/E, forward P/E, P/B, EV/EBITDA), '
                  'margins, ROE/ROA, 52-week range, market cap, and company profile. ' + _TICKER_HELP)
def get_company_overview(ticker: str):
    try:
        sym = ticker.strip().upper()
        data = market_data.get_stock_overview(sym)
        if not data:
            return f'No overview data for "{sym}". If non-US, retry with exchange suffix.'
        return {k: v for k, v in data.items() if k != 'summary' and v is not None}
    except Exception as e:
        log.warning('get_company_overview failed for %s: %s', ticker, e)
        return f'No overview data for "{ticker}" (market data lookup failed).'


@tool('get_income_statement',
      description='Returns the annual income statement (revenue, gross profit, operating income, net income). '
                  + _TICKER_HELP)
def get_income_statement(ticker: str):
    try:
        sym = ticker.strip().upper()
        table = (market_data.get_financial_statements(sym, 'annual') or {}).get('income') or {}
        if not table.get('rows'):
            return f'No income statement data for "{sym}". If non-US, retry with exchange suffix.'
        return table
    except Exception as e:
        log.warning('get_income_statement failed for %s: %s', ticker, e)
        return f'No income statement data for "{ticker}" (market data lookup failed).'


@tool('get_cash_flow',
      description='Returns the annual cash flow statement (operating cash flow, capex, free cash flow). ' + _TICKER_HELP)
def get_cash_flow(ticker: str):
    try:
        sym = ticker.strip().upper()
        table = (market_data.get_financial_statements(sym, 'annual') or {}).get('cashflow') or {}
        if not table.get('rows'):
            return f'No cash flow data for "{sym}". If non-US, retry with exchange suffix.'
        return table
    except Exception as e:
        log.warning('get_cash_flow failed for %s: %s', ticker, e)
        return f'No cash flow data for "{ticker}" (market data lookup failed).'


@tool('get_analyst_forecast',
      description='Returns Wall Street analyst price targets, consensus recommendations, EPS/revenue estimates, '
                  'earnings history, and next earnings date. ' + _TICKER_HELP)
def get_analyst_forecast(ticker: str):
    try:
        sym = ticker.strip().upper()
        data = market_data.get_analyst_forecast(sym)
        if not data or (not data.get('priceTargets') and not data.get('recommendations')
                        and not data.get('earningsEstimate')):
            return f'No analyst forecast data for "{sym}". If non-US, retry with exchange suffix.'
        return data
    except Exception as e:
        log.warning('get_analyst_forecast failed for %s: %s', ticker, e)
        return f'No analyst forecast data for "{ticker}" (market data lookup failed).'


@tool('get_dividends',
      description='Returns dividend rate, dividend yield, payout ratio, ex-dividend date, and recent payouts. '
                  + _TICKER_HELP)
def get_dividends(ticker: str):
    try:
        sym = ticker.strip().upper()
        data = market_data.get_dividends_history(sym)
        if not data or (data.get('dividendRate') is None and not data.get('history')):
            return f'No dividend data for "{sym}". If non-US, retry with exchange suffix.'
        return data
    except Exception as e:
        log.warning('get_dividends failed for %s: %s', ticker, e)
        return f'No dividend data for "{ticker}" (market data lookup failed).'


@tool('get_insider_and_holders',
      description='Returns major holders, top institutional holders, recent insider transactions, '
                  'and analyst upgrades/downgrades for a ticker symbol. ' + _TICKER_HELP)
def get_insider_and_holders(ticker: str):
    try:
        sym = ticker.strip().upper()
        data = market_data.get_holders_and_insiders(sym)
        has_any = any(
            data.get(k) for k in ('majorHolders', 'institutionalHolders', 'insiderTransactions', 'upgradesDowngrades')
        )
        if not has_any:
            return f'No holder or insider data for "{sym}". If non-US, retry with exchange suffix.'
        return data
    except Exception as e:
        log.warning('get_insider_and_holders failed for %s: %s', ticker, e)
        return f'No holder or insider data for "{ticker}" (market data lookup failed).'


@tool('get_sec_filings',
      description='Returns recent SEC filings (10-K, 10-Q, 8-K) with filing dates and EDGAR links. '
                  + _TICKER_HELP)
def get_sec_filings(ticker: str):
    try:
        sym = ticker.strip().upper()
        filings = market_data.get_sec_filings(sym)
        if not filings:
            return f'No SEC filings found for "{sym}".'
        return filings[:15]
    except Exception as e:
        log.warning('get_sec_filings failed for %s: %s', ticker, e)
        return f'No SEC filings found for "{ticker}" (market data lookup failed).'


ALL_TOOLS = [
    get_stock_price,
    get_historical_stock_price,
    get_balance_sheet,
    get_stock_news,
    get_company_overview,
    get_income_statement,
    get_cash_flow,
    get_analyst_forecast,
    get_dividends,
    get_insider_and_holders,
    get_sec_filings,
]
