"""Private feed intake, authenticated reporting. News metadata can never publish financial terms."""
import hashlib
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from .discovery import STAMP, FEEDS, news_url, relevant
from .domain import valid_isin
from .store import db

Isin = Annotated[str, Field(pattern='^[A-Z]{2}[A-Z0-9]{9}[0-9]$')]
Lei = Annotated[str, Field(pattern='^[A-Z0-9]{20}$')]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Mic = Annotated[str, Field(pattern='^[A-Z0-9]{4}$')]
Listing = tuple[Isin, Lei, Name, Annotated[list[Mic], Field(min_length=1, max_length=120)]]


class Directory(BaseModel):
    day: date
    rows: list[Listing] = Field(min_length=5000, max_length=50000)


class Batch(BaseModel):
    feed: Literal['original', 'translation']
    stamp: str = Field(pattern=r'^20\d{8}(00|15|30|45)00$')
    count: int = Field(ge=1, le=1_000_000)
    hits: dict[str, Annotated[str, Field(max_length=500)]] = Field(max_length=500)


def install_directory(cur, data):
    if data.day > datetime.now(timezone.utc).date() or any(not valid_isin(r[0]) for r in data.rows):
        raise HTTPException(422, 'Invalid reference snapshot')
    cur.execute("SELECT pg_advisory_xact_lock(hashtext('bourse.directory'))")
    previous = cur.execute('SELECT max(as_of) AS day,count(*) n FROM tender.universe').fetchone()
    if previous['day'] and previous['day'] > data.day:
        return {'updated': False}
    if len(data.rows) < previous['n'] * 0.8 or len(set(r[0] for r in data.rows)) != len(data.rows):
        raise HTTPException(422, 'Directory incomplete or duplicated')
    cur.execute('DELETE FROM tender.universe')
    cur.execute("""INSERT INTO tender.universe(isin,lei,company,venues,as_of)
        SELECT r->>0,r->>1,r->>2,ARRAY(SELECT jsonb_array_elements_text(r->3)),%s
        FROM jsonb_array_elements(%s) r""", (data.day, Jsonb(data.rows)))
    return {'updated': True, 'instruments': len(data.rows)}


def words(value):
    s = unicodedata.normalize('NFKD', value.casefold()).encode('ascii', 'ignore').decode()
    return ' '.join(re.findall(r'[a-z0-9]+', s))


def issuer_matches(cur, hits):
    """Match complete names or ISINs. Ambiguous fragments never identify a company."""
    matches = {url: {} for url in hits}
    if not hits:
        return matches
    texts = {url: ' ' + words(title) + ' ' for url, title in hits.items()}
    for row in cur.execute('SELECT isin,lei,company FROM tender.universe ORDER BY isin'):
        name = re.split(r'\s+(?:inhaber|namens|stamm|reg\.? sh|registered share|ordinary share|'
                        r'common stock|vorzugs|aktien o\.)', row['company'], flags=re.I)[0]
        alias = words(name)
        for url, title in texts.items():
            if (' ' + row['isin'].lower() + ' ' in title or
                    (len(alias) >= 5 and ' ' + alias + ' ' in title)):
                matches[url][row['lei']] = name
    return matches


def ingest(cur, batch):
    if not cur.execute('SELECT 1 FROM tender.universe LIMIT 1').fetchone():
        raise HTTPException(409, 'Install reference snapshot first')
    try:
        stamp = datetime.strptime(batch.stamp, STAMP).replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(422, 'Invalid slot') from exc
    if stamp > datetime.now(timezone.utc) + timedelta(minutes=15):
        raise HTTPException(422, 'Future slot')
    new = cur.execute("""INSERT INTO tender.batches(feed,stamp,articles,candidates) VALUES(%s,%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING feed""", (batch.feed, stamp, batch.count, len(batch.hits))).fetchone()
    if not new:
        return {'added': 0}
    hits = {url: title for url, title in batch.hits.items() if news_url(url) and relevant(title)}
    added = 0
    for url, issuers in issuer_matches(cur, hits).items():
        if len(issuers) != 1:
            continue
        lei, name = next(iter(issuers.items()))
        normalized = words(re.sub(r'\b(?:eur|euro)\b|€', ' EUR ', hits[url], flags=re.I))
        event = 'report'
        if re.search(r'endergebnis|schlussmeldung|results?|zuteilung|annahmequote', normalized):
            event = 'results'
        elif re.search(r'verlanger|anderung|erhoh|amend|extend|increas|cancel|absage', normalized):
            event = 'change'
        cur.execute("""INSERT INTO tender.reports(url,seen,company,lei,event,title_hash)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (url, stamp, name, lei, event, hashlib.sha256(normalized.encode()).hexdigest()))
        added += cur.rowcount
    return {'added': added}


def coverage(cur):
    return cur.execute("""SELECT count(*) instruments,count(DISTINCT lei) issuers,
        count(*) FILTER(WHERE isin LIKE 'DE%') german_isins, max(as_of) directory,
        (SELECT max(stamp) FROM tender.batches WHERE feed='original') original,
        (SELECT max(stamp) FROM tender.batches WHERE feed='translation') translation,
        (SELECT count(*) FROM tender.reports) reports,
        (SELECT sum(articles) FROM tender.batches WHERE stamp>now()-interval '24 hours') articles
        FROM tender.universe""").fetchone()


def overview(cur, q):
    result = coverage(cur)
    result['listings'] = cur.execute("""SELECT isin,lei,company,venues FROM tender.universe
        WHERE strpos(lower(company || ' ' || isin || ' ' || lei),lower(%s))>0
        ORDER BY company,isin LIMIT 20""", (q.strip(),)).fetchall() if q.strip() else []
    result['news'] = cur.execute("""SELECT company,url,seen,event FROM tender.reports
        WHERE strpos(lower(company),lower(%s))>0 OR lei=ANY(%s) ORDER BY seen DESC LIMIT 50""",
                                 (q.strip(), [r['lei'] for r in result['listings']])).fetchall()
    return result


def register(api, pool, scheduler):
    @api.get('/discovery', dependencies=[Depends(scheduler)])
    def status():
        with db(pool) as cur:
            result = coverage(cur)
            state = {feed: [] for feed in FEEDS}
            for row in cur.execute("""SELECT feed,stamp FROM tender.batches
                    WHERE stamp >= now()-interval '48 hours'"""):
                state[row['feed']].append(row['stamp'].astimezone(timezone.utc).strftime(STAMP))
            return dict(directory=result['directory'], coverage=result, **state)

    @api.post('/discovery', dependencies=[Depends(scheduler)])
    def import_data(data: Directory | Batch):
        with db(pool) as cur:
            return install_directory(cur, data) if isinstance(data, Directory) else ingest(cur, data)
