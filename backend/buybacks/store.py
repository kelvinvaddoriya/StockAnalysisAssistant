"""Small transactions only. The shared connection pool also serves the analyst desk."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .domain import Offer, date_events, events


@contextmanager
def db(pool):
    with pool.connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        yield cur


def alert(cur, offer_id, event, occurrence):
    cur.execute("""INSERT INTO tender.alerts(offer_id,event,occurrence)
                   VALUES(%s,%s,%s) ON CONFLICT DO NOTHING""", (offer_id, event, str(occurrence)))


def clock_alerts(cur):
    rows = cur.execute("""SELECT * FROM tender.offers WHERE NOT result AND NOT cancelled
                          AND (closes IS NULL OR closes > now())""").fetchall()
    for row in rows:
        for name, instant in date_events(row):
            alert(cur, row['id'], name, instant)


def stage(cur, url, digest, proposal, reason='New announcement', *, checked=None):
    latest = cur.execute("""SELECT * FROM tender.documents WHERE url=%s ORDER BY id DESC LIMIT 1""",
                         (url,)).fetchone()
    if latest and latest['digest'] == digest:
        if latest['state'] == 'published' and latest['reviewed_by'] != 'verified-archive':
            cur.execute("UPDATE tender.offers SET verified=COALESCE(%s,now()) WHERE id=%s AND source=%s",
                        (checked, latest['offer_id'], url))
        return None
    old = cur.execute("""SELECT o.* FROM tender.documents d JOIN tender.offers o ON o.id=d.offer_id
                         WHERE d.url=%s AND d.state='published' ORDER BY d.id DESC LIMIT 1""", (url,)).fetchone()
    if old:
        changes = []
        for key in ('price', 'high', 'shares', 'amount', 'closes'):
            if key in proposal:
                value = proposal[key]
                candidate = datetime.fromisoformat(value) if key == 'closes' else Decimal(str(value))
                if candidate != old[key]:
                    changes.append(key)
        reason = 'Revised announcement' + (' · Check ' + ', '.join(changes) if changes else '')
    return cur.execute("""INSERT INTO tender.documents(url,digest,proposal,reason,state,offer_id)
             VALUES(%s,%s,%s,%s,'pending',%s) ON CONFLICT DO NOTHING RETURNING *""",
                       (url, digest, Jsonb(proposal), reason, old and old['id'])).fetchone()


def publish(cur, doc, offer, reviewer, expected, *, evidence=None):
    """Lock identity even for a first publication. Never silently replace a concurrent edit."""
    data = offer.model_dump()
    identity = (offer.isin, offer.offer_ref)
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (':'.join(identity),))
    old = cur.execute("SELECT * FROM tender.offers WHERE isin=%s AND offer_ref=%s FOR UPDATE",
                      identity).fetchone()
    if (old['version'] if old else 0) != expected or (
            doc['offer_id'] and (not old or doc['offer_id'] != old['id'])):
        raise ValueError('Offer changed or identity mismatch. Reload and review.')
    changed = [k for k, v in data.items() if old[k] != v] if old else [k for k, v in data.items() if v is not None]
    provenance = dict(old['provenance']) if old else {}
    for key in changed:
        provenance[key] = (evidence or {}).get(key, doc['url'])
    version = expected + int(bool(changed))
    cols = list(data)
    assignments = sql.SQL(',').join(sql.SQL('{}=EXCLUDED.{}').format(sql.Identifier(k), sql.Identifier(k))
                                    for k in cols + ['provenance', 'verified', 'source', 'version'])
    row = cur.execute(sql.SQL("""
        INSERT INTO tender.offers ({},provenance,source,version,verified)
        VALUES ({},%s,%s,%s,now()) ON CONFLICT (isin,offer_ref) DO UPDATE SET {}
        RETURNING id""").format(sql.SQL(',').join(map(sql.Identifier, cols)),
                                sql.SQL(',').join(sql.Placeholder() for _ in cols), assignments),
                      (*data.values(), Jsonb(provenance), doc['url'], version)).fetchone()
    oid = row['id']
    cur.execute("""UPDATE tender.documents SET state='published',offer_id=%s,reviewed_by=%s,reviewed_at=now()
                   WHERE id=%s""", (oid, reviewer, doc['id']))
    if changed:
        snapshot = dict(offer.model_dump(mode='json'), provenance=provenance)
        cur.execute("""INSERT INTO tender.versions(offer_id,version,document_id,snapshot,changed)
            VALUES(%s,%s,%s,%s,%s)""", (oid, version, doc['id'], Jsonb(snapshot), changed))
        # Never announce historical imports as new opportunities.
        live = not offer.closes or offer.closes > datetime.now(timezone.utc)
        if reviewer not in ('verified-archive', 'issuer-backfill') and (old or live):
            for name in events(old, data):
                alert(cur, oid, name, version)
    for name, instant in date_events(data):
        alert(cur, oid, name, instant)
    return oid


def validate_archive(entry, terms, results):
    for key in ('isin', 'company'):
        if terms.get(key) != entry[key]:
            raise ValueError('Issuer mismatch')
    if not all(terms.get(k) for k in ('price', 'opens', 'closes', 'shares')):
        raise ValueError('Missing terms')
    if not {'accepted', 'tendered', 'result'} <= results.keys():
        raise ValueError('Incomplete result')
    if any(v != terms[k] for k, v in results.items() if k in terms):
        raise ValueError('Conflicting disclosures')


def historical(cur, entry, terms, results, verified):
    """Only exact, reviewed source versions are eligible for automatic archive import."""
    validate_archive(entry, terms, results)
    offer = Offer(**terms, offer_ref=entry['offer_ref'], exchange='Frankfurt', ticker=entry['ticker'],
                  announced=entry.get('announced'))
    existing = cur.execute("SELECT id,version FROM tender.offers WHERE isin=%s AND offer_ref=%s",
                           (offer.isin, offer.offer_ref)).fetchone()
    if existing:
        if existing['version'] == 2:
            cur.execute("UPDATE tender.offers SET verified=%s WHERE id=%s", (verified, existing['id']))
        return False
    evidence = {k: entry['security'] for k in ('ticker',)}
    if 'release' in entry:
        evidence['announced'] = entry['release']['url']
    for version, key, patch in [(0, 'terms', terms), (1, 'results', results)]:
        src = entry[key]
        doc = stage(cur, src['url'], src['sha256'], patch, 'Verified archive')
        if not doc:
            raise ValueError('Document already linked')
        if version:
            offer = Offer(**{**offer.model_dump(), **results})
        oid = publish(cur, doc, offer, 'verified-archive', version, evidence=evidence)
    cur.execute('UPDATE tender.offers SET verified=%s WHERE id=%s', (verified, oid))
    return True


def serialize(row):
    # Apply percentage math once, consistently for the table and CSV.
    price = row.get('market')
    if row['tendered'] and row['accepted'] is not None:
        row['ratio'] = Decimal(100) * row['accepted'] / row['tendered']
    else:
        row['ratio'] = row['reported_ratio']
    row['premium_high'] = (row['high'] / price - 1) * 100 if price and row['high'] else None
    if row['amount'] is None and row['shares'] and row['price']:
        row['amount'] = row['shares'] * (row['high'] or row['price'])
        row['amount_basis'] = 'Maximum at offer cap'
    return row
