"""Authenticated issuer tender data, review, export and job control."""
import csv
import io
import os
import secrets
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel

from . import coverage
from .domain import Offer
from .store import db, publish, serialize

# No user input is interpolated into SQL. Only these ORDER BY expressions are allowed.
SORTS = {'company', 'ticker', 'market', 'price', 'premium', 'opens', 'closes', 'status',
         'shares', 'tendered', 'accepted', 'announced', 'verified', 'ratio', 'amount', 'record_date'}
ROWS = """
WITH offers AS (
 SELECT o.*,q.price market,q.checked quote_checked,q.as_of,q.provider,q.venue quote_venue,
    q.indicative,q.feed quote_feed,
    100*(o.price/q.price-1) premium,
    COALESCE(100.0*o.accepted/nullif(o.tendered,0),o.reported_ratio) ratio,
    CASE WHEN o.cancelled THEN 'cancelled' WHEN o.result THEN 'completed'
      WHEN now()>=o.closes THEN 'closed'
      WHEN o.opens_on <= (now() AT TIME ZONE o.zone)::date THEN 'open'
      WHEN o.opens IS NULL OR now()<o.opens THEN 'upcoming' ELSE 'open' END status
 FROM tender.offers o LEFT JOIN LATERAL (
    SELECT * FROM tender.market_quotes m
    WHERE m.isin=o.isin AND m.currency=o.currency AND o.country='DE'
      AND m.as_of BETWEEN now()-interval '7 days' AND now()
      AND (m.feed='daily' OR m.checked > now()-interval '2 hours')
    ORDER BY m.as_of DESC, m.feed LIMIT 1
 ) q ON true
)
"""
EXPORT = ('company ticker isin offer_ref country exchange currency market provider quote_venue quote_feed indicative '
          'as_of quote_checked '
          'kind price high final_price premium premium_high announced record_date opens opens_on closes zone '
          'shares amount amount_basis tendered accepted ratio reported_ratio status source verified').split()


def csv_row(row):
    values = []
    for key in EXPORT:
        value = row.get(key)
        if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
            value = "'" + value
        values.append(value)
    return values


def admin(user):
    return user['id'] in os.getenv('BUYBACK_ADMIN_IDS', '').replace(' ', '').split(',') and bool(user['id'])


class Decision(BaseModel):
    # A null offer rejects the document. An edit must include the complete merged state.
    offer: Offer | None
    expected: int


def filter_clause(q, year, status, kind):
    filters = ['true']
    params = []
    if q.strip():
        filters.append("strpos(lower(concat_ws(' ',company,isin,ticker,country,exchange)),lower(%s))>0")
        params.append(q.strip())
    if status:
        filters.append('status=%s')
        params.append(status)
    if kind:
        filters.append('kind=%s')
        params.append(kind)
    if year:
        filters.append('EXTRACT(YEAR FROM COALESCE(announced,opens_on,(opens AT TIME ZONE zone)::date,'
                       '(closes AT TIME ZONE zone)::date))=%s')
        params.append(year)
    clause = ' FROM offers WHERE ' + ' AND '.join(filters)
    return clause, params


def export_csv(items):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(EXPORT)
    writer.writerows(map(csv_row, items))
    return Response('\ufeff' + buf.getvalue(), media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="bourse-buybacks.csv"'})


def router(require_user, pool):
    api = APIRouter(prefix='/api/buybacks', tags=['buybacks'])

    def available():
        if pool is None:
            raise HTTPException(503, 'Buybacks database is not configured')

    def require_admin(user=Depends(require_user)):
        if not admin(user):
            raise HTTPException(403, 'Buyback administrator required')
        available()
        return user

    @api.get('')
    def listing(q: str = Query('', max_length=100), year: int | None = Query(None, ge=1900, le=2200),
                status: Literal['upcoming', 'open', 'closed', 'completed', 'cancelled', ''] = '',
                kind: Literal['auction', 'fixed', ''] = '', sort: str = 'closes', desc: bool = True,
                page: int = Query(1, ge=1, le=100000), size: int = Query(20, ge=1, le=100),
                export: bool = False, user=Depends(require_user)):
        available()
        if sort not in SORTS:
            raise HTTPException(422, 'Invalid sort column')
        clause, params = filter_clause(q, year, status, kind)
        order = {'amount': 'COALESCE(amount,shares*COALESCE(high,price))',
                 'opens': 'COALESCE(opens,opens_on::timestamp AT TIME ZONE zone)'}.get(sort, sort)
        order += (' DESC' if desc else ' ASC') + ' NULLS LAST,id'
        with db(pool) as cur:
            total = cur.execute(ROWS + ' SELECT count(*) n' + clause, params).fetchone()['n']
            if export and total > 10000:
                raise HTTPException(422, 'Filter the export to at most 10,000 rows')
            rows = cur.execute(ROWS + ' SELECT *' + clause + ' ORDER BY ' + order + ' LIMIT %s OFFSET %s',
                               (*params, 10000 if export else size, 0 if export else (page-1)*size)).fetchall()
            items = [serialize(r) for r in rows]
            if export:
                return export_csv(items)
            discovery = coverage.overview(cur, q)
            latest = cur.execute('SELECT outcome,started,finished FROM tender.runs ORDER BY id DESC LIMIT 1').fetchone()
            last = cur.execute("SELECT max(finished) ts FROM tender.runs WHERE outcome='ok'").fetchone()['ts']
            alerts = cur.execute("""SELECT a.id,event,created,company,isin FROM tender.alerts a
                JOIN tender.offers o ON a.offer_id=o.id ORDER BY a.id DESC LIMIT 50""").fetchall()
        return dict(items=items, total=total, latest=latest, last_success=last, admin=admin(user), alerts=alerts,
                    discovery=discovery)

    @api.get('/{offer_id:int}/history')
    def history(offer_id: int, user=Depends(require_user)):
        available()
        with db(pool) as cur:
            return cur.execute("""SELECT version,created,changed,snapshot,url,d.digest FROM tender.versions v
                JOIN tender.documents d ON d.id=v.document_id WHERE v.offer_id=%s ORDER BY version DESC LIMIT 100""",
                               (offer_id,)).fetchall()

    register_review(api, pool, require_admin)
    register_sync(api, pool, require_admin, available)
    return api


def register_review(api, pool, require_admin):
    @api.get('/review')
    def review(user=Depends(require_admin)):
        with db(pool) as cur:
            pending = cur.execute("""SELECT d.id,d.url,d.fetched,d.reason,d.proposal,
                COALESCE(o.version,0) expected,v.snapshot FROM tender.documents d
                LEFT JOIN tender.offers o ON o.id=d.offer_id
                LEFT JOIN tender.versions v ON v.offer_id=o.id AND v.version=o.version
                WHERE d.state='pending' ORDER BY d.id LIMIT 30""").fetchall()
            runs = cur.execute("SELECT * FROM tender.runs ORDER BY id DESC LIMIT 5").fetchall()
            matches = cur.execute("""SELECT v.version,v.snapshot FROM tender.versions v
                JOIN tender.offers o ON o.id=v.offer_id AND v.version=o.version
                ORDER BY o.closes DESC LIMIT 500""").fetchall()
            return dict(pending=pending, runs=runs, matches=matches)

    @api.post('/review/{document_id}')
    def resolve(document_id: int, decision: Decision, user=Depends(require_admin)):
        with db(pool) as cur:
            doc = cur.execute("SELECT * FROM tender.documents WHERE id=%s AND state='pending' FOR UPDATE",
                              (document_id,)).fetchone()
            if not doc:
                raise HTTPException(409, 'Review already resolved or missing')
            if decision.offer is None:
                cur.execute("""UPDATE tender.documents SET state='rejected',reviewed_by=%s,reviewed_at=now()
                               WHERE id=%s""", (user['id'], document_id))
                return {'rejected': True}
            try:
                oid = publish(cur, doc, decision.offer, user['id'], decision.expected)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
        return {'id': oid}


def register_sync(api, pool, require_admin, available):
    @api.post('/refresh', status_code=202)
    def refresh(background: BackgroundTasks, user=Depends(require_admin)):
        from .sync import claim, run
        job = claim(pool)
        if not job:
            raise HTTPException(429, 'Refresh running or started less than five minutes ago')
        background.add_task(run, pool, job)
        return {'job': job}

    def scheduler(authorization: str = Header('')):
        secret = os.getenv('BUYBACK_SYNC_TOKEN', '')
        if len(secret) < 32 or not secrets.compare_digest(authorization.encode(), ('Bearer ' + secret).encode()):
            raise HTTPException(403, 'Scheduler credential required')
        available()

    coverage.register(api, pool, scheduler)

    @api.post('/scheduled', dependencies=[Depends(scheduler)])
    def scheduled():
        from .sync import claim, run
        job = claim(pool)
        if job is None:
            return {'outcome': 'skipped'}
        report = run(pool, job)
        if report['outcome'] != 'ok':
            raise HTTPException(503, 'Check the buyback ingestion log')
        fields = ('outcome', 'checked', 'issuer_sites', 'published', 'completed', 'versions', 'by_isin', 'pending', 'catalog')
        return {**{k: report[k] for k in fields}, 'missing_quotes': report['unavailable_quotes']}
