"""Issuer notices are synthetic here. The optional DB suite uses a disposable database."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool
from pydantic import ValidationError

from buybacks import sync
from buybacks.api import csv_row, router, EXPORT
from buybacks.domain import Offer, date_events
from buybacks.extract import parse
from buybacks.sources import Blocked, Fetcher, INDEXES, discover
from buybacks.store import clock_alerts, db, historical, publish, serialize, stage

BASE = INDEXES[0]
NOTICE = BASE + 'rueckkaufangebot/'
TEXT = """Öffentliches Aktienrückkaufangebot der Beispiel AG ISIN DE0006942808
bis zu 1.500 Aktien zum Angebotspreis von EUR 12,25
Annahmefrist: 20. März 2024, 00:00 Uhr bis einschließlich 2. April 2024, 24:00 Uhr"""
FIELDS = dict(parse(TEXT), offer_ref='test')
PATH = '/api/buybacks'


def test_fixed_and_auction():
    offer = Offer(**FIELDS)
    assert offer.shares == 1500 and offer.record_date is None
    assert offer.opens.isoformat() == '2024-03-20T00:00:00+01:00'
    assert offer.closes.isoformat() == '2024-04-03T00:00:00+02:00'
    auction = parse(TEXT.replace('EUR 12,25', 'mindestens EUR 10,05 und höchstens EUR 12,25'))
    assert auction['kind'] == 'auction' and auction['price'] == '10.05' and auction['high'] == '12.25'
    assert parse('Freiwilliges öffentliches Rückkaufangebot bis zu 250 Aktien')['shares'] == 250
    assert 'review' in parse(TEXT + ' Stammaktien und Vorzugsaktien')
    with pytest.raises(ValueError):
        parse(TEXT.replace('2. April 2024, 24', '31. März 2024, 02'))


def test_english_terms_results_and_exclusions():
    data = parse('Public share repurchase offer for up to 2,500 shares at EUR 12.30 to EUR 14.20 '
                 'opens on 1 March 2025 at 08:00 CET and closes 4 April 2025 at 14:30 CEST')
    assert data == dict(shares=2500, price='12.30', high='14.20', kind='auction',
                        opens='2025-03-01T08:00:00+01:00', closes='2025-04-04T14:30:00+02:00')
    assert parse('Tender offer buyback final results 1,000 shares tendered 500 shares accepted') == dict(
        result=True, accepted=500, tendered=1000)
    assert parse('Public share repurchase offer price increased to EUR 13.00')['price'] == '13.00'
    for title in ['Aktienrückkauf über die Börse', 'Open-market repurchase programme',
                  'Takeover offer public share repurchase offer', 'Übernahmeangebot ' + TEXT]:
        assert parse(title) == {}


@pytest.mark.parametrize('bad', [
    {'isin': 'DE0006942809'}, {'closes': '2024-01-01T00:00:00Z'}, {'announced': '2025-01-01'},
    {'record_date': '2025-01-01'}, {'price': -1}, {'currency': 'ZZZ'}, {'shares': True},
    {'shares': -1}, {'shares': 1.5}, {'kind': 'auction', 'high': 10}, {'closes': '2024-04-20T00:00:00'},
    {'result': True, 'accepted': 2, 'tendered': 1}, {'accepted': 1},
    {'result': True, 'accepted': 1, 'tendered': 2, 'reported_ratio': 99},
])
def test_validation(bad):
    with pytest.raises(ValidationError):
        Offer(**{**FIELDS, **bad})


def test_clock_and_calculation():
    now = datetime.now(timezone.utc)
    row = Offer(**FIELDS).model_dump()
    row.update(opens=now, closes=now + timedelta(hours=48))
    assert list(dict(date_events(row, now))) == ['opened', 'closing_soon']
    assert not list(date_events(row, row['closes']))
    row.update(accepted=0, tendered=10)
    assert serialize(row)['ratio'] == 0
    assert row['amount'] == 18375
    row.update(tendered=0)
    assert serialize(row)['ratio'] is None
    assert csv_row({'company': ' =HYPERLINK()'})[EXPORT.index('company')].startswith("'")


def test_announcement_before_dates_are_known():
    announcement = Offer(isin=FIELDS['isin'], company='Beispiel AG', offer_ref='test', announced='2025-01-02')
    assert announcement.record_date is announcement.opens is announcement.closes is None
    assert not list(date_events(announcement.model_dump()))


def test_discovery_retries_robots_and_caching():
    html = b'<a href="rueckkaufangebot/">Tender offer buyback</a>' * 2
    html += b'<a href="https://other.invalid">Public share repurchase offer</a>'
    assert discover(html, BASE) == [NOTICE]
    attempts = []

    def respond(req):
        if req.url.path == '/robots.txt':
            return httpx.Response(200, text='User-agent: *\nDisallow: /private')
        attempts.append(req)
        if len(attempts) < 3:
            return httpx.Response(502)
        if len(attempts) == 3:
            return httpx.Response(304)
        return httpx.Response(429, headers={'Retry-After': '7200'})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        f = Fetcher(client, lambda _: None)
        with pytest.raises(Blocked):
            f.get('https://www.scherzer-ag.de/private', {})
        with pytest.raises(Blocked):
            f.get('https://127.0.0.1/', {})
        cache = {'etag': '"1"', 'digest': 'known'}
        assert f.get(BASE, cache) == cache and attempts[-1].headers['if-none-match'] == '"1"'
        for _ in range(2):
            with pytest.raises(Blocked):
                f.get(BASE, {})
        assert len(attempts) == 4 and f.blocked['www.scherzer-ag.de'] == 7200


@pytest.fixture
def database():
    dsn = os.getenv('BUYBACK_TEST_DSN')
    if not dsn:
        pytest.skip('Set BUYBACK_TEST_DSN on a local PostgreSQL test cluster')
    name = 'tender_test_' + uuid4().hex
    migration = next((Path(__file__).resolve().parents[2] / 'supabase/migrations').glob('*_tender_buybacks.sql'))
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        try:
            with ConnectionPool(make_conninfo(dsn, dbname=name), min_size=1, max_size=2,
                                kwargs={'autocommit': True, 'prepare_threshold': 0}) as pool:
                with db(pool) as cur:
                    for _ in range(2):
                        cur.execute(migration.read_text(), prepare=False)
                        cur.execute(migration.with_name('20270101163706_tender_opening_date.sql').read_text())
                        cur.execute(migration.with_name('20270101165807_tender_market_quotes.sql').read_text(), prepare=False)
                    assert cur.execute("""SELECT count(*) n FROM pg_tables
                        WHERE schemaname='tender' AND rowsecurity""").fetchone()['n'] == 12
                yield pool
        finally:
            conn.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))


def test_archive_replay(database):
    entry = dict(isin=FIELDS['isin'], company='Beispiel AG', offer_ref='test', ticker='PZS',
                 terms=dict(url=NOTICE, sha256='terms'), results=dict(url=NOTICE+'result', sha256='results'),
                 security=BASE)
    with db(database) as cur:
        for first in [True, False]:
            assert historical(cur, entry, parse(TEXT), dict(tendered=2000, accepted=1500, result=True),
                              datetime.now(timezone.utc)) is first
        assert cur.execute('SELECT count(*) n FROM tender.versions').fetchone()['n'] == 2
        assert not cur.execute('SELECT * FROM tender.alerts').fetchall()


def test_statuses_and_idempotent_clock_alerts(database):
    now = datetime.now(timezone.utc)
    past, future = now - timedelta(hours=4), now + timedelta(hours=4)
    cases = {
        'upcoming': dict(announced=now.date()),
        'open': dict(opens=past, closes=future),
        'closed': dict(closes=past),
        'completed': dict(closes=past, result=True),
        'cancelled': dict(closes=future, cancelled=True),
    }
    with db(database) as cur:
        for status, values in cases.items():
            offer = Offer(isin=FIELDS['isin'], company='Beispiel AG', offer_ref=status, **values)
            doc = stage(cur, NOTICE + status, status, {})
            publish(cur, doc, offer, 'admin', 0)
        cur.execute("SET LOCAL TIME ZONE 'Europe/Berlin'")
        clock_alerts(cur)
        clock_alerts(cur)
    app = FastAPI()
    app.include_router(router(lambda: {'id': 'reader'}, database))
    data = TestClient(app).get(PATH).json()
    assert {row['status'] for row in data['items']} == set(cases)
    alerts = [a['event'] for a in data['alerts']]
    assert alerts.count('opened') == alerts.count('closing_soon') == 1


def test_scheduled_discovery_review_amendments_and_failure(database, monkeypatch):
    user = {'id': 'reader'}
    app = FastAPI()
    app.include_router(router(lambda: user, database))
    c = TestClient(app)
    token = 's' * 40
    auth = {'Authorization': 'Bearer ' + token}
    monkeypatch.setenv('BUYBACK_SYNC_TOKEN', token)
    monkeypatch.setenv('BUYBACK_ADMIN_IDS', 'admin')
    monkeypatch.setattr(sync, 'INDEXES', [BASE])
    monkeypatch.setattr(sync, 'ARCHIVE', [])
    monkeypatch.setattr(sync, 'refresh_quotes', lambda pool: [])
    assert c.post(PATH + '/scheduled').status_code == 403
    assert c.post(PATH + '/refresh').status_code == c.get(PATH + '/review').status_code == 403
    assert c.get(PATH + '?sort=unknown').status_code == 422
    user['id'] = 'admin'
    notice = TEXT.replace('2024', '2099')

    def respond(req):
        if req.url.path == '/robots.txt':
            return httpx.Response(404)
        if notice is None:
            raise httpx.ReadTimeout('unavailable')
        html = '<a href="rueckkaufangebot/">Tender offer buyback</a>' if str(req.url) == BASE else notice
        return httpx.Response(200, content=('<html><meta charset="utf-8">' + html + '</html>').encode(),
                              headers={'Content-Type': 'text/html'})

    def advance():
        with db(database) as cur:
            cur.execute("UPDATE tender.runs SET started=now()-interval '1 hour'")

    def decide(draft, values, version):
        return c.post(PATH + '/review/' + str(draft['id']), json=dict(offer=values, expected=version))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(sync, 'Fetcher', lambda _: Fetcher(client, lambda s: None))
        scan = c.post(PATH + '/scheduled', headers=auth).json()
        assert scan['outcome'] == 'ok' and scan['checked'] == 2 and scan['published'] == 0
        assert c.post(PATH + '/scheduled', headers=auth).json()['outcome'] == 'skipped'
        assert c.post(PATH + '/refresh').status_code == 429
        advance()
        assert c.post(PATH + '/refresh').status_code == 202
        assert c.get(PATH).json()['total'] == 0
        draft, = c.get(PATH + '/review').json()['pending']
        data = dict(draft['proposal'], offer_ref='test', ticker='PZS', exchange='Frankfurt')
        oid = decide(draft, data, 0).json()['id']
        assert decide(draft, data, 0).status_code == 409
        notice = notice.replace('12,25', '13,50').replace('1.500', '1.800').replace('2. April', '4. April')
        advance()
        assert c.post(PATH + '/scheduled', headers=auth).status_code == 200
        draft, = c.get(PATH + '/review').json()['pending']
        assert 'price, shares, closes' in draft['reason']
        data.update(draft['proposal'])
        assert decide(draft, data, 0).status_code == 409
        assert decide(draft, data, 1).json()['id'] == oid
        notice = 'Public share repurchase offer final results 2,000 shares tendered 1,500 shares accepted'
        advance()
        assert c.post(PATH + '/scheduled', headers=auth).status_code == 200
        draft, = c.get(PATH + '/review').json()['pending']
        data.update(draft['proposal'])
        assert decide(draft, data, 2).status_code == 200
        with db(database) as cur:
            cur.execute("""INSERT INTO tender.market_quotes(isin,feed,price,currency,provider,venue,as_of,indicative)
                VALUES(%s,'daily',10,'EUR','test','Hamburg',now(),false)""", (data['isin'],))
        listing = c.get(PATH + '?q=beispiel&status=completed&year=2099&sort=amount').json()
        row, = listing['items']
        assert row['ratio'] == 75 and row['premium'] == 35 and row['version'] == 3
        assert row['provenance']['price'] == NOTICE
        assert {a['event'] for a in listing['alerts']} == {
            'announced', 'size_changed', 'extended', 'price_changed', 'acceptance', 'results'}
        assert len(c.get(f'{PATH}/{oid}/history').json()) == 3
        assert c.get(PATH + '?page=2&size=1').json()['items'] == []
        assert 'Beispiel' in c.get(PATH + '?export=true&kind=fixed').text
        assert 'Beispiel' not in c.get(PATH + '?export=true&kind=auction').text
        advance()
        notice = None
        assert c.post(PATH + '/scheduled', headers=auth).status_code == 503
        failed = c.get(PATH).json()
        assert failed['last_success'] == listing['last_success']
        assert failed['latest']['outcome'] == 'failed' and failed['total'] == 1


def test_directory_and_global_discovery(database, monkeypatch):
    from buybacks.setup import install
    from buybacks.discovery import slots, relevant

    token = 'y' * 40
    monkeypatch.setenv('BUYBACK_SYNC_TOKEN', token)
    monkeypatch.delenv('BUYBACK_ADMIN_EMAIL', raising=False)
    with database.connection() as conn:
        install(conn)
    with db(database) as cur:
        cur.execute("""INSERT INTO tender.universe VALUES
            ('DE0006942808','529900L5AIT07HWHCJ66','Scherzer & Co. AG',ARRAY['FRAB'],current_date),
            ('DE0007164600','529900D6BF99LW9R2E68','SAP SE',ARRAY['XETA'],current_date)""")
    app = FastAPI()
    app.include_router(router(lambda: {'id': 'reader'}, database))
    c = TestClient(app)
    auth = {'Authorization': 'Bearer ' + token}
    assert c.get(PATH + '/discovery').status_code == 403
    assert c.post(PATH + '/discovery', json={}).status_code == 403
    hits = {
        'https://news.example/notice': 'Scherzer & Co. AG beschließt öffentliches Aktienrückkaufangebot',
        'https://other.example/duplicate': 'Scherzer & Co. AG beschließt öffentliches Aktienrückkaufangebot',
        'https://news.example/other': 'SAP SE reports share repurchase offer results',
        'https://127.0.0.1/x': 'SAP SE tender offer buyback',
        'https://news.example/wrong': 'Unlisted company announces share buyback offer',
        'https://news.example/market': 'SAP SE open market buyback',
    }
    body = dict(feed='translation', stamp='20240101123000', count=17, hits=hits)
    for count in (2, 0):
        assert c.post(PATH + '/discovery', json=body, headers=auth).json()['added'] == count
    listing = c.get(PATH + '?q=DE0007164600').json()
    assert listing['total'] == 0
    assert listing['discovery']['reports'] == 2
    assert listing['discovery']['news'][0]['event'] == 'results'
    assert listing['discovery']['listings'][0]['venues'] == ['XETA']
    assert not relevant('SAP SE takeover offer')
    assert not relevant('Scherzer & Co. AG debt tender offer for bonds')
    todo = list(slots(datetime(2024, 1, 1, 12, 45, tzinfo=timezone.utc), ['20240101123000']))
    assert '20240101123000' not in todo and '20240101121500' in todo


def test_automatic_terms_extension_and_conflict(database):
    from buybacks.automatic import automatic
    url = 'https://www.scherzer-ag.de/terms.pdf'
    patch = dict(parse(TEXT.replace('2024', '2099')), company='Scherzer & Co. AG')
    with db(database) as cur:
        assert automatic(cur, stage(cur, url, 'original', patch))
        revised = dict(patch, closes='2099-04-04T00:00:00+02:00', price='14.00', shares=2000)
        assert automatic(cur, stage(cur, url, 'revised', revised))
        assert not automatic(cur, stage(cur, url + '-disputed', 'different', dict(patch, price='11')))
        assert not automatic(cur, stage(cur, 'https://other.example/news', 'third-party', patch))
        assert not automatic(cur, stage(cur, url, 'missing', {'review': 'Check multiple classes'}))
        row, = cur.execute('SELECT * FROM tender.offers').fetchall()
        assert row['price'] == 14 and row['version'] == 2
        assert {a['event'] for a in cur.execute('SELECT event FROM tender.alerts')} == {
            'announced', 'size_changed', 'extended', 'price_changed'}


def test_streamed_sources_ignore_xml_header_and_decode_titles():
    import io
    import zipfile
    from buybacks.discovery import articles, equity_records, field

    def bundle(name, content):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr(name, content)
        return buffer.getvalue()

    xml = b'<BizData><Id>Header</Id><RefData><Id>DE0007164600</Id><ClssfctnTp>ESVUFB</ClssfctnTp></RefData></BizData>'
    row, = equity_records(bundle('a.xml', xml))
    assert field(row, b'Id') == 'DE0007164600'
    fields = [''] * 27
    fields[4] = 'https://news.example/abc'
    fields[26] = '<PAGE_TITLE>SAP SE Aktienr&#xfc;ckkaufangebot</PAGE_TITLE>'
    assert articles(bundle('a.csv', '\t'.join(fields))) == (1, {fields[4]: 'SAP SE Aktienrückkaufangebot'})


def test_venue_names_prefer_corroborated_issuer_over_abbreviations():
    from buybacks.discovery import preferred_name
    names = ['EXAMPLE TECHN. NA O.N.', 'Example Technologies AG', 'EXAMPLE TECHNOLOGIES AG', 'Old Holding AG']
    assert preferred_name(names) == 'Example Technologies AG'


def test_delayed_schedule_catches_up_both_feeds(monkeypatch):
    from buybacks import discovery
    end = datetime(2026, 11, 12, 12, tzinfo=timezone.utc)
    state = {feed: ['20261112030000'] for feed in discovery.FEEDS}
    posted = []
    monkeypatch.setattr(discovery, 'latest', lambda feed: end)
    monkeypatch.setattr(discovery, 'transfer', lambda url, limit: b'feed')
    monkeypatch.setattr(discovery, 'articles', lambda data: (1, {}))

    def submit(payload):
        posted.append((payload['feed'], payload['stamp']))
        return {'added': 0}

    monkeypatch.setattr(discovery, 'api', submit)
    assert discovery.scan(state) == []
    assert len(set(posted)) == 72
    for feed in state:
        assert (feed, '20261112031500') in posted
        assert (feed, '20261112120000') in posted


def test_awake_worker_obeys_database_lease_and_hourly_cooldown(database):
    assert sync.claim(database, automatic=True)
    assert sync.claim(database) is None
    with db(database) as cur:
        cur.execute("UPDATE tender.runs SET started=now()-interval '30 minutes', outcome='ok', finished=now()")
    assert sync.claim(database, automatic=True) is None
    with db(database) as cur:
        cur.execute("UPDATE tender.runs SET started=now()-interval '61 minutes'")
    assert sync.claim(database, automatic=True)
    assert sync.claim(database, automatic=True) is None


def test_issuer_window_and_split_allocation_results():
    terms = parse('Der Vorstand der Beispiel AG (ABC, ISIN: DE0006942808) beschließt '
                  'ein öffentliches Aktienrückkaufangebot zum Kaufpreis von € 12,00. '
                  'Die Frist zur Annahme des Rückkaufangebots beginnt am 28. September 2026 um 0:00 Uhr '
                  'und endet am 09. Oktober 2026 um 24:00 Uhr')
    assert terms['company'] == 'Beispiel AG'
    assert terms['opens'] == '2026-09-28T00:00:00+02:00'
    assert terms['closes'] == '2026-10-10T00:00:00+02:00'
    results = parse('Aktienrückkaufangebot. Es wurden insgesamt 1.200 Aktien wirksam angedient. '
                    '900 Aktien zurückerworben. Insgesamt hat Beispiel 1.000 eigene Aktien erworben.')
    assert results == {'result': True, 'accepted': 1000, 'tendered': 1200}


def test_approved_document_hosts_and_new_issuer_indexes():
    from buybacks.domain import valid_isin
    from buybacks.issuers import FEEDS
    from buybacks.sources import safe

    for host, issuer in FEEDS.items():
        assert valid_isin(issuer['isin'])
        assert all(safe('https://' + host + path) for path in issuer['indexes'])
    cdn = 'https://cdn.all-for-one.com/corporate-media/company/investor_relations/'
    link = cdn + '2027/angebotsunterlage.pdf'
    html = ''.join(f'<a href="{u}">Angebotsunterlage</a>' for u in [
        link, link, cdn + '../other.pdf', link + '?extra', 'https://www.datron.de/angebot.pdf',
        'https://cdn.all-for-one.com/unapproved/angebot.pdf', 'https://other.invalid/doc.pdf'])
    index = next(u for u in INDEXES if 'www.all-for-one.com' in u)
    assert discover(html, index) == [link]
    assert not discover(html, BASE)
    assert not discover(html, link)
    assert discover('<a href="/aktienrueckkauf2028/">2028</a>', 'https://www.clere.de/clere-aktie/') == [
        'https://www.clere.de/aktienrueckkauf2028/']


FORMAL = ('Freiwilliges öffentliches Aktienrückkaufangebot der Aumann AG an ihre Aktionäre '
          'zum Erwerb von bis zu 1.800 Stückaktien ISIN DE000A2DAM03 gegen Zahlung einer Geldleistung '
          'in Höhe von EUR 8,25 je Aktie Annahmefrist: Montag, den 03. Juni 2024 bis '
          'Freitag, den 21. Juni 2024, 24:00 Uhr')
INCREASE = ('Änderung der Angebotsunterlage Aktienrückkaufangebot der Aumann AG bis zu 1.800 Stückaktien '
            'ISIN DE000A2DAM03 Änderung des Angebotspreises Der Angebotspreis von ursprünglich '
            'EUR 8,25 je Aumann-Aktie auf EUR 9,50 je Aumann-Aktie erhöht. '
            'Die weiteren Bedingungen des Angebots bleiben unverändert. Beelen, 12. Juni 2024')
FINAL = ('Ergebnis des Aktienrückkaufangebots der Aumann AG ISIN DE000A2DAM03 '
         'Im Rahmen des bis zum 21. Juni 2024 befristeten Aktienrückkaufangebots wurden '
         '2.500 Stückaktien der Aumann AG angedient. Bis zu 1.800 Aktien. '
         'Weitere Stücke mit einer Zuteilungsquote von rund 55 %. '
         'Es wurden damit insgesamt 1.780 Stückaktien zurück erworben.')


def test_date_only_and_partial_totals():
    from buybacks.issuers import FEEDS
    from buybacks.notices import notice
    issuer = FEEDS['www.aumann.com']
    patch = notice(FORMAL, issuer)
    assert 'opens' not in patch and patch['opens_on'] == '2024-06-03'
    assert patch['closes'] == '2024-06-22T00:00:00+02:00'
    with pytest.raises(ValueError):
        notice(FORMAL.replace('DE000A2DAM03', 'DE0006942808'), issuer)
    with pytest.raises(ValueError):
        notice(FORMAL.replace('EUR', 'USD'), issuer)
    with pytest.raises(ValueError):
        notice(FORMAL + ' in Höhe von EUR 7,80 je Aktie', issuer)
    assert not notice('Übernahmeangebot ' + FORMAL, issuer)
    assert not notice('Aumann AG kauft Aktien über die Börse zurück', issuer)
    assert notice(FORMAL + ' Stammaktien und Vorzugsaktien', issuer).get('review')
    result = notice(FINAL.split('Es wurden')[0] + 'Die endgültige Annahmequote beträgt rd. 61,0%.', issuer)
    assert result['reported_ratio'] == '61.0' and result['tendered'] == 2500 and 'accepted' not in result
    assert 'reported_ratio' not in notice(FINAL, issuer)


def test_direct_feed_newest_first_replay_and_missing_documents(database, monkeypatch):
    from buybacks.sources import decode
    index = 'https://www.aumann.com/investor-relations/aktienrueckkauf'
    origin = 'https://www.aumann.com/'
    monkeypatch.setattr(sync, 'INDEXES', [index])
    monkeypatch.setattr(sync, 'ARCHIVE', [])
    pages = {'result': FINAL, 'change': INCREASE}

    class Feed:
        blocked = {}

        def get(self, url, cache):
            if url == index:
                html = ''.join(f'<a href="/{k}.pdf">Angebotsunterlage</a>' for k in pages)
                return decode(url, html.encode(), {'content-type': 'text/html'}, {})
            text = pages[url.removeprefix(origin)[:-4]]
            if text is None:
                raise Blocked('Offline')
            monkeypatch.setattr('buybacks.sources.pdf_text', lambda _: text)
            return decode(url, b'%PDF' + text.encode(), {}, cache)

    def scan():
        with db(database) as cur:
            cur.execute("UPDATE tender.runs SET started=now()-interval '2 hours'")
        return sync.run(database, sync.claim(database), fetcher=Feed(), quotes=lambda _: [])

    assert scan()['pending'] == 2
    pages['terms'] = FORMAL
    pages['change'] = None
    assert scan()['outcome'] == 'partial'
    pages['change'] = INCREASE
    report = scan()
    assert report['published'] == report['completed'] == 1
    assert report['versions'] == 3 and report['pending'] == 0
    replay = scan()
    assert replay['imported'] == 0 and replay['catalog'] == report['catalog']
    with db(database) as cur:
        row, = cur.execute('SELECT * FROM tender.offers').fetchall()
        assert row['price'] == 9.5 and row['accepted'] == 1780 and row['tendered'] == 2500
        assert row['provenance']['price'] == origin + 'change.pdf'
        assert row['provenance']['opens_on'] == origin + 'terms.pdf'
        assert row['provenance']['accepted'] == origin + 'result.pdf'
        assert not cur.execute('SELECT * FROM tender.alerts').fetchall()
        assert not cur.execute("SELECT * FROM tender.documents WHERE state='pending'").fetchall()
    app = FastAPI()
    app.include_router(router(lambda: {'id': 'reader'}, database))
    response = TestClient(app).get(PATH + '?sort=opens&year=2024').json()['items'][0]
    assert response['opens_on'] == '2024-06-03' and response['opens'] is None
    assert float(response['ratio']) == 71.2


def test_results_require_matching_dates_and_terms(database):
    from buybacks.issuers import FEEDS
    from buybacks.notices import notice
    issuer = FEEDS['www.aumann.com']
    stats = {'pending': 0, 'imported': 0}
    for i, body in enumerate([FORMAL, INCREASE.replace('8,25', '7,25'), FINAL.replace('21. Juni', '20. Juni'),
                              FINAL.replace('1.800', '1.900'), FINAL.replace('1.780', '2.000')]):
        sync.stage_notice(database, f'https://www.aumann.com/{i}.pdf', {},
                          dict(digest=str(i), extracted=notice(body, issuer)), stats)
    assert stats == {'pending': 4, 'imported': 1}
    with db(database) as cur:
        row, = cur.execute('SELECT * FROM tender.offers').fetchall()
        assert not row['result'] and row['version'] == 1 and row['price'] == 8.25


def test_conflicting_terms_do_not_publish_in_index_order(database):
    from buybacks.issuers import FEEDS
    from buybacks.notices import notice
    issuer = FEEDS['www.aumann.com']
    stats = {'errors': [], 'pending': 0, 'imported': 0}
    seen = {f'https://www.aumann.com/{i}.pdf': dict(digest=str(i), extracted=notice(body, issuer))
            for i, body in enumerate([FORMAL, FORMAL.replace('8,25', '9,50')])}
    sync.import_notices(database, seen, stats)
    assert stats['pending'] == 2 and not stats['imported']


def test_exchange_quotes_without_yahoo(database, monkeypatch):
    from buybacks import quotes
    from buybacks.venues import Snapshot
    now = datetime.now(timezone.utc)
    daily = {}
    with db(database) as cur:
        for i, isin in enumerate(sorted(quotes.VENUE_ONLY)):
            offer = Offer(**{**FIELDS, 'isin': isin, 'ticker': quotes.SYMBOLS[isin], 'exchange': 'Frankfurt'})
            publish(cur, stage(cur, NOTICE + isin, str(i), {}), offer, 'admin', 0)
            daily[isin] = Snapshot(10 + i, now - timedelta(days=2), 'Hamburg', True)
    monkeypatch.setattr('market_data.get_stock_overview', lambda _: pytest.fail('Unexpected Yahoo request'))
    monkeypatch.setattr(quotes, 'daily_prices', lambda ids: {key: daily[key] for key in ids})
    assert quotes.refresh_quotes(database) == []
    app = FastAPI()
    app.include_router(router(lambda: {'id': 'reader'}, database))
    c = TestClient(app)
    for row in c.get(PATH).json()['items']:
        assert row['market'] == daily[row['isin']].price and row['premium'] is not None
        assert row['quote_venue'] == 'Hamburg' and row['indicative'] is True
    assert 'Hamburg' in c.get(PATH + '?export=true').text
    monkeypatch.setattr(quotes, 'daily_prices', lambda _: {})
    assert quotes.refresh_quotes(database) == []
    with db(database) as cur:
        quotes.save(cur, isin, 'daily', Snapshot(99, now - timedelta(days=3), 'Xetra', False), 'test')
        assert cur.execute('SELECT price FROM tender.market_quotes WHERE isin=%s', (isin,)).fetchone()['price'] != 99
        cur.execute("UPDATE tender.market_quotes SET as_of=now()-interval '8 days',checked=now()")
    assert len(quotes.refresh_quotes(database)) == 3
    assert all(r['market'] is None and r['premium'] is None for r in c.get(PATH).json()['items'])
