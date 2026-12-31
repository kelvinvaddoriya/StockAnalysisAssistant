"""Automatic publication requires an identified issuer, complete terms and one unambiguous series."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .domain import Offer
from .sources import ARCHIVE
from .store import publish


def identity(url, isin):
    for entry in ARCHIVE:
        if entry['isin'] == isin and urlsplit(url).hostname == urlsplit(entry['terms']['url']).hostname:
            return entry


def existing(cur, doc, isin, patch):
    if doc['offer_id']:
        return cur.execute("SELECT * FROM tender.offers WHERE id=%s AND isin=%s",
                           (doc['offer_id'], isin)).fetchone()
    if not (patch.get('opens') or patch.get('closes')):
        return None
    rows = cur.execute("""SELECT * FROM tender.offers WHERE isin=%s
        AND (opens=%s OR closes=%s)""", (isin, patch.get('opens'), patch.get('closes'))).fetchall()
    return rows[0] if len(rows) == 1 else None


def automatic(cur, doc):
    patch = doc['proposal']
    issuer = identity(doc['url'], patch.get('isin'))
    if not issuer or 'review' in patch or patch.get('cancelled'):
        return False
    if patch.get('company', issuer['company']) != issuer['company']:
        return False
    old = existing(cur, doc, issuer['isin'], patch)
    if patch.get('result'):
        return settle(cur, doc, patch, old)
    required = ('company', 'opens', 'closes', 'price', 'shares', 'kind')
    if not all(patch.get(k) for k in required):
        return False
    offer = Offer(**patch, offer_ref=patch['opens'][:10], ticker=issuer['ticker'], exchange='Frankfurt')
    if old:
        return revise(cur, doc, old, offer, patch)
    if doc['offer_id'] or offer.closes <= datetime.now(timezone.utc):
        return False
    if cur.execute("""SELECT 1 FROM tender.offers WHERE isin=%s AND NOT cancelled
                    AND NOT result AND (closes IS NULL OR closes >= %s)""",
                   (offer.isin, offer.opens)).fetchone():
        return False
    publish(cur, doc, offer, 'issuer-document', 0, evidence={'ticker': issuer['security']})
    return True


def revise(cur, doc, old, offer, patch):
    # A complete replacement at the same official URL can supersede current terms.
    # A conflicting document elsewhere or a change to the original opening needs review.
    if (old['result'] or old['cancelled'] or doc['url'] != old['source'] or old['opens'] != offer.opens
            or old['kind'] != offer.kind or old['amount'] is not None):
        return False
    revised = Offer(**{**{k: old[k] for k in Offer.model_fields}, **patch})
    publish(cur, doc, revised, 'issuer-document', old['version'])
    return True


def settle(cur, doc, patch, old):
    if not old or old['cancelled'] or not old['closes'] or not patch.get('closes'):
        return False
    if not {'tendered', 'accepted'} <= patch.keys() or old['result']:
        return False
    if not timedelta() <= datetime.now(timezone.utc) - old['closes'] < timedelta(days=180):
        return False
    data = {k: old[k] for k in Offer.model_fields}
    offer = Offer(**{**data, **patch})
    if any(v != data[k] for k, v in offer.model_dump().items()
           if k not in ('accepted', 'tendered', 'final_price', 'result', 'reported_ratio')):
        return False
    publish(cur, doc, offer, 'issuer-document', old['version'])
    return True
