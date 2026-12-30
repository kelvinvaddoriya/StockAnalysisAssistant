"""
REST routes for stock profiles, market movers/screener, comparison, and watchlists.

Built via `create_market_router(require_user, get_db)` so `main.py` can mount it
without circular imports and tests can monkeypatch `main.db` cleanly.
"""
import logging
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from db_reads import execute_select
from quote_fallback import QuoteUnavailable
from market_data import (
    ALLOWED_PRESETS,
    ALLOWED_SECTORS,
    CHART_RANGES,
    compare_tickers,
    get_analyst_forecast,
    get_discover_feed,
    get_dividends_history,
    get_financial_statements,
    get_historical_stats,
    get_holders_and_insiders,
    get_price_chart,
    get_quotes_batch,
    get_screener_results,
    get_sec_filings,
    get_stock_news_list,
    lookup_stock_overview,
    search_tickers,
)

log = logging.getLogger(__name__)

_TICKER_RE = re.compile(r'^[A-Za-z0-9.\-^=]{1,15}$')
_MAX_WATCHLIST_ITEMS = 50


def _clean_ticker(raw: str) -> str:
    sym = raw.strip().upper()
    if not _TICKER_RE.fullmatch(sym):
        raise HTTPException(status_code=422, detail='Invalid ticker symbol')
    return sym


class WatchlistItemIn(BaseModel):
    ticker: str = Field(min_length=1, max_length=15)
    notes: str = Field(default='', max_length=280)


def _handle_market_search(q: str = '', limit: int = 8):
    clean = q.strip()
    if not clean:
        return []
    return search_tickers(clean, max(1, min(limit, 15)))


def _handle_market_movers(preset: str = 'day_gainers', count: int = 25):
    if preset not in ALLOWED_PRESETS:
        raise HTTPException(status_code=422, detail='Invalid mover preset')
    return {'preset': preset, 'quotes': get_screener_results(preset, count=max(1, min(count, 50)))}


def _handle_market_screener(
    sector: str | None = None,
    min_cap: float | None = None,
    max_pe: float | None = None,
    min_change: float | None = None,
    count: int = 25,
):
    clean_sector = sector.strip() if sector else None
    if clean_sector and clean_sector not in ALLOWED_SECTORS:
        raise HTTPException(status_code=422, detail='Invalid sector')
    quotes = get_screener_results(
        None,
        sector=clean_sector,
        min_cap=min_cap,
        max_pe=max_pe,
        min_change=min_change,
        count=max(1, min(count, 50)),
    )
    return {'quotes': quotes}


def _handle_market_compare(tickers: str = '', range_key: str = '1y'):
    if range_key not in CHART_RANGES:
        raise HTTPException(status_code=422, detail='Invalid chart range')
    parsed = []
    for part in tickers.split(','):
        if part.strip():
            sym = _clean_ticker(part)
            if sym not in parsed:
                parsed.append(sym)
    if len(parsed) < 2 or len(parsed) > 4:
        raise HTTPException(status_code=422, detail='Provide between 2 and 4 unique tickers')
    return compare_tickers(parsed, range_key)


def _handle_list_watchlist(db, user_id: str):
    if not db:
        return []
    try:
        res = execute_select(
            db.table('watchlist')
            .select('ticker, notes, created_at')
            .eq('user_id', user_id)
            .order('created_at', desc=True)
        )
        rows = res.data or []
    except Exception as e:
        log.error('List watchlist failed for user %s: %s', user_id, e)
        raise HTTPException(status_code=503, detail='Database temporarily unavailable')
    quotes = {q['symbol']: q for q in get_quotes_batch([r['ticker'] for r in rows])}
    return [
        {
            'ticker': r['ticker'],
            'notes': r.get('notes', ''),
            'created_at': r.get('created_at'),
            'quote': quotes.get(r['ticker']),
        }
        for r in rows
    ]


def _handle_add_watchlist(db, user_id: str, item: WatchlistItemIn):
    sym = _clean_ticker(item.ticker)
    if not db:
        return {'ok': False, 'error': 'no db'}
    try:
        existing = db.table('watchlist').select('ticker,notes').eq('user_id', user_id).execute()
        current_tickers = {r['ticker']: r.get('notes', '') for r in (existing.data or [])}
        if sym in current_tickers and ('notes' not in item.model_fields_set or current_tickers[sym] == item.notes.strip()):
            return {'ok': True, 'ticker': sym}
        if sym not in current_tickers and len(current_tickers) >= _MAX_WATCHLIST_ITEMS:
            raise HTTPException(status_code=400, detail=f'Watchlist limit ({_MAX_WATCHLIST_ITEMS}) reached')
        db.table('watchlist').upsert(
            {'user_id': user_id, 'ticker': sym, 'notes': item.notes.strip()},
            on_conflict='user_id,ticker',
        ).execute()
        return {'ok': True, 'ticker': sym}
    except HTTPException:
        raise
    except Exception as e:
        log.error('Add watchlist failed for user %s (%s): %s', user_id, sym, e)
        raise HTTPException(status_code=503, detail='Database temporarily unavailable')


def _handle_delete_watchlist(db, user_id: str, ticker: str):
    sym = _clean_ticker(ticker)
    if not db:
        return {'ok': False, 'error': 'no db'}
    try:
        db.table('watchlist').delete().eq('user_id', user_id).eq('ticker', sym).execute()
        return {'ok': True, 'ticker': sym}
    except Exception as e:
        log.error('Delete watchlist failed for user %s (%s): %s', user_id, sym, e)
        raise HTTPException(status_code=503, detail='Database temporarily unavailable')


def _register_market_routes(router: APIRouter, auth_dep) -> None:
    @router.get('/api/market/search')
    def market_search(q: str = '', limit: int = 8, user: dict = auth_dep):
        return _handle_market_search(q, limit)

    @router.get('/api/market/movers')
    def market_movers(preset: str = 'day_gainers', count: int = 25, user: dict = auth_dep):
        return _handle_market_movers(preset, count)

    @router.get('/api/market/screener')
    def market_screener(
        sector: str | None = None,
        min_cap: float | None = None,
        max_pe: float | None = None,
        min_change: float | None = None,
        count: int = 25,
        user: dict = auth_dep,
    ):
        return _handle_market_screener(sector, min_cap, max_pe, min_change, count)

    @router.get('/api/market/compare')
    def market_compare(tickers: str = '', range: str = '1y', user: dict = auth_dep):
        return _handle_market_compare(tickers, range)

    @router.get('/api/market/discover')
    def market_discover(limit: int = 18, user: dict = auth_dep):
        return {'stories': get_discover_feed(max(1, min(limit, 30)))}


def _register_stock_routes(router: APIRouter, auth_dep) -> None:
    @router.get('/api/stocks/{ticker}/overview')
    def stock_overview(ticker: str, user: dict = auth_dep):
        sym = _clean_ticker(ticker)
        try:
            data = lookup_stock_overview(sym)
        except QuoteUnavailable as exc:
            raise HTTPException(status_code=503, detail='Price data temporarily unavailable. Please retry shortly.') from exc
        if not data:
            raise HTTPException(status_code=404, detail=f'Ticker "{sym}" not found')
        return data

    @router.get('/api/stocks/{ticker}/chart')
    def stock_chart(ticker: str, range: str = '3m', user: dict = auth_dep):
        sym = _clean_ticker(ticker)
        if range not in CHART_RANGES:
            raise HTTPException(status_code=422, detail='Invalid chart range')
        return {'ticker': sym, 'range': range, 'points': get_price_chart(sym, range)}

    @router.get('/api/stocks/{ticker}/financials')
    def stock_financials(ticker: str, period: str = 'annual', user: dict = auth_dep):
        sym = _clean_ticker(ticker)
        if period not in ('annual', 'quarterly'):
            raise HTTPException(status_code=422, detail='Invalid financial period')
        return get_financial_statements(sym, period)

    @router.get('/api/stocks/{ticker}/forecast')
    def stock_forecast(ticker: str, user: dict = auth_dep):
        return get_analyst_forecast(_clean_ticker(ticker))

    @router.get('/api/stocks/{ticker}/dividends')
    def stock_dividends(ticker: str, user: dict = auth_dep):
        return get_dividends_history(_clean_ticker(ticker))

    @router.get('/api/stocks/{ticker}/news')
    def stock_news(ticker: str, user: dict = auth_dep):
        sym = _clean_ticker(ticker)
        return {'ticker': sym, 'items': get_stock_news_list(sym)}


def _register_stock_insight_routes(router: APIRouter, auth_dep) -> None:
    @router.get('/api/stocks/{ticker}/history')
    def stock_history(ticker: str, range: str = '3m', user: dict = auth_dep):
        sym = _clean_ticker(ticker)
        if range not in CHART_RANGES:
            raise HTTPException(status_code=422, detail='Invalid chart range')
        return get_historical_stats(sym, range)

    @router.get('/api/stocks/{ticker}/holders')
    def stock_holders(ticker: str, user: dict = auth_dep):
        return get_holders_and_insiders(_clean_ticker(ticker))

    @router.get('/api/stocks/{ticker}/filings')
    def stock_filings(ticker: str, user: dict = auth_dep):
        sym = _clean_ticker(ticker)
        return {'ticker': sym, 'filings': get_sec_filings(sym)}


def _register_watchlist_routes(router: APIRouter, auth_dep, get_db) -> None:
    @router.get('/api/watchlist')
    def list_watchlist(user: dict = auth_dep):
        return _handle_list_watchlist(get_db(), user['id'])

    @router.post('/api/watchlist')
    def add_watchlist(item: WatchlistItemIn, user: dict = auth_dep):
        return _handle_add_watchlist(get_db(), user['id'], item)

    @router.delete('/api/watchlist/{ticker}')
    def delete_watchlist(ticker: str, user: dict = auth_dep):
        return _handle_delete_watchlist(get_db(), user['id'], ticker)


def create_market_router(require_user, get_db) -> APIRouter:
    """Create the FastAPI APIRouter for market data and watchlists."""
    router = APIRouter()
    auth_dep = Depends(require_user)
    _register_market_routes(router, auth_dep)
    _register_stock_routes(router, auth_dep)
    _register_stock_insight_routes(router, auth_dep)
    _register_watchlist_routes(router, auth_dep, get_db)
    return router
