"""Public issuer IR only. No unlicensed aggregators, cookies, logins or arbitrary URLs."""
import hashlib
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from .notices import notice
from .issuers import HOSTS, YEAR_PAGE, feed_link
from .extract import EXCLUDE, TENDER, html_text, parse

ARCHIVE = json.loads(Path(__file__).with_name('archive.json').read_text())
ROOTS = {
    'www.scherzer-ag.de': ['/ad-hoc-meldungen/', '/die-scherzer-aktie/'],
    'www.united-internet.de': ['/investor-relations/aktie/aktienrueckkauf/', '/investor-relations/publikationen/meldungen/'],
    'www.tlg.de': ['/investor-relations/aktienruckkauf'],
    'www.westag.de': ['/de/investor-relations/aktie/aktienrueckkauf/'],
    'www.brockhaus-technologies.com': ['/de/news/investoren-news/'],
    **{host: feed['indexes'] if host != feed.get('documents') else [] for host, feed in HOSTS.items()},
}
AGENT = 'BourseTenderTracker/1.0 (+https://stock-analysis-assistant.vercel.app/)'
INDEXES = ['https://' + host + path for host, paths in ROOTS.items() for path in paths]
TERMS = re.compile(r'aktienr(?:ü|ue|u)ckkaufs?angebot|r(?:ü|ue)ck(?:erwerbs|kauf)angebot|'
                   r'annahmefrist|share[- ](?:repurchase|buyback)[- ]offer|tender[- ]offer|'
                   r'angebotsunterlage|endergebnis|endgueltige.aktienzahl|schlussmeldung|'
                   r'andienung|repartierungsquote', re.I)


def safe(url):
    u = urlsplit(url)
    feed = HOSTS.get(u.netloc)
    if feed and u.netloc == feed.get('documents') and not u.path.startswith(feed['prefix']):
        return False
    return (len(url) <= 500 and u.scheme == 'https' and u.netloc in ROOTS and not u.query and not u.fragment
            and not re.search(r'(?:\.\.|\\|[\x00-\x1f]|/wp-admin/|/login|/typo3/)', unquote(u.path), re.I))


def discover(data, url):
    soup = BeautifulSoup(data, 'html.parser')
    links = []
    for a in soup.select('a[href]'):
        raw = a['href'].strip().split('#')[0]
        if not raw:
            continue
        try:
            link = str(httpx.URL(urljoin(url, raw)))
            if not safe(link) or link == url:
                continue
        except (ValueError, httpx.InvalidURL):
            continue
        if relevant_link(url, link, a.get_text(' ', strip=True)):
            links.append(link)
    return list(dict.fromkeys(links))[:40]


def relevant_link(url, link, title):
    label = unquote(link) + ' ' + title
    if re.search(r'(?<!\d)20[01]\d(?!\d)', label) or EXCLUDE.search(label):
        return False
    if urlsplit(url).netloc in HOSTS:
        return feed_link(url, link, title)
    return urlsplit(link).netloc == urlsplit(url).netloc and (TERMS.search(label) or TENDER.search(label))


class Blocked(Exception):
    pass


def retry_delay(value):
    if value.isdecimal() and len(value) < 10:
        return max(3600, int(value))
    try:
        return max(3600, int(parsedate_to_datetime(value).timestamp() - time.time()) + 1)
    except (ValueError, TypeError, OverflowError):
        return 86400


class Fetcher:
    def __init__(self, client, sleep=time.sleep):
        self.client = client
        self.sleep = sleep
        self.rules = {}
        self.last = {}
        self.blocked = {}

    def request(self, url, headers, delay):
        host = urlsplit(url).netloc
        for attempt in range(3):
            wait = self.last.get(host, 0) + delay - time.monotonic()
            if wait > 0:
                self.sleep(wait)
            self.last[host] = time.monotonic()
            try:
                with self.client.stream('GET', url, headers=headers) as res:
                    if res.status_code == 429 or (res.status_code == 503 and 'retry-after' in res.headers):
                        value = res.headers.get('retry-after', '')
                        # Defer the whole origin, including future scheduled runs.
                        self.blocked[host] = retry_delay(value)
                        raise Blocked('Rate limited')
                    if res.status_code >= 500:
                        res.raise_for_status()
                    body = bytearray()
                    for block in res.iter_bytes(65536):
                        body.extend(block)
                        if len(body) > 5 << 20:
                            raise ValueError('Source exceeds 5 MiB')
                    return res, bytes(body)
            except (httpx.TransportError, httpx.HTTPStatusError):
                if attempt == 2:
                    raise
                self.sleep(2 ** attempt)

    def policy(self, host):
        if host not in self.rules:
            res, body = self.request('https://' + host + '/robots.txt', {}, 2)
            if res.status_code not in (200, 404):
                self.blocked[host] = 3600
                raise Blocked('Robots unavailable')
            rules = RobotFileParser()
            rules.parse(body.decode(errors='replace').splitlines() if res.status_code == 200 else [])
            self.rules[host] = rules
        rules = self.rules[host]
        delay = max(2, rules.crawl_delay(AGENT) or 0)
        rate = rules.request_rate(AGENT)
        if rate:
            delay = max(delay, rate.seconds / max(1, rate.requests))
        if delay > 30:
            raise Blocked('Manual source schedule needed')
        return rules, delay

    def get(self, url, cache):
        if not safe(url):
            raise Blocked('Outside approved sources')
        host = urlsplit(url).netloc
        if host in self.blocked:
            raise Blocked('Deferred origin')
        rules, delay = self.policy(host)
        headers = {k: v for k, v in [('If-None-Match', cache.get('etag')),
                                     ('If-Modified-Since', cache.get('modified'))] if v}
        for _ in range(4):
            if not safe(url) or urlsplit(url).netloc != host or not rules.can_fetch(AGENT, url):
                raise Blocked('Robots or redirect policy')
            res, data = self.request(url, headers, delay)
            if res.status_code == 304 and cache.get('digest'):
                return cache
            if res.is_redirect:
                url = str(httpx.URL(urljoin(url, res.headers['location'])))
                continue
            res.raise_for_status()
            if not data:
                raise ValueError('Empty document')
            return decode(url, data, res.headers, cache)
        raise Blocked('Redirect limit')


def pdf_text(body):
    raw = subprocess.run([sys.executable, '-I', str(Path(__file__).with_name('pdf_text.py'))],
                         input=body, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         env={'LANG': 'en_US.UTF-8'}, timeout=12, check=True).stdout.decode()
    if not raw.strip():
        raise ValueError('No readable PDF text')
    return raw


def decode(url, body, headers, cache):
    digest = hashlib.sha256(body).hexdigest()
    result = dict(digest=digest, etag=headers.get('etag'), modified=headers.get('last-modified'),
                  links=[], extracted={})
    if digest == cache.get('digest'):
        return {**result, 'links': cache['links'], 'extracted': cache['extracted']}
    if body.startswith(b'%PDF'):
        raw = pdf_text(body)
    else:
        if url.lower().endswith('.pdf') or 'html' not in headers.get('content-type', ''):
            raise ValueError('Unexpected document type')
        result['links'] = discover(body, url)
        raw = html_text(body)
        if (url in INDEXES and 'westag.de/' not in url) or YEAR_PAGE.fullmatch(urlsplit(url).path):
            return result
    # Incomplete and multi-offer announcements are always drafts.
    try:
        issuer = HOSTS.get(urlsplit(url).netloc)
        proposal = notice(raw, issuer) if issuer else parse(raw)
    except (ValueError, OverflowError):
        proposal = {'review': 'Check ambiguous dates or quantities against the original.'}
    if proposal.get('closes', '9999') < '2020':
        return result
    if not body.startswith(b'%PDF'):
        # Ignore dynamic markup, while still detecting changes to unparsed terms.
        result['digest'] = hashlib.sha256(' '.join(raw.split()).encode()).hexdigest()
    if proposal or (not issuer and TENDER.search(raw[:3500]) and not EXCLUDE.search(raw[:500])):
        result['extracted'] = proposal or {'review': 'Check issuer and offer details'}
    return result
