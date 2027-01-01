"""Daily European exchange prices from Sparcero's free, scriptable MiFID II file service."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import logging
import re
import tarfile
import time

from cachetools import LRUCache
import httpx

from .sources import AGENT

log = logging.getLogger(__name__)
BASE = 'https://fileservice.sparcero.com/'
# Match the advertised archive, operating MIC and segment together.
VENUES = {
    'xetra': {'XETR': ('Xetra', {'XETA', 'XETB', 'XETS', 'XEMA', 'XEMB', 'XEMI'})},
    'boersenAg': {'XHAM': ('Hamburg', {'HAMA', 'HAMB'}), 'XDUS': ('Düsseldorf', {'DUSA', 'DUSB'}),
                  'XHAN': ('Hannover', {'HANA', 'HANB'})},
    'boerseFrankfurt': {'XFRA': ('Frankfurt', {'FRAA', 'FRAB', 'FRAS'})},
    'tradegate': {'TGAT': ('Tradegate', {'XGAT', 'XGRM'})},
}
# One synchronization at a time. Cache only the small matching subsets, never whole archives.
_CACHE = LRUCache(maxsize=12)


@dataclass(frozen=True)
class Snapshot:
    price: Decimal
    as_of: datetime
    venue: str
    indicative: bool

    def rank(self):
        # Prefer an actual transaction to a price published without volume on the same day.
        return self.as_of.date(), not self.indicative, self.as_of


def download(client, path, limit, deadline):
    body = bytearray()
    with client.stream('GET', BASE + path) as res:
        res.raise_for_status()
        for block in res.iter_bytes(65536):
            if time.monotonic() > deadline or len(body) + len(block) > limit:
                raise ValueError('Exchange feed limit exceeded')
            body.extend(block)
    return body


def snapshot(row, source, mic, session, isins):
    venue, segments = VENUES[source][mic]
    if (row.get('isin') not in isins or row.get('currency') != 'EUR'
            or row.get('operatingVenue') != mic or row.get('venue') not in segments):
        return None
    price, volume = Decimal(str(row['price'])), Decimal(str(row['volume']))
    stamp = datetime.fromtimestamp(float(row['tradingDateTime']), timezone.utc)
    if (stamp.date() != session or not price.is_finite() or not volume.is_finite()
            or price <= 0 or price > 100000000 or volume < 0):
        return None
    return Snapshot(price, stamp, venue, volume == 0)


def merge(values, isin, candidate):
    if candidate and (isin not in values or candidate.rank() > values[isin].rank()):
        values[isin] = candidate


def read_minute(file, source, mic, session, isins, pattern, values):
    while line := file.readline(8193):
        if len(line) > 8192:
            raise ValueError('Oversized trade row')
        if not pattern.search(line):
            continue
        try:
            row = json.loads(line, parse_float=Decimal)
            candidate = snapshot(row, source, mic, session, isins)
            merge(values, row['isin'], candidate)
        except (ValueError, KeyError, TypeError, InvalidOperation, OverflowError, OSError, AttributeError):
            continue


def parse_archive(body, source, session, isins):
    values = {}
    pattern = re.compile(b'|'.join(re.escape(i.encode()) for i in sorted(isins)))
    size = 0
    with tarfile.open(fileobj=io.BytesIO(body), mode='r|gz') as archive:
        for index, member in enumerate(archive):
            size += member.size
            if size > 256 << 20 or index >= 10000:
                raise ValueError('Archive exceeds budget')
            parts = member.name.split('/')
            if (not member.isfile() or len(parts) != 3 or parts[0] not in VENUES[source]
                    or parts[1] != session.isoformat() or not re.fullmatch(r'\d\d-\d\d\.jsonl', parts[2])):
                continue
            with archive.extractfile(member) as file:
                read_minute(file, source, parts[0], session, isins, pattern, values)
    return values


def archive_prices(client, source, entry, isins, deadline):
    session = date.fromisoformat(entry['date'])
    path = f'postTrade/{source}/{source}-{session}.tar.gz'
    if path != entry['file'] or not 0 < entry['bytes'] <= 24 << 20:
        raise ValueError('Unexpected archive')
    key = path, entry['sha256'], isins
    if key not in _CACHE:
        body = download(client, path, entry['bytes'], deadline)
        if len(body) != entry['bytes'] or hashlib.sha256(body).hexdigest() != entry['sha256']:
            raise ValueError('Archive integrity check failed')
        _CACHE[key] = parse_archive(body, source, session, isins)
    return _CACHE[key]


def daily_prices(isins, *, today=None, transport=None):
    if not isins:
        return {}
    today = today or datetime.now(timezone.utc).date()
    earliest = (today - timedelta(days=7)).isoformat()
    deadline = time.monotonic() + 55
    values = {}
    with httpx.Client(timeout=8, transport=transport, headers={'User-Agent': AGENT}, trust_env=False) as client:
        manifest = json.loads(download(client, 'index.json', 8 << 20, deadline))
        sources = {s['source']: s['files'] for s in manifest['sources']}
        for source in VENUES:
            if source not in ('xetra', 'boersenAg') and len(values) == len(isins) and all(
                    not v.indicative or v.venue == 'Hamburg' for v in values.values()):
                break
            if time.monotonic() >= deadline:
                break
            try:
                files = [f for f in sources[source] if earliest <= f['date'] < today.isoformat()]
                if files:
                    latest = max(files, key=lambda f: f['date'])
                    for isin, value in archive_prices(client, source, latest, frozenset(isins), deadline).items():
                        merge(values, isin, value)
            except (httpx.HTTPError, ValueError, KeyError, TypeError, tarfile.TarError, OSError, EOFError) as exc:
                log.warning('Tender venue archive unavailable %s (%s)', source, type(exc).__name__)
    return values
