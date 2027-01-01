"""One bounded synchronization. Run with python -m buybacks.sync after migration."""
from datetime import datetime, timedelta, timezone
import logging
import os
import time
from urllib.parse import urlsplit

import httpx
from psycopg.types.json import Jsonb

from .automatic import automatic
from .sources import AGENT, ARCHIVE, INDEXES, Fetcher
from .store import clock_alerts, db, historical, stage

log = logging.getLogger(__name__)


def claim(pool, *, automatic=False):
    with db(pool) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('bourse.tender.sync'))")
        cur.execute("""UPDATE tender.runs SET finished=now(),outcome='failed'
                       WHERE outcome='running' AND started<now()-interval '15 minutes'""")
        cooldown = timedelta(hours=1) if automatic else timedelta(minutes=5)
        if cur.execute("""SELECT 1 FROM tender.runs WHERE outcome='running'
                    OR started>now()-%s""", (cooldown,)).fetchone():
            return None
        return cur.execute("INSERT INTO tender.runs DEFAULT VALUES RETURNING id").fetchone()['id']


def keep_current(pool, stop):
    """Cover scheduler delays on awake instances. Give the waking workflow first priority."""
    if stop.wait(30):
        return
    while not stop.is_set():
        try:
            job = claim(pool, automatic=True)
            if job:
                run(pool, job)
        except Exception:
            log.exception('Could not run automatic tender refresh')
        stop.wait(300)


def refresh_quotes(pool):
    from market_data import get_stock_overview
    with db(pool) as cur:
        tickers = cur.execute("""SELECT DISTINCT o.ticker FROM tender.offers o
          LEFT JOIN tender.quotes q ON q.ticker=o.ticker
          WHERE country='DE' AND o.ticker IS NOT NULL AND o.exchange='Frankfurt'
            AND (q.checked IS NULL OR q.checked < now()-interval '15 minutes')
          LIMIT 20""").fetchall()
    missing = []
    for row in tickers:
        ticker = row['ticker']
        try:
            q = get_stock_overview(ticker + '.DE')
            if not q or q['currency'] != 'EUR' or q['symbol'].upper() != ticker + '.DE' or not q['price']:
                missing.append(ticker)
                continue
            with db(pool) as cur:
                cur.execute("""INSERT INTO tender.quotes(ticker,price,currency,provider,as_of)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT(ticker) DO UPDATE SET price=excluded.price,
                    currency=excluded.currency,provider=excluded.provider,as_of=excluded.as_of,checked=now()""",
                            (ticker, q['price'], q['currency'], q['quoteSource'], q['quoteTime'] or q['quoteDate']))
        except Exception as exc:
            log.warning('Tender quote unavailable: %s', type(exc).__name__)
            missing.append(ticker)
    return missing


def resume_sources(pool, fetcher, now, queue):
    with db(pool) as cur:
        for item in cur.execute("SELECT url,retry_after FROM tender.sources WHERE retry_after>now()").fetchall():
            host = urlsplit(item['url']).netloc
            wait = int((item['retry_after'] - now).total_seconds()) + 1
            fetcher.blocked[host] = max(fetcher.blocked.get(host, 0), wait)
        # Continue monitoring published URLs even after they rotate off a news index.
        for item in cur.execute("""SELECT DISTINCT d.url FROM tender.documents d
                JOIN tender.offers o ON o.id=d.offer_id WHERE NOT o.cancelled AND NOT o.result""").fetchall():
            if item['url'] not in queue:
                queue.append(item['url'])


def fetch_source(pool, fetcher, url, archive, stats, now):
    with db(pool) as cur:
        cached = cur.execute("SELECT * FROM tender.sources WHERE url=%s", (url,)).fetchone() or {}
    if url in archive and cached.get('checked') and not cached.get('failure') and (
            cached['checked'] > now - timedelta(days=7)):
        item = cached
    else:
        item = fetcher.get(url, cached)
        stats['checked'] += 1
        item['checked'] = now
        if cached.get('extracted') and not item['extracted'] and item['digest'] != cached['digest']:
            item['extracted'] = {'review': 'Announcement changed. Recheck all terms before publishing.'}
        with db(pool) as cur:
            cur.execute("""INSERT INTO tender.sources(url,digest,checked,etag,modified,links,extracted)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(url) DO UPDATE SET
                digest=excluded.digest,checked=excluded.checked,etag=excluded.etag,modified=excluded.modified,
                links=excluded.links,extracted=excluded.extracted,failure=NULL,retry_after=NULL""",
                        (url, item['digest'], now, item['etag'], item['modified'],
                         Jsonb(item['links']), Jsonb(item['extracted'])))
    return item


def stage_notice(pool, url, archive, item, stats):
    mismatch = False
    if url in archive:
        entry, key = archive[url]
        mismatch = entry[key]['sha256'] != item['digest']
    if mismatch or (url not in archive and item['extracted']):
        with db(pool) as cur:
            draft = stage(cur, url, item['digest'], item['extracted'],
                          'Changed archive fingerprint' if mismatch else 'Verify terms and issuer')
            if draft:
                published = False
                if not mismatch:
                    try:
                        published = automatic(cur, draft)
                    except ValueError:
                        pass  # Keep the draft for review.
                stats['imported' if published else 'pending'] += 1
    if mismatch:
        stats['errors'].append({'url': url, 'error': 'Archive changed'})


def import_archive(pool, seen, stats):
    for entry in ARCHIVE:
        parts = [entry[k] for k in ('terms', 'results', 'release') if k in entry]
        if not all(seen.get(p['url'], {}).get('digest') == p['sha256'] for p in parts):
            continue
        try:
            with db(pool) as cur:
                terms, results = [seen[part['url']]['extracted'] for part in parts[:2]]
                verified = min(seen[p['url']]['checked'] for p in parts)
                stats['imported'] += int(historical(cur, entry, terms, results, verified))
        except ValueError:
            stats['errors'].append({'url': entry['terms']['url'], 'error': 'Conflicting archive facts'})
            with db(pool) as cur:
                stage(cur, entry['terms']['url'], entry['terms']['sha256'], terms, 'Conflicting archive facts')


def collect(pool, fetcher, stats):
    started = time.monotonic()
    now = datetime.now(timezone.utc)
    archive = {e[k]['url']: (e, k) for e in ARCHIVE for k in ('terms', 'results', 'release') if k in e}
    seen = {}
    queue = list(dict.fromkeys([*INDEXES, *archive]))
    resume_sources(pool, fetcher, now, queue)
    for position, url in enumerate(queue):
        if position >= 80 or time.monotonic() - started > 360:
            stats['errors'].append({'error': 'Run limit reached'})
            break
        try:
            item = fetch_source(pool, fetcher, url, archive, stats, now)
            seen[url] = item
            for link in item['links']:
                if link not in queue and link.replace(',-', '-') not in queue:
                    queue.append(link)
            stage_notice(pool, url, archive, item, stats)
        except Exception as exc:
            reason = type(exc).__name__
            if isinstance(exc, httpx.HTTPStatusError):
                reason += ' ' + str(exc.response.status_code)
            stats['errors'].append({'url': url, 'error': reason})
            seconds = fetcher.blocked.get(urlsplit(url).netloc)
            retry = now + timedelta(seconds=seconds) if seconds else None
            with db(pool) as cur:
                cur.execute("""INSERT INTO tender.sources(url,failure,retry_after) VALUES(%s,%s,%s)
                        ON CONFLICT(url) DO UPDATE SET failure=excluded.failure,retry_after=excluded.retry_after""",
                            (url, reason, retry))
    import_archive(pool, seen, stats)


def run(pool, run_id, *, fetcher=None, quotes=None):
    stats = {'checked': 0, 'pending': 0, 'imported': 0, 'errors': []}
    outcome = 'failed'
    try:
        with httpx.Client(timeout=10, headers={'User-Agent': AGENT}, follow_redirects=False, trust_env=False) as client:
            collect(pool, fetcher or Fetcher(client), stats)
        with db(pool) as cur:
            clock_alerts(cur)
        stats['unavailable_quotes'] = (quotes or refresh_quotes)(pool)
        with db(pool) as cur:
            stats['published'] = cur.execute("SELECT count(*) n FROM tender.offers").fetchone()['n']
            stats['versions'] = cur.execute("SELECT count(*) n FROM tender.versions").fetchone()['n']
        outcome = 'ok' if not stats['errors'] else ('partial' if stats['checked'] else 'failed')
    except Exception as exc:
        stats['errors'].append({'error': type(exc).__name__})
        log.exception('Tender sync failed')
    finally:
        with db(pool) as cur:
            cur.execute("UPDATE tender.runs SET outcome=%s,detail=%s,finished=now() WHERE id=%s",
                        (outcome, Jsonb(stats), run_id))
    log.info('Tender sync %s checked=%s new=%s published=%s versions=%s errors=%s missing_quotes=%s',
             outcome, stats['checked'], stats['imported'], stats.get('published'), stats.get('versions'),
             stats['errors'][:5], stats.get('unavailable_quotes'))
    return {'outcome': outcome, **stats}


if __name__ == '__main__':
    from psycopg_pool import ConnectionPool
    with ConnectionPool(os.environ['DATABASE_URL'], min_size=1, max_size=2,
                        kwargs={'prepare_threshold': None}, check=ConnectionPool.check_connection) as pool:
        job = claim(pool)
        if job:
            report = run(pool, job)
            print(report)
            raise SystemExit(0 if report['outcome'] == 'ok' else 1)
