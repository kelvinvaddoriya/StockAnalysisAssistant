"""
Shared market data for REST endpoints and AI tools. The single-stock route
distinguishes upstream failures from unknown symbols. Batch results and
agent tools can continue with partial data when a quote is unavailable.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import functools
import logging
import math
import threading
from time import monotonic

from cachetools import TTLCache

from quote_fallback import QuoteUnavailable, fallback_quote, nasdaq_target

log = logging.getLogger(__name__)

_MINUTE = 60
_HOUR = 3600
_CACHES: list[tuple[TTLCache, threading.Condition]] = []

CHART_RANGES: dict[str, tuple[str, str]] = {
    '1d': ('1d', '5m'),
    '1w': ('5d', '30m'),
    '1m': ('1mo', '1d'),
    '3m': ('3mo', '1d'),
    '6m': ('6mo', '1d'),
    '1y': ('1y', '1d'),
    '5y': ('5y', '1wk'),
}

ALLOWED_PRESETS = (
    'day_gainers',
    'day_losers',
    'most_actives',
    'most_shorted_stocks',
    'undervalued_large_caps',
    'undervalued_growth_stocks',
    'growth_technology_stocks',
    'small_cap_gainers',
)

ALLOWED_SECTORS = (
    'Technology',
    'Healthcare',
    'Financial Services',
    'Consumer Cyclical',
    'Consumer Defensive',
    'Communication Services',
    'Industrials',
    'Energy',
    'Utilities',
    'Real Estate',
    'Basic Materials',
)


def ttl_cached(maxsize: int, ttl: int, *, normalize_upper: bool = True):
    """Thread-safe TTL cache that normalizes string keys, never holds its lock
    across network I/O, and skips caching None, empty collections, or error strings."""
    cache = TTLCache(maxsize=maxsize, ttl=ttl)
    lock = threading.Condition()
    pending = set()
    _CACHES.append((cache, lock))

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(first, *args, **kwargs):
            norm = first.strip() if isinstance(first, str) else first
            if isinstance(norm, str) and normalize_upper:
                norm = norm.upper()
            key = (norm, *args, *sorted(kwargs.items()))
            with lock:
                lock.wait_for(lambda: key not in pending)
                if key in cache:
                    return cache[key]
                pending.add(key)
            try:
                result = fn(norm, *args, **kwargs)
                if result is not None and not isinstance(result, str) and result != [] and result != {}:
                    with lock:
                        cache[key] = result
                return result
            finally:
                with lock:
                    pending.remove(key)
                    lock.notify_all()

        def cache_clear():
            with lock:
                cache.clear()

        wrapper.cache_clear = cache_clear
        return wrapper

    return decorator


def clear_all_caches() -> None:
    """Clear every cache registered via `ttl_cached` (used in tests)."""
    for cache, lock in _CACHES:
        with lock:
            cache.clear()
    _profiles.reset()


def _clean_num(val):
    """Convert numeric scalars to plain Python float/int, returning None for NaN/Inf."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return int(num) if isinstance(val, int) else num


def _format_col_label(col) -> str:
    if hasattr(col, 'strftime'):
        return col.strftime('%Y-%m-%d')
    return str(col).split(' ')[0]


def _format_epoch(val, fmt: str = '%Y-%m-%d') -> str | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        try:
            return datetime.fromtimestamp(val, tz=timezone.utc).strftime(fmt)
        except (OverflowError, OSError, ValueError):
            return None
    return _format_col_label(val)


def _df_to_table(df, max_cols: int = 5) -> dict:
    """Convert a financial-statement DataFrame into JSON-safe periods + rows."""
    if df is None or getattr(df, 'empty', True):
        return {'periods': [], 'rows': []}
    cols = list(df.columns)
    try:
        cols = sorted(cols, reverse=True)
    except TypeError:
        pass
    cols = cols[:max_cols]
    periods = [_format_col_label(c) for c in cols]
    rows = []
    for label in df.index:
        vals = [_clean_num(df.loc[label, c]) for c in cols]
        if any(v is not None for v in vals):
            rows.append({'label': str(label), 'values': vals})
    return {'periods': periods, 'rows': rows}


def _format_record_cell(raw):
    cleaned = _clean_num(raw)
    if cleaned is not None:
        return cleaned
    if raw is None or isinstance(raw, (int, float)):
        return None
    s = str(raw)
    return s[:-9] if s.endswith(' 00:00:00') else s


def _df_to_records(df, limit: int = 12) -> list[dict]:
    """Convert a DataFrame (e.g. estimates/recommendations) to JSON-safe dicts."""
    if df is None or getattr(df, 'empty', True):
        return []
    head = df.head(limit)
    include_period = not all(isinstance(i, int) for i in head.index)
    records = []
    for idx, row in head.iterrows():
        entry = {'period': _format_col_label(idx)} if include_period else {}
        for col in df.columns:
            col_name = str(col)
            if col_name == 'URL' and not row[col]:
                continue
            entry[col_name] = _format_record_cell(row[col])
        records.append(entry)
    return records


def _compute_change(info: dict, price: float | None, prev: float | None):
    change = _clean_num(info.get('regularMarketChange'))
    pct = _clean_num(info.get('regularMarketChangePercent'))
    if change is None and price is not None and prev:
        change = round(price - prev, 4)
    if pct is None and change is not None and prev:
        pct = round((change / prev) * 100, 4)
    return change, pct


def _extract_next_earnings_date(cal) -> str | None:
    if not isinstance(cal, dict):
        return None
    dates = cal.get('Earnings Date')
    if isinstance(dates, (list, tuple)) and dates:
        return _format_col_label(dates[0])
    if dates is not None:
        return _format_col_label(dates)
    return None


def _compact_nested_news(c: dict) -> dict:
    provider = c.get('provider')
    canon = c.get('canonicalUrl')
    click = c.get('clickThroughUrl')
    url = (canon.get('url') if isinstance(canon, dict) else None) or (
        click.get('url') if isinstance(click, dict) else None
    )
    entry = {
        'title': c.get('title'),
        'summary': c.get('summary'),
        'pubDate': c.get('pubDate'),
        'provider': provider.get('displayName') if isinstance(provider, dict) else provider,
        'url': url,
    }
    return {k: v for k, v in entry.items() if v is not None}


def _compact_news_item(item):
    if isinstance(item, dict) and isinstance(item.get('content'), dict):
        return _compact_nested_news(item['content'])
    if isinstance(item, dict) and 'title' in item and 'link' in item:
        entry = {
            'title': item.get('title'),
            'summary': item.get('summary') or None,
            'pubDate': _format_epoch(item.get('providerPublishTime'), '%Y-%m-%dT%H:%M:%SZ'),
            'provider': item.get('publisher'),
            'url': item.get('link'),
        }
        return {k: v for k, v in entry.items() if v is not None}
    return item


def compact_news(items) -> list:
    """Shrink nested Ticker.news and flat Search.news payloads while keeping simple shapes."""
    if not isinstance(items, list):
        return [] if items is None else items
    return [_compact_news_item(item) for item in items[:10]]


@ttl_cached(maxsize=256, ttl=5 * _MINUTE, normalize_upper=False)
def search_tickers(query: str, limit: int = 8) -> list[dict]:
    """Search equities and ETFs by company name or symbol."""
    import yfinance as yf

    if not query:
        return []
    try:
        res = yf.Search(query, max_results=limit, news_count=0)
        quotes = getattr(res, 'quotes', None) or []
        out = []
        for q in quotes:
            sym = q.get('symbol')
            if not sym:
                continue
            out.append({
                'symbol': sym,
                'name': q.get('shortname') or q.get('longname') or sym,
                'exchange': q.get('exchDisp') or q.get('exchange') or '',
                'quoteType': q.get('quoteType') or '',
                'sector': q.get('sector') or '',
            })
        return out[:limit]
    except Exception as e:
        log.warning('search_tickers failed for %r: %s', query, e)
        return []


class _YahooProfiles:
    """One bounded queue for Yahoo's multi-request .info endpoint per worker."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.retry_at = 0
            self.delay = 0
            self.empty_responses = TTLCache(maxsize=2, ttl=60)

    def fetch(self, ticker):
        import yfinance as yf

        # A slow profile must not stall the rest of the watchlist. After a
        # cooldown only the lock holder probes Yahoo before the queue resumes.
        if not self.lock.acquire(timeout=2):
            return None
        try:
            if monotonic() < self.retry_at:
                return None
            try:
                info = yf.Ticker(ticker).info
            except Exception as exc:
                status = getattr(getattr(exc, 'response', None), 'status_code', None)
                message = str(exc).lower()
                limited = (status in (401, 403, 429) or type(exc).__name__ == 'YFRateLimitError'
                           or any(s in message for s in ('429', 'rate limited', 'too many requests', 'invalid crumb')))
                # yfinance can swallow HTTP 401 and then test membership in
                # None. Require two different tickers before inferring an outage.
                if isinstance(exc, TypeError) and 'nonetype' in message and 'not iterable' in message:
                    self.empty_responses[ticker] = True
                    limited = len(self.empty_responses) >= 2
                if limited:
                    self.delay = min(30 * _MINUTE, max(5 * _MINUTE, self.delay * 2))
                    self.retry_at = monotonic() + self.delay
                    log.warning('Yahoo profiles paused for %ds (%s)', self.delay, type(exc).__name__)
                else:
                    log.info('Full profile unavailable for %s (%s)', ticker, type(exc).__name__)
                return None
            if isinstance(info, dict) and any(
                (_clean_num(info.get(key)) or 0) > 0 for key in ('currentPrice', 'regularMarketPrice')
            ):
                self.delay = 0
                self.empty_responses.clear()
                return info
            return None
        finally:
            self.lock.release()


_profiles = _YahooProfiles()
_fundamentals = TTLCache(maxsize=256, ttl=30 * _MINUTE)
_fundamentals_lock = threading.Condition()
_CACHES.append((_fundamentals, _fundamentals_lock))
# Only carry company data into a fresh session quote. In particular, never
# carry currentPrice, change, session dates or volume across the two-minute TTL.
_PROFILE_FIELDS = """
    longName shortName sector industry website longBusinessSummary fullTimeEmployees averageVolume
    marketCap enterpriseValue trailingPE forwardPE trailingPegRatio pegRatio priceToBook priceToSalesTrailing12Months
    enterpriseToEbitda enterpriseToRevenue beta profitMargins operatingMargins grossMargins returnOnEquity
    returnOnAssets revenueGrowth earningsGrowth totalRevenue ebitda totalCash totalDebt debtToEquity currentRatio
    freeCashflow operatingCashflow sharesOutstanding dividendRate dividendYield payoutRatio exDividendDate
    targetLowPrice targetMeanPrice targetMedianPrice targetHighPrice recommendationKey recommendationMean
    numberOfAnalystOpinions
""".split()


@ttl_cached(maxsize=256, ttl=2 * _MINUTE)
def _quote_info(ticker: str) -> dict | None:
    with _fundamentals_lock:
        saved = _fundamentals.get(ticker)
    outage = None
    if saved is not None:
        try:
            fresh = fallback_quote(ticker)
            if fresh:
                return {**saved, **fresh}
        except QuoteUnavailable as exc:
            outage = exc

    info = _profiles.fetch(ticker)
    if info:
        with _fundamentals_lock:
            _fundamentals[ticker] = {k: info[k] for k in _PROFILE_FIELDS if k in info}
        return info
    if outage:
        raise outage
    if saved is not None:
        return None  # The fresh quote lookup already confirmed a missing symbol.

    if monotonic() < _profiles.retry_at:
        info = fallback_quote(ticker, prefer_cnbc=True)
    else:
        info = fallback_quote(ticker)
    if info:
        log.info('Quote fallback succeeded for %s via %s', ticker, info['quoteSource'])
    return info


@ttl_cached(maxsize=1, ttl=5 * _MINUTE)
def quote_fallback_healthy(ticker: str) -> bool:
    """Cache failures too, so repeated health probes don't amplify an outage."""
    try:
        info = fallback_quote(ticker)
        if info and info['currency'] == 'USD' and info['regularMarketPrice'] > 0:
            log.info('Quote fallback succeeded for %s via %s (health probe)', ticker, info['quoteSource'])
            return True
    except QuoteUnavailable:
        pass
    log.warning('Quote fallback health probe failed')
    return False


def get_stock_overview(ticker: str) -> dict | None:
    """Optional quote for batch results, comparisons and agent tools."""
    try:
        return lookup_stock_overview(ticker)
    except QuoteUnavailable:
        log.warning('Quote providers unavailable for %s', ticker)
        return None


def lookup_stock_overview(ticker: str) -> dict | None:
    """Preserve provider outages for the single-stock REST endpoint."""
    ticker = ticker.strip().upper()
    info = _quote_info(ticker)
    if not info:
        return None
    price = _clean_num(info.get('currentPrice'))
    if price is None or price <= 0:
        price = _clean_num(info.get('regularMarketPrice'))
    prev = _clean_num(info.get('regularMarketPreviousClose') or info.get('previousClose'))
    change, pct = _compute_change(info, price, prev)
    return {
        'symbol': info.get('symbol') or ticker,
        'quoteSource': info.get('quoteSource', 'Yahoo Finance'),
        'quoteTime': _format_epoch(info.get('regularMarketTime'), '%Y-%m-%dT%H:%M:%SZ'),
        'quoteDate': info.get('quoteDate'),
        'name': info.get('longName') or info.get('shortName') or ticker,
        'exchange': info.get('fullExchangeName') or info.get('exchange') or '',
        'currency': info.get('currency') or 'USD',
        'sector': info.get('sector') or '',
        'industry': info.get('industry') or '',
        'website': info.get('website') or '',
        'summary': info.get('longBusinessSummary') or '',
        'employees': _clean_num(info.get('fullTimeEmployees')),
        'price': price,
        'previousClose': prev,
        'change': change,
        'changePercent': pct,
        'open': _clean_num(info.get('regularMarketOpen') or info.get('open')),
        'dayLow': _clean_num(info.get('regularMarketDayLow') or info.get('dayLow')),
        'dayHigh': _clean_num(info.get('regularMarketDayHigh') or info.get('dayHigh')),
        'volume': _clean_num(info.get('regularMarketVolume') or info.get('volume')),
        'avgVolume': _clean_num(info.get('averageVolume')),
        'fiftyTwoWeekLow': _clean_num(info.get('fiftyTwoWeekLow')),
        'fiftyTwoWeekHigh': _clean_num(info.get('fiftyTwoWeekHigh')),
        'marketCap': _clean_num(info.get('marketCap')),
        'enterpriseValue': _clean_num(info.get('enterpriseValue')),
        'trailingPE': _clean_num(info.get('trailingPE')),
        'forwardPE': _clean_num(info.get('forwardPE')),
        'pegRatio': _clean_num(info.get('trailingPegRatio') or info.get('pegRatio')),
        'priceToBook': _clean_num(info.get('priceToBook')),
        'priceToSales': _clean_num(info.get('priceToSalesTrailing12Months')),
        'evToEbitda': _clean_num(info.get('enterpriseToEbitda')),
        'evToRevenue': _clean_num(info.get('enterpriseToRevenue')),
        'beta': _clean_num(info.get('beta')),
        'profitMargins': _clean_num(info.get('profitMargins')),
        'operatingMargins': _clean_num(info.get('operatingMargins')),
        'grossMargins': _clean_num(info.get('grossMargins')),
        'returnOnEquity': _clean_num(info.get('returnOnEquity')),
        'returnOnAssets': _clean_num(info.get('returnOnAssets')),
        'revenueGrowth': _clean_num(info.get('revenueGrowth')),
        'earningsGrowth': _clean_num(info.get('earningsGrowth')),
        'totalRevenue': _clean_num(info.get('totalRevenue')),
        'ebitda': _clean_num(info.get('ebitda')),
        'totalCash': _clean_num(info.get('totalCash')),
        'totalDebt': _clean_num(info.get('totalDebt')),
        'debtToEquity': _clean_num(info.get('debtToEquity')),
        'currentRatio': _clean_num(info.get('currentRatio')),
        'freeCashflow': _clean_num(info.get('freeCashflow')),
        'operatingCashflow': _clean_num(info.get('operatingCashflow')),
        'sharesOutstanding': _clean_num(info.get('sharesOutstanding')),
        'dividendRate': _clean_num(info.get('dividendRate')),
        'dividendYield': _clean_num(info.get('dividendYield')),
        'payoutRatio': _clean_num(info.get('payoutRatio')),
        'exDividendDate': _format_epoch(info.get('exDividendDate')),
        'targetLowPrice': _clean_num(info.get('targetLowPrice')),
        'targetMeanPrice': _clean_num(info.get('targetMeanPrice')),
        'targetMedianPrice': _clean_num(info.get('targetMedianPrice')),
        'targetHighPrice': _clean_num(info.get('targetHighPrice')),
        'recommendationKey': info.get('recommendationKey') or '',
        'recommendationMean': _clean_num(info.get('recommendationMean')),
        'numberOfAnalystOpinions': _clean_num(info.get('numberOfAnalystOpinions')),
    }


def fetch_history(ticker: str, *, interval: str = '1d', **window):
    """Repair a missing final daily bar only from a matching regular session."""
    import yfinance as yf

    instrument = yf.Ticker(ticker)
    hist = instrument.history(interval=interval, **window)
    if interval != '1d' or hist is None or hist.empty or _clean_num(hist['Close'].iloc[-1]) is not None:
        return hist

    # Yahoo sometimes supplies volume but no adjusted OHLC for today's session.
    # Never substitute today's quote for an older gap or an intraday candle.
    try:
        last = hist.index[-1]
        info = _quote_info(ticker)
        if not info or last.tzinfo is None:
            return hist
        session = info.get('quoteDate')
        if not session and info.get('regularMarketTime') is not None:
            session = datetime.fromtimestamp(info['regularMarketTime'], last.tzinfo).date().isoformat()
        if session != last.date().isoformat():
            return hist
        if _clean_num(info.get('regularMarketPrice')) is None:
            return hist
        hist = hist.copy()
        for column, field in [('Close', 'Price'), ('Open', 'Open'), ('High', 'DayHigh'), ('Low', 'DayLow')]:
            value = _clean_num(info.get('regularMarket' + field))
            if value is not None and column in hist and _clean_num(hist.at[last, column]) is None:
                hist.at[last, column] = value
    except Exception as e:
        log.warning('Could not recover final daily bar for %s: %s', ticker, e)
    return hist


@ttl_cached(maxsize=256, ttl=3 * _MINUTE)
def get_price_chart(ticker: str, range_key: str = '3m', *, daily: bool = False) -> list[dict]:
    """Return OHLCV chart points for a predefined time window."""
    period, interval = CHART_RANGES.get(range_key, CHART_RANGES['3m'])
    if daily:
        interval = '1d'
    intraday = interval.endswith('m')
    try:
        hist = fetch_history(ticker, period=period, interval=interval)
    except Exception as e:
        log.warning('get_price_chart failed for %s (%s): %s', ticker, range_key, e)
        return []
    if hist is None or getattr(hist, 'empty', True):
        return []
    points = []
    for idx, row in hist.iterrows():
        close = _clean_num(row.get('Close'))
        if close is None:
            continue
        date_str = idx.strftime('%Y-%m-%d %H:%M') if intraday and hasattr(idx, 'strftime') else _format_col_label(idx)
        points.append({
            'date': date_str,
            'close': round(close, 4),
            'open': _clean_num(row.get('Open')),
            'high': _clean_num(row.get('High')),
            'low': _clean_num(row.get('Low')),
            'volume': _clean_num(row.get('Volume')),
        })
    return points


@ttl_cached(maxsize=256, ttl=24 * _HOUR)
def get_financial_statements(ticker: str, period: str = 'annual') -> dict:
    """Return income statement, balance sheet, and cash flow tables."""
    import yfinance as yf

    try:
        t = yf.Ticker(ticker)
        if period == 'quarterly':
            inc, bal, cf = t.quarterly_income_stmt, t.quarterly_balance_sheet, t.quarterly_cash_flow
        else:
            inc, bal, cf = t.income_stmt, t.balance_sheet, t.cash_flow
        return {
            'ticker': ticker,
            'period': period,
            'income': _df_to_table(inc),
            'balance': _df_to_table(bal),
            'cashflow': _df_to_table(cf),
        }
    except Exception as e:
        log.warning('get_financial_statements failed for %s (%s): %s', ticker, period, e)
        empty = {'periods': [], 'rows': []}
        return {'ticker': ticker, 'period': period, 'income': empty, 'balance': empty, 'cashflow': empty}


@ttl_cached(maxsize=256, ttl=6 * _HOUR)
def get_analyst_forecast(ticker: str) -> dict:
    """Return analyst price targets, consensus recommendations, and EPS/revenue estimates."""
    import yfinance as yf

    try:
        t = yf.Ticker(ticker)
        targets = t.analyst_price_targets if isinstance(t.analyst_price_targets, dict) else {}
        clean_targets = {str(k): _clean_num(v) for k, v in targets.items()}
        return {
            'ticker': ticker,
            'priceTargets': clean_targets,
            'recommendations': _df_to_records(t.recommendations_summary, limit=4),
            'earningsEstimate': _df_to_records(t.earnings_estimate, limit=4),
            'revenueEstimate': _df_to_records(t.revenue_estimate, limit=4),
            'earningsHistory': _df_to_records(t.earnings_history, limit=8),
            'nextEarningsDate': _extract_next_earnings_date(t.calendar),
        }
    except Exception as e:
        log.warning('get_analyst_forecast failed for %s: %s', ticker, e)
        return {
            'ticker': ticker,
            'priceTargets': {},
            'recommendations': [],
            'earningsEstimate': [],
            'revenueEstimate': [],
            'earningsHistory': [],
            'nextEarningsDate': None,
        }


@ttl_cached(maxsize=256, ttl=24 * _HOUR)
def get_dividends_history(ticker: str) -> dict:
    """Return dividend summary metrics and recent cash payout history."""
    import yfinance as yf

    overview = get_stock_overview(ticker) or {}
    history = []
    try:
        divs = yf.Ticker(ticker).dividends
        if divs is not None and not getattr(divs, 'empty', True):
            for idx, val in divs.tail(20).iloc[::-1].items():
                amt = _clean_num(val)
                if amt is not None:
                    history.append({'date': _format_col_label(idx), 'amount': amt})
    except Exception as e:
        log.warning('get_dividends_history failed for %s: %s', ticker, e)
    return {
        'ticker': ticker,
        'dividendRate': overview.get('dividendRate'),
        'dividendYield': overview.get('dividendYield'),
        'payoutRatio': overview.get('payoutRatio'),
        'exDividendDate': overview.get('exDividendDate'),
        'history': history,
    }


def _company_news(ticker: str) -> list:
    """Find news tagged to another listing of the same company."""
    import yfinance as yf

    name = (get_stock_overview(ticker) or {}).get('name')
    if not name or name == ticker:
        return []
    search = yf.Search(name.removesuffix(' Limited'), max_results=5, news_count=10)
    symbols = {ticker}
    for quote in search.quotes or []:
        if quote.get('longname') == name and quote.get('symbol'):
            symbols.add(quote['symbol'])
    return compact_news([
        item for item in search.news or []
        if isinstance(item, dict) and symbols.intersection(item.get('relatedTickers') or [])
    ])


@ttl_cached(maxsize=256, ttl=15 * _MINUTE)
def get_stock_news_list(ticker: str) -> list:
    """Return compacted recent news items, falling back to yf.Search when Ticker.news fails."""
    import yfinance as yf

    try:
        raw = yf.Ticker(ticker).news
        if isinstance(raw, list) and raw:
            return compact_news(raw)
    except Exception as e:
        log.debug('Ticker.news failed for %s (%s); falling back to yf.Search', ticker, e)
    try:
        search_res = yf.Search(ticker, max_results=1, news_count=10)
        raw = getattr(search_res, 'news', None)
        if isinstance(raw, list) and raw:
            return compact_news(raw)
    except Exception as e:
        log.warning('News search failed for %s: %s', ticker, e)
    if '.' in ticker:
        try:
            return _company_news(ticker)
        except Exception as e:
            log.warning('Company news search failed for %s: %s', ticker, e)
    return []


def _normalize_screener_quote(q: dict) -> dict:
    return {
        'symbol': q.get('symbol') or '',
        'name': q.get('shortName') or q.get('longName') or q.get('symbol') or '',
        'price': _clean_num(q.get('regularMarketPrice')),
        'change': _clean_num(q.get('regularMarketChange')),
        'changePercent': _clean_num(q.get('regularMarketChangePercent')),
        'marketCap': _clean_num(q.get('marketCap')),
        'trailingPE': _clean_num(q.get('trailingPE')),
        'volume': _clean_num(q.get('regularMarketVolume')),
        'sector': q.get('sector') or '',
        'fiftyTwoWeekChange': _clean_num(q.get('fiftyTwoWeekChangePercent')),
    }


def _build_screener_query(
    sector: str | None,
    min_cap: float | None,
    max_pe: float | None,
    min_change: float | None,
):
    import yfinance as yf

    clauses = [yf.EquityQuery('eq', ['region', 'us'])]
    if sector:
        clauses.append(yf.EquityQuery('eq', ['sector', sector]))
    if min_cap is not None:
        clauses.append(yf.EquityQuery('gt', ['intradaymarketcap', min_cap]))
    if max_pe is not None:
        clauses.append(yf.EquityQuery('gt', ['peratio.lasttwelvemonths', 0]))
        clauses.append(yf.EquityQuery('lt', ['peratio.lasttwelvemonths', max_pe]))
    if min_change is not None:
        clauses.append(yf.EquityQuery('gt', ['percentchange', min_change]))
    return clauses[0] if len(clauses) == 1 else yf.EquityQuery('and', clauses)


@ttl_cached(maxsize=64, ttl=3 * _MINUTE, normalize_upper=False)
def get_screener_results(
    preset: str | None = None,
    *,
    sector: str | None = None,
    min_cap: float | None = None,
    max_pe: float | None = None,
    min_change: float | None = None,
    count: int = 25,
) -> list[dict]:
    """Run either a predefined Yahoo Finance mover/screener or a custom EquityQuery."""
    import yfinance as yf

    try:
        if preset in ALLOWED_PRESETS:
            resp = yf.screen(preset, count=count)
        else:
            query = _build_screener_query(sector, min_cap, max_pe, min_change)
            resp = yf.screen(query, size=count, sortField='intradaymarketcap', sortAsc=False)
        quotes = resp.get('quotes', []) if isinstance(resp, dict) else []
        return [_normalize_screener_quote(q) for q in quotes if q.get('symbol')][:count]
    except Exception as e:
        log.warning('get_screener_results failed (preset=%s): %s', preset, e)
        return []


def _normalize_chart_series(points: list[dict]) -> list[dict]:
    if not points:
        return []
    base = points[0]['close']
    if not base:
        return []
    return [
        {
            'date': p['date'],
            'close': p['close'],
            'pct': round(((p['close'] - base) / base) * 100, 2),
        }
        for p in points
    ]


def compare_tickers(tickers: list[str], range_key: str = '1y') -> dict:
    """Concurrently fetch overviews and normalized % return series for 2-4 tickers."""
    cleaned = []
    for t in tickers:
        sym = t.strip().upper()
        if sym and sym not in cleaned:
            cleaned.append(sym)
    cleaned = cleaned[:4]

    def _fetch_one(sym: str):
        return sym, get_stock_overview(sym), get_price_chart(sym, range_key)

    overviews: dict[str, dict | None] = {}
    series: dict[str, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for sym, ov, chart in pool.map(_fetch_one, cleaned):
            overviews[sym] = ov
            series[sym] = _normalize_chart_series(chart)
    return {
        'tickers': cleaned,
        'range': range_key,
        'overviews': overviews,
        'series': series,
    }


@ttl_cached(maxsize=256, ttl=_HOUR)
def _watchlist_target(ticker):
    # Cache missing targets too. Refreshing prices should never hammer Nasdaq.
    return {'nasdaqOneYearTarget': nasdaq_target(ticker)}


def _watchlist_quote(ticker):
    quote = get_stock_overview(ticker)
    if (quote and quote['quoteSource'] in ('CNBC', 'Nasdaq', 'Yahoo Finance history', 'Yahoo Finance chart')
            and quote['currency'] == 'USD' and not quote['targetMeanPrice']):
        return {**quote, **_watchlist_target(ticker)}
    return quote


def get_quotes_batch(tickers: list[str]) -> list[dict]:
    """Fetch live overview snapshots concurrently for a list of watchlist tickers."""
    cleaned = list(dict.fromkeys(t.strip().upper() for t in tickers if t.strip()))
    if not cleaned:
        return []
    with ThreadPoolExecutor(max_workers=min(3, len(cleaned))) as pool:
        results = list(pool.map(_watchlist_quote, cleaned))
    return [r for r in results if r is not None]


def _build_historical_rows(points: list[dict]) -> tuple[list[dict], list[float], list[float]]:
    rows = []
    changes: list[float] = []
    turnovers: list[float] = []
    prev_close = None
    for p in points:
        close = p['close']
        vol = p.get('volume')
        chg = round(((close - prev_close) / prev_close) * 100, 2) if prev_close else None
        turnover = round(close * vol, 2) if vol is not None else None
        if chg is not None:
            changes.append(chg)
        if turnover is not None:
            turnovers.append(turnover)
        rows.append({
            'date': p['date'],
            'open': p.get('open'),
            'high': p.get('high'),
            'low': p.get('low'),
            'close': close,
            'volume': vol,
            'changePct': chg,
            'turnover': turnover,
        })
        prev_close = close
    rows.reverse()
    return rows, changes, turnovers


def get_historical_stats(ticker: str, range_key: str = '3m') -> dict:
    """Return period price statistics (up/down days, turnover) and OHLCV rows."""
    # The chart downsamples five years to weeks, but these stats count days.
    if CHART_RANGES.get(range_key, (None, '1d'))[1] == '1d':
        points = get_price_chart(ticker, range_key)
    else:
        points = get_price_chart(ticker, range_key, daily=True)
    if not points:
        return {'ticker': ticker, 'range': range_key, 'stats': None, 'rows': []}
    rows, changes, turnovers = _build_historical_rows(points)
    closes = [p['close'] for p in points]
    first, last = closes[0], closes[-1]
    stats = {
        'periodHigh': max(closes),
        'periodLow': min(closes),
        'periodAvg': round(sum(closes) / len(closes), 2),
        'upDays': sum(1 for c in changes if c > 0),
        'downDays': sum(1 for c in changes if c < 0),
        'flatDays': sum(1 for c in changes if c == 0),
        'maxDailyGainPct': max(changes) if changes else None,
        'maxDailyDropPct': min(changes) if changes else None,
        'totalReturnPct': round(((last - first) / first) * 100, 2) if first else None,
        'avgTurnover': round(sum(turnovers) / len(turnovers), 2) if turnovers else None,
        'totalTurnover': round(sum(turnovers), 2) if turnovers else None,
    }
    return {'ticker': ticker, 'range': range_key, 'stats': stats, 'rows': rows}


def _safe_records(t, attr: str, limit: int) -> list[dict]:
    try:
        df = getattr(t, attr, None)
        return _df_to_records(df, limit=limit)
    except Exception as e:
        log.warning('Reading %s failed: %s', attr, e)
        return []


@ttl_cached(maxsize=256, ttl=24 * _HOUR)
def get_holders_and_insiders(ticker: str) -> dict:
    """Return major holders, institutional holders, insider trades, and upgrades/downgrades."""
    import yfinance as yf

    try:
        t = yf.Ticker(ticker)
        return {
            'ticker': ticker,
            'majorHolders': _safe_records(t, 'major_holders', 10),
            'institutionalHolders': _safe_records(t, 'institutional_holders', 15),
            'insiderTransactions': _safe_records(t, 'insider_transactions', 20),
            'upgradesDowngrades': _safe_records(t, 'upgrades_downgrades', 15),
        }
    except Exception as e:
        log.warning('get_holders_and_insiders failed for %s: %s', ticker, e)
        return {
            'ticker': ticker,
            'majorHolders': [],
            'institutionalHolders': [],
            'insiderTransactions': [],
            'upgradesDowngrades': [],
        }


def _normalize_filing(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    url = item.get('edgarUrl')
    if not url and isinstance(item.get('exhibits'), dict):
        exhibits = item['exhibits']
        url = exhibits.get('10-K') or exhibits.get('10-Q') or next(iter(exhibits.values()), None)
    return {
        'date': str(item.get('date') or '')[:10],
        'type': str(item.get('type') or ''),
        'title': str(item.get('title') or ''),
        'edgarUrl': url or '',
    }


@ttl_cached(maxsize=256, ttl=24 * _HOUR)
def get_sec_filings(ticker: str) -> list[dict]:
    """Return recent SEC filings (10-K, 10-Q, 8-K) with EDGAR links."""
    import yfinance as yf

    try:
        raw = yf.Ticker(ticker).sec_filings
        if not isinstance(raw, list):
            return []
        out = [_normalize_filing(item) for item in raw[:25]]
        return [f for f in out if f and (f['type'] or f['title'])]
    except Exception as e:
        log.warning('get_sec_filings failed for %s: %s', ticker, e)
        return []


DISCOVER_UNIVERSE = ('^GSPC', 'AAPL', 'NVDA', 'MSFT', 'TSLA', 'AMZN', 'META', 'GOOGL')


def _story_questions(title: str, tickers: list[str]) -> list[str]:
    primary = tickers[0] if tickers else 'the S&P 500'
    return [
        f'How could "{title[:65]}" affect {primary}\'s valuation and outlook?',
        f'Summarise {primary}\'s current price trend, analyst targets, and financial health.',
        f'What are the key risks and catalysts for {primary} right now?',
    ]


def _merge_discover_items(per_symbol: list[tuple[str, list]]) -> list[dict]:
    by_key: dict[str, dict] = {}
    for sym, items in per_symbol:
        pill = 'SPY' if sym == '^GSPC' else sym
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            title = (item.get('title') or '').strip()
            if not title:
                continue
            dedup = (item.get('url') or title).lower()
            if dedup in by_key:
                if pill not in by_key[dedup]['tickers']:
                    by_key[dedup]['tickers'].append(pill)
                continue
            by_key[dedup] = {
                'id': f'{pill}-{idx}-{abs(hash(dedup)) % 100000}',
                'title': title,
                'summary': (item.get('summary') or '').strip(),
                'pubDate': item.get('pubDate') or '',
                'provider': item.get('provider') or 'Market News',
                'url': item.get('url') or '',
                'tickers': [pill],
            }
    stories = sorted(by_key.values(), key=lambda s: s['pubDate'], reverse=True)
    for s in stories:
        s['relatedQuestions'] = _story_questions(s['title'], s['tickers'])
    return stories


@ttl_cached(maxsize=4, ttl=10 * _MINUTE, normalize_upper=False)
def _fetch_discover_cached(_key: str = 'discover') -> list[dict]:
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            news_lists = list(pool.map(get_stock_news_list, DISCOVER_UNIVERSE))
        return _merge_discover_items(list(zip(DISCOVER_UNIVERSE, news_lists)))
    except Exception as e:
        log.warning('get_discover_feed failed: %s', e)
        return []


def get_discover_feed(limit: int = 18) -> list[dict]:
    """Return a deduplicated, newest-first market news feed with follow-up prompts."""
    return _fetch_discover_cached('discover')[:limit]
