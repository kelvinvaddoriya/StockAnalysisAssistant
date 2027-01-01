"""Price German buybacks by ISIN. Keep daily exchange data independent of intraday services."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import logging

from .api import ROWS
from .issuers import FEEDS
from .sources import ARCHIVE
from .store import db
from .venues import Snapshot, daily_prices

log = logging.getLogger(__name__)
# Missing or unreliable .DE mappings. Never retry a guessed symbol for these ISINs.
VENUE_ONLY = {'DE0005110001', 'DE000A1RFMZ1', 'DE000A12B8Z4'}
SYMBOLS = {r['isin']: r['ticker'] for r in [*ARCHIVE, *FEEDS.values()] if r['ticker']}


def save(cur, isin, feed, snapshot, provider):
    cur.execute("""INSERT INTO tender.market_quotes(isin,feed,price,currency,venue,provider,indicative,as_of)
        VALUES(%s,%s,%s,'EUR',%s,%s,%s,%s) ON CONFLICT(isin,feed) DO UPDATE SET
          price=excluded.price, venue=excluded.venue, provider=excluded.provider, indicative=excluded.indicative,
          as_of=excluded.as_of, checked=now()
        WHERE excluded.as_of >= tender.market_quotes.as_of""",
                (isin, feed, snapshot.price, snapshot.venue, provider, snapshot.indicative, snapshot.as_of))


def update_intraday(pool, row):
    from market_data import get_stock_overview
    isin = row['isin']
    ticker = SYMBOLS.get(isin)
    if row['recent'] or isin in VENUE_ONLY or not ticker or ticker != row['ticker']:
        return
    try:
        symbol = ticker + '.DE'
        q = get_stock_overview(symbol)
        if not q or q['currency'] != 'EUR' or q['symbol'].upper() != symbol or not q.get('quoteTime'):
            return
        stamp = datetime.fromisoformat(q['quoteTime'])
        now = datetime.now(timezone.utc)
        price = Decimal(str(q['price']))
        if not price.is_finite() or price <= 0 or not now - timedelta(days=7) <= stamp <= now:
            return
        with db(pool) as cur:
            save(cur, isin, 'intraday', Snapshot(price, stamp, q.get('exchange') or symbol, False), q['quoteSource'])
    except Exception as exc:
        log.info('Optional intraday quote unavailable for %s (%s)', ticker, type(exc).__name__)


def refresh_quotes(pool):
    with db(pool) as cur:
        rows = cur.execute("""SELECT DISTINCT o.isin,o.ticker,COALESCE(
                m.checked>now()-interval '15 minutes',false) recent FROM tender.offers o
            LEFT JOIN tender.market_quotes m ON m.isin=o.isin AND m.feed='intraday'
            WHERE o.country='DE' AND o.currency='EUR'""").fetchall()
    try:
        daily = daily_prices({r['isin'] for r in rows})
        with db(pool) as cur:
            for isin, snapshot in daily.items():
                save(cur, isin, 'daily', snapshot, 'Sparcero')
    except Exception as exc:
        log.warning('Tender daily price refresh unavailable (%s)', type(exc).__name__)
    for row in rows:
        update_intraday(pool, row)
    # Verify the same age, currency and security filters as the table and CSV.
    with db(pool) as cur:
        results = cur.execute(ROWS + """SELECT DISTINCT isin,ticker,market,quote_venue,indicative,as_of,quote_feed
                              FROM offers WHERE country='DE' AND currency='EUR' ORDER BY isin""").fetchall()
    missing = []
    for r in results:
        if r['market'] is None:
            missing.append(r['ticker'] or r['isin'])
        elif r['quote_feed'] == 'daily':
            log.info('Tender daily %s %s EUR %s venue=%s indicative=%s as_of=%s',
                     r['ticker'] or '-', r['isin'], r['market'], r['quote_venue'], r['indicative'], r['as_of'].isoformat())
    return missing
