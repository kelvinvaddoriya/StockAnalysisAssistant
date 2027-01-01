"""One bounded synchronization. Run with python -m buybacks.sync after migration."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import time
from urllib.parse import urlsplit

import httpx
from psycopg.types.json import Jsonb

from .automatic import automatic
from .issuers import HOSTS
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
    closed = (cached.get('extracted') or {}).get('closes', '9999')[:10] < (now.date() - timedelta(days=30)).isoformat()
    historical_pdf = urlsplit(url).hostname in HOSTS and url.lower().endswith('.pdf') and closed
    if (url in archive or historical_pdf) and cached.get('checked') and not cached.get('failure') and (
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


def stage_notice(pool, url, archive, item, stats, *, conflict=False):
    mismatch = False
    if url in archive:
        entry, key = archive[url]
        mismatch = entry[key]['sha256'] != item['digest']
    if mismatch or (url not in archive and item['extracted']):
        with db(pool) as cur:
            patch = {k: v for k, v in item['extracted'].items() if not k.startswith('_')}
            draft = stage(cur, url, item['digest'], patch,
                          'Changed archive fingerprint' if mismatch else 'Verify terms and issuer',
                          checked=item.get('checked'))
            if conflict or mismatch:
                stats['pending'] += int(bool(draft))
            else:
                resolve_notice(cur, draft, url, item, stats)
    if mismatch:
        stats['errors'].append({'url': url, 'error': 'Archive changed'})


def resolve_notice(cur, draft, url, item, stats):
    # A missing original may arrive after an amendment or result. Retry only the same pending version.
    fresh = draft is not None
    if not draft and urlsplit(url).hostname in HOSTS:
        draft = cur.execute("""SELECT * FROM tender.documents WHERE url=%s AND digest=%s
            AND state='pending' AND id=(SELECT max(id) FROM tender.documents WHERE url=%s)
            FOR UPDATE""", (url, item['digest'], url)).fetchone()
    if not draft:
        return
    try:
        if automatic(cur, draft, item['extracted']):
            stats['imported'] += 1
            return
    except ValueError:
        pass
    if fresh:
        stats['pending'] += 1


def notice_order(pair):
    patch = pair[1]['extracted']
    return (2 if patch.get('result') else 1 if '_previous_price' in patch else 0,
            patch.get('_dated') or patch.get('opens_on') or patch.get('opens', ''))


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
        if position >= 120 or time.monotonic() - started > 360:
            stats['errors'].append({'error': 'Run limit reached'})
            break
        try:
            item = fetch_source(pool, fetcher, url, archive, stats, now)
            seen[url] = item
            for link in item['links']:
                if link not in queue and link.replace(',-', '-') not in queue:
                    queue.append(link)
            if urlsplit(url).hostname not in HOSTS:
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
    import_notices(pool, seen, stats)


def import_notices(pool, seen, stats):
    # Indexes often show results first. Never settle against stale terms during a partial issuer scan.
    failed = [HOSTS.get(urlsplit(e.get('url', '')).hostname) for e in stats['errors']]
    stats['issuer_sites'] = len({urlsplit(u).hostname for u in INDEXES if u in seen})
    if any('url' not in e for e in stats['errors']):
        return
    direct = [(u, v) for u, v in seen.items() if v['extracted'] and urlsplit(u).hostname in HOSTS]
    conflicts = conflicting_notices(direct)
    for url, item in sorted(direct, key=notice_order):
        if HOSTS[urlsplit(url).hostname] not in failed:
            stage_notice(pool, url, {}, item, stats, conflict=url in conflicts)


def conflicting_notices(direct):
    # The first document listed is not necessarily the authoritative version.
    groups = {}
    for url, item in direct:
        patch = item['extracted']
        kind, stamp = notice_order((url, item))
        stamp = patch.get('_closed_on') or stamp[:10]
        if stamp:
            key = (HOSTS[urlsplit(url).hostname]['isin'], kind, stamp)
            groups.setdefault(key, {})[url] = patch
    conflicts = set()
    for group in groups.values():
        first = next(iter(group.values()))
        if any(other != first for other in group.values()):
            conflicts.update(group)
    return conflicts


def catalog_digest(cur):
    """Compare deployments with a local replay without exporting individual offers or user data."""
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    cur.execute("""SELECT isin,offer_ref,opens,opens_on,closes,price,high,final_price,shares,
                   tendered,accepted,reported_ratio,result,cancelled,version FROM tender.offers
                   ORDER BY isin,offer_ref""")
    digest = hashlib.sha256()
    for row in cur:
        digest.update(json.dumps(row, sort_keys=True, default=str).encode())
    return digest.hexdigest()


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
            stats['catalog'] = catalog_digest(cur)
            stats.update(cur.execute("""SELECT count(*) published, count(DISTINCT isin) issuers,
                         count(*) FILTER (WHERE result) completed,
                         (SELECT count(*) FROM tender.versions) versions FROM tender.offers""").fetchone())
            stats['by_isin'] = {r['isin']: r['n'] for r in cur.execute(
                "SELECT isin,count(*) n FROM tender.offers GROUP BY isin ORDER BY isin LIMIT 50")}
        outcome = 'ok' if not stats['errors'] else ('partial' if stats['checked'] else 'failed')
    except Exception as exc:
        stats['errors'].append({'error': type(exc).__name__})
        log.exception('Tender sync failed')
    finally:
        with db(pool) as cur:
            cur.execute("UPDATE tender.runs SET outcome=%s,detail=%s,finished=now() WHERE id=%s",
                        (outcome, Jsonb(stats), run_id))
    log.info('Tender catalog %s', stats.get('catalog'))
    log.info('Tender coverage sites=%s securities=%s completed=%s pending_new=%s',
             stats.get('issuer_sites'), stats.get('issuers'), stats.get('completed'), stats['pending'])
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
