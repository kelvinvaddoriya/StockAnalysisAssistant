"""Automatic publication requires an identified issuer, complete terms and one unambiguous series."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .domain import Offer
from .issuers import HOSTS
from .sources import ARCHIVE
from .store import publish


def identity(url, isin):
    host = urlsplit(url).hostname
    if host in HOSTS and HOSTS[host]['isin'] == isin:
        return HOSTS[host]
    for entry in ARCHIVE:
        if entry['isin'] == isin and host == urlsplit(entry['terms']['url']).hostname:
            return entry


def existing(cur, doc, isin, patch):
    if doc['offer_id']:
        return cur.execute("SELECT * FROM tender.offers WHERE id=%s AND isin=%s",
                           (doc['offer_id'], isin)).fetchone()
    rows = cur.execute("""SELECT * FROM tender.offers WHERE isin=%s
        AND (opens=%s OR opens_on=%s OR closes=%s)""",
                       (isin, patch.get('opens'), patch.get('opens_on'), patch.get('closes'))).fetchall()
    if len(rows) > 1:
        raise ValueError('Ambiguous tender window')
    return rows[0] if rows else None


def automatic(cur, doc, evidence=None):
    patch = doc['proposal']
    if 'review' in patch or patch.get('cancelled'):
        return False
    feed = HOSTS.get(urlsplit(doc['url']).hostname)
    if feed and (patch.get('result') or (evidence or {}).get('_previous_price')):
        return followup(cur, doc, feed, evidence or {})
    issuer = identity(doc['url'], patch.get('isin'))
    if not issuer or patch.get('company', issuer['company']) != issuer['company']:
        return False
    old = existing(cur, doc, issuer['isin'], patch)
    if patch.get('result'):
        return settle(cur, doc, patch, old)
    return initial(cur, doc, issuer, old, bool(feed))


def initial(cur, doc, issuer, old, formal):
    patch = doc['proposal']
    opening = patch.get('opens') or patch.get('opens_on')
    if not opening or not all(patch.get(k) for k in ('company', 'closes', 'price', 'shares', 'kind')):
        return False
    offer = Offer(**patch, offer_ref=opening[:10], ticker=issuer['ticker'],
                  exchange='Frankfurt' if issuer['ticker'] else None)
    if old:
        return revise(cur, doc, old, offer, patch)
    if doc['offer_id'] or (not formal and offer.closes <= datetime.now(timezone.utc)):
        return False
    start = offer.opens or datetime.combine(offer.opens_on, datetime.min.time(), ZoneInfo(offer.zone))
    if cur.execute("""SELECT 1 FROM tender.offers WHERE isin=%s AND NOT cancelled
                    AND (closes IS NULL OR closes > %s)
                    AND COALESCE(opens,opens_on::timestamp AT TIME ZONE zone,'-infinity') < %s""",
                   (offer.isin, start, offer.closes)).fetchone():
        return False
    publish(cur, doc, offer, 'issuer-document', 0, evidence={'ticker': issuer['security']})
    return True


def revise(cur, doc, old, offer, patch):
    # A complete replacement at the same official URL can supersede current terms.
    if (old['result'] or old['cancelled'] or doc['url'] != old['source'] or old['opens'] != offer.opens
            or old['opens_on'] != offer.opens_on or old['kind'] != offer.kind or old['amount'] is not None):
        return False
    revised = Offer(**{**{k: old[k] for k in Offer.model_fields}, **patch})
    publish(cur, doc, revised, 'issuer-document', old['version'])
    return True


def matches(row, patch, evidence):
    zone = ZoneInfo(row['zone'])
    # 24:00 is stored at midnight the next day. Match the issuer's last tender day.
    last = (row['closes'].astimezone(zone) - timedelta(microseconds=1)).date()
    dated = date.fromisoformat(evidence['_dated']) if '_dated' in evidence else None
    if not patch.get('result'):
        first = row['opens_on'] or (row['opens'] and row['opens'].astimezone(zone).date())
        return (first and dated and first <= dated <= last and patch.get('isin') == row['isin']
                and patch.get('shares') == row['shares'] and row['price'] == Decimal(evidence['_previous_price'])
                and row['kind'] == 'fixed' and Decimal(patch['price']) > row['price'])
    if '_closed_on' in evidence:
        return (last.isoformat() == evidence['_closed_on']
                and (patch.get('isin') or patch.get('price') or patch.get('shares')))
    # A dated release without a deadline must repeat both ISIN and maximum size.
    return (dated and last <= dated <= last + timedelta(days=14) and patch.get('isin') == row['isin']
            and patch.get('shares') == row['shares'] and row['shares'])


def followup(cur, doc, issuer, evidence):
    patch = doc['proposal']
    if patch.get('company') != issuer['company'] or patch.get('isin', issuer['isin']) != issuer['isin']:
        return False
    rows = cur.execute("SELECT * FROM tender.offers WHERE isin=%s AND closes IS NOT NULL",
                       (issuer['isin'],)).fetchall()
    candidates = [r for r in rows if matches(r, patch, evidence)]
    if len(candidates) != 1:
        return False
    old = candidates[0]
    if old['result'] or old['cancelled']:
        return False
    if patch.get('result'):
        # A conflicting amendment must not leave the original price on a completed offer.
        if cur.execute("""SELECT 1 FROM tender.documents d JOIN tender.sources s USING(url,digest)
                      WHERE d.state='pending' AND d.proposal->>'isin'=%s
                        AND s.extracted ? '_previous_price' AND (s.extracted->>'_dated')::date
                        BETWEEN COALESCE(%s::date,(%s::timestamptz AT TIME ZONE 'Europe/Berlin')::date)
                        AND (%s::timestamptz AT TIME ZONE 'Europe/Berlin')::date""",
                       (issuer['isin'], old['opens_on'], old['opens'], old['closes'])).fetchone():
            return False
        return settle(cur, doc, patch, old, evidence)
    offer = Offer(**{**{k: old[k] for k in Offer.model_fields}, 'price': patch['price']})
    reviewer = 'issuer-backfill' if old['closes'] < datetime.now(timezone.utc) - timedelta(days=14) else 'issuer-document'
    publish(cur, doc, offer, reviewer, old['version'])
    return True


def settle(cur, doc, patch, old, evidence=None):
    if not old or old['cancelled'] or old['result'] or not old['closes']:
        return False
    elapsed = datetime.now(timezone.utc) - old['closes']
    if elapsed < timedelta() or not ('accepted' in patch or 'tendered' in patch):
        return False
    if evidence is None and (not patch.get('closes') or not {'tendered', 'accepted'} <= patch.keys()
                             or elapsed >= timedelta(days=180)):
        return False
    allowed = {'accepted', 'tendered', 'final_price', 'result', 'reported_ratio'}
    if (evidence and old['shares'] and evidence.get('_previous_shares') == old['shares']
            and patch.get('shares', 0) > old['shares']):
        allowed.add('shares')
    data = {k: old[k] for k in Offer.model_fields}
    offer = Offer(**{**data, **patch})
    if any(v != data[k] for k, v in offer.model_dump().items() if k not in allowed):
        return False
    reviewer = 'issuer-backfill' if old['closes'] < datetime.now(timezone.utc) - timedelta(days=14) else 'issuer-document'
    publish(cur, doc, offer, reviewer, old['version'])
    return True
