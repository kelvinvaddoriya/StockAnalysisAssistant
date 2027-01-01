"""MiFID II file format fixtures. No network requests or real personal data."""
from datetime import date, datetime, timezone
import hashlib
import io
import json
import tarfile

import httpx
import pytest

from buybacks.venues import daily_prices, parse_archive

DAY = date(2026, 12, 30)
TODAY = date(2027, 1, 1)
SMW = 'DE000A1RFMZ1'
TLG = 'DE000A12B8Z4'
A1OS = 'DE0005110001'
STAMP = datetime(2026, 12, 30, 8, 15, tzinfo=timezone.utc).timestamp()


def trade(**changes):
    return dict(dict(isin=SMW, price=8.50, volume=10, operatingVenue='XETR', venue='XETB',
                     tradingDateTime=STAMP, currency='EUR'), **changes)


def archive(mic, *rows):
    data = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        entry = tarfile.TarInfo(f'{mic}/{DAY}/08-15.jsonl')
        entry.size = len(data)
        t.addfile(entry, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize('bad', [
    {'isin': TLG}, {'currency': 'USD'}, {'price': 'NaN'}, {'price': 0}, {'price': -1},
    {'volume': None}, {'volume': -1}, {'tradingDateTime': STAMP + 86400},
    {'operatingVenue': 'XHAM'}, {'venue': 'HAMB'}, {'tradingDateTime': 'bad'},
])
def test_bad_trade_is_rejected(bad):
    assert not parse_archive(archive('XETR', trade(**bad)), 'xetra', DAY, {SMW})


def test_price_selection_is_order_independent():
    data = archive('XETR', trade(price=9, tradingDateTime=STAMP+5),
                   trade(price=10, volume='0', tradingDateTime=STAMP+10), trade())
    value = parse_archive(data, 'xetra', DAY, {SMW})[SMW]
    assert value.price == 9 and value.venue == 'Xetra' and not value.indicative


def test_source_failure_and_cache():
    requests = []
    files = {
        'xetra': archive('XETR', trade()),
        'boersenAg': archive('XHAM', *(trade(isin=isin, operatingVenue='XHAM', venue='HAMB',
                                             price=p, volume=0) for isin, p in [(TLG, 15), (A1OS, 45)])),
        'boerseFrankfurt': archive('XFRA', trade(venue='FRAB', operatingVenue='XFRA', price=7)),
    }
    sources = []
    for name, body in files.items():
        path = f'postTrade/{name}/{name}-{DAY}.tar.gz'
        digest = hashlib.sha256(body).hexdigest() if name != 'xetra' else '0' * 64
        sources.append(dict(source=name, files=[dict(date=str(DAY), file=path, sha256=digest, bytes=len(body))]))

    def get(req):
        assert req.url.host == 'fileservice.sparcero.com'
        requests.append(req.url.path)
        if req.url.path == '/index.json':
            return httpx.Response(200, json=dict(sources=sources))
        return httpx.Response(200, content=files[req.url.path.split('/')[2]])

    transport = httpx.MockTransport(get)
    for _ in range(2):
        prices = daily_prices({TLG, SMW, A1OS}, today=TODAY, transport=transport)
        assert prices[TLG].venue == 'Hamburg' and prices[TLG].indicative
        assert prices[A1OS].price == 45 and prices[TLG].price == 15
        assert prices[SMW].venue == 'Frankfurt' and prices[SMW].price == 7
    assert sum('boersenAg' in path for path in requests) == 1
    assert not daily_prices({TLG}, today=date(2027, 1, 8), transport=transport)
    assert not daily_prices({TLG}, today=DAY, transport=transport)
