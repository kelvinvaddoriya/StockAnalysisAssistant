"""Standard-library GitHub Actions worker. Never visit news links or pass our token to feeds."""
import csv
from collections import Counter
import hashlib
import html
import io
import json
import os
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

API = 'https://bourse-backend-8bbv.onrender.com/api/buybacks/discovery'
MIC = 'https://www.iso20022.org/sites/default/files/ISO10383_MIC/ISO10383_MIC.csv'
ESMA = 'https://registers.esma.europa.eu/solr/esma_registers_firds_files/select'
GKG = 'https://data.gdeltproject.org/gdeltv2/'
STAMP = '%Y%m%d%H%M%S'
QUARTER = timedelta(minutes=15)
FEEDS = ('original', 'translation')
TENDER = re.compile(
    r'(?:aktien ?)?r(?:ü|ue|u)ck(?:kaufs?|erwerbs) ?angebot|angebot zum (?:rückkauf|erwerb) eigener aktien|'
    r'(?:share|stock|equity) (?:buy ?back|repurchase) (?:tender )?offer|'
    r'(?:repurchase|buy ?back) (?:of .{1,40} )?(?:by |via |through |by way of )?(?:a )?tender offer|'
    r'(?:issuer |self |dutch auction )tender offer|tender offer (?:for (?:its |own )|to (?:buy|repurchase)|buyback)|'
    r'öffentliche[snrm]? rückkaufangebot', re.I)
EXCLUDE = re.compile(r'übernahmeangebot|pflichtangebot|takeover offer|debt tender|tender offer for '
                     r'(?:any|outstanding|senior|notes|bonds)|\b(?:bonds?|debentures|notes due)\b', re.I)


class DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def transfer(url, limit, data=None, token=None):
    if token and url != API:
        raise ValueError('Unexpected destination')
    headers = {'User-Agent': 'BourseTenderTracker/1.0 (+https://stock-analysis-assistant.vercel.app/)'}
    if token:
        headers.update(Authorization='Bearer ' + token, **{'Content-Type': 'application/json'})
    for attempt in range(3):
        try:
            req = Request(url, data=data, headers=headers)
            with build_opener(DirectOnly).open(req, timeout=90) as response:
                body = response.read(limit + 1)
            if not body or len(body) > limit:
                raise ValueError('Invalid response length')
            return body
        except OSError as exc:
            code = getattr(exc, 'code', 500)
            if code < 500 or attempt == 2 or 'Retry-After' in (getattr(exc, 'headers', None) or {}):
                raise
            time.sleep(2 ** (attempt + 1))


def api(payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    return json.loads(transfer(API, 100000, data, os.environ['BUYBACK_SYNC_TOKEN']))


def member(blob, suffix, maximum):
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        entry, = archive.infolist()
        if not entry.filename.lower().endswith(suffix) or not 0 < entry.file_size <= maximum:
            raise ValueError('Invalid feed archive')
        with archive.open(entry) as stream:
            yield from stream


def full_files():
    query = urlencode(dict(q='file_name:FULINS_E_*', wt='json', rows=30, sort='publication_date desc'))
    docs = json.loads(transfer(ESMA + '?' + query, 250000))['response']['docs']
    first = docs[0]['file_name']
    day, parts = re.fullmatch(r'FULINS_E_(\d{8})_\d\dof(\d\d)\.zip', first).groups()
    files = {d['file_name']: d['checksum'] for d in docs}
    names = [f'FULINS_E_{day}_{i:02}of{parts}.zip' for i in range(1, int(parts)+1)]
    return datetime.strptime(day, '%Y%m%d').date().isoformat(), [(n, files[n]) for n in names]


def equity_records(blob):
    # FIRDS XML is continuous across lines. Bound each fragment and reject incomplete files.
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        item, = archive.infolist()
        if not item.filename.endswith('.xml') or item.file_size > 800_000_000:
            raise ValueError('Unexpected ESMA archive')
        with archive.open(item) as stream:
            tail = b''
            while block := stream.read(1024 * 1024):
                *items, tail = (tail + block).split(b'</RefData>')
                if len(tail) > 1024 * 1024:
                    raise ValueError('Unexpected record format')
                for record in items:
                    if re.search(rb'<ClssfctnTp>E[SPCFMLD]', record):
                        yield record.partition(b'<RefData>')[2]
            if b'</BizData>' not in tail:
                raise ValueError('Truncated reference data')


def field(xml, tag):
    return xml.partition(b'<' + tag + b'>')[2].partition(b'<')[0].decode()


LEGAL_NAME = re.compile(r'\b(?:AG|SE|KGaA|Inc\.?|Corp\.?|Ltd\.?|PLC|NV|SA|GmbH)$', re.I)


def preferred_name(names):
    """Prefer legal names corroborated across venues over abbreviations and obsolete names."""
    counts = Counter(name.casefold() for name in names)
    return max(names, key=lambda n: (bool(LEGAL_NAME.search(n)), len(n) >= 5,
                                     counts[n.casefold()], not n.isupper(), -len(n)))


def directory(day, files):
    codes = csv.DictReader(io.StringIO(transfer(MIC, 8_000_000).decode('utf-8-sig')))
    markets = {r['MIC'] for r in codes if r['ISO COUNTRY CODE (ISO 3166)'] == 'DE'
               and r['STATUS'] == 'ACTIVE' and r['MARKET CATEGORY CODE'] in ('RMKT', 'MLTF')}
    rows = {}
    for filename, digest in files:
        blob = transfer('https://firds.esma.europa.eu/firds/' + filename, 80_000_000)
        if hashlib.md5(blob, usedforsecurity=False).hexdigest() != digest.lower():
            raise ValueError('ESMA download checksum mismatch')
        for record in equity_records(blob):
            venue = record.partition(b'<TradgVnRltdAttrbts>')[2]
            mic = field(venue, b'Id')
            end = field(venue, b'TermntnDt')[:10]
            if mic not in markets or (end and end <= day) or field(venue, b'FrstTradDt')[:10] > day:
                continue
            isin, lei = field(record, b'Id'), field(record, b'Issr')
            name = html.unescape(field(record, b'FullNm')).strip()
            if not name or not re.fullmatch('[A-Z0-9]{20}', lei):
                continue
            name = re.split(r'\s+(?:inhaber-?|namens-?|ordinary shares|reg\.? sh|shrs\b|cmn\b)', name, flags=re.I)[0]
            current = rows.setdefault(isin, [lei, [], set()])
            current[1].append(name)
            current[2].add(mic)
    return [[isin, lei, preferred_name(names), sorted(venues)] for isin, (lei, names, venues) in sorted(rows.items())]


def news_url(url):
    try:
        p = urlsplit(url)
        return bool(len(url) <= 500 and p.scheme == 'https' and p.netloc == p.hostname
                    and re.fullmatch(r'[a-z0-9.-]+\.[a-z]{2,24}', p.netloc)
                    and not re.search(r'[\s\\\x00-\x1f]', url))
    except ValueError:
        return False


def relevant(text):
    normalized = re.sub(r'[-_\s]+', ' ', text)
    return bool(TENDER.search(normalized) and not EXCLUDE.search(normalized))


def articles(blob):
    hits = {}
    count = 0
    for line in member(blob, '.csv', 550_000_000):
        parts = line.rstrip(b'\r\n').split(b'\t')
        if len(parts) != 27:
            continue
        count += 1
        url = parts[4].decode(errors='replace').split('#')[0]
        title = parts[26].partition(b'<PAGE_TITLE>')[2].partition(b'</PAGE_TITLE>')[0]
        title = ' '.join(html.unescape(title.decode(errors='replace')).split())[:500]
        if news_url(url) and relevant(title + ' ' + unquote(urlsplit(url).path)):
            hits[url] = title
    if not count:
        raise ValueError('Empty GKG file')
    return count, hits


def latest(feed):
    suffix = '-translation' if feed == 'translation' else ''
    data = transfer(GKG + 'lastupdate' + suffix + '.txt', 4096).decode()
    stamp = re.search(r'/(\d{14})(?:\.translation)?\.gkg\.csv\.zip', data)[1]
    return datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc)


def slots(end, completed):
    # Prefer new files. Retry holes back to the earliest recorded batch for up to 48 hours.
    start = end - 7 * QUARTER
    if completed:
        oldest = datetime.strptime(min(completed), STAMP).replace(tzinfo=timezone.utc)
        start = max(end - 191 * QUARTER, min(oldest, start))
    while end >= start:
        key = end.strftime(STAMP)
        if key not in completed:
            yield key
        end -= QUARTER


def scan(state, backfill=None):
    failures = []
    for feed in FEEDS:
        suffix = 'translation.' if feed == 'translation' else ''
        try:
            end = latest(feed)
        except Exception as exc:
            failures.append((feed, type(exc).__name__))
            continue
        pending = list(slots(end, state[feed]))
        if backfill and backfill not in state[feed]:
            pending.insert(0, backfill)
        # A delayed schedule can leave far more than 20 missing quarters.
        for key in dict.fromkeys(pending):
            try:
                blob = transfer(GKG + key + '.' + suffix + 'gkg.csv.zip', 60_000_000)
                count, hits = articles(blob)
                result = api(dict(feed=feed, stamp=key, count=count, hits=hits))
                print(feed, key, count, 'articles,', len(hits), 'candidates,', result['added'], 'new reports')
            except Exception as exc:
                failures.append((feed, key, type(exc).__name__))
                if getattr(exc, 'code', None) == 429:
                    return failures
    return failures


def main():
    state = api()
    backfill = os.getenv('BACKFILL_SLOT') or None
    if backfill:
        datetime.strptime(backfill, STAMP)
        if not re.fullmatch(r'20\d{8}(?:00|15|30|45)00', backfill):
            raise ValueError('Invalid UTC quarter hour')
    try:
        day, files = full_files()
        if not state['directory'] or day > state['directory'] or os.getenv('REFRESH_DIRECTORY') == 'true':
            print('FIRDS', day, api(dict(day=day, rows=directory(day, files))))
    except Exception as exc:
        if not state['directory']:
            raise
        print('::warning::Using previous directory after', type(exc).__name__)
    errors = scan(state, backfill)
    print('Coverage', api()['coverage'])
    if errors:
        raise RuntimeError(f'Incomplete scan, will retry missing intervals: {errors}')


if __name__ == '__main__':
    main()
