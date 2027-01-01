"""Approved direct feeds. A security can use an issuer-owned document host alongside its index."""
import re
from urllib.parse import unquote, urlsplit

# Only these index pages can seed new documents. Security references are attribution links, never crawled.
FEEDS = {
    'www.aumann.com': dict(
        company='Aumann AG', isin='DE000A2DAM03', ticker='AAG',
        security='https://www.aumann.com/investor-relations/die-aktie',
        indexes=['/investor-relations/aktienrueckkauf']),
    'solarparken.com': dict(
        company='7C Solarparken AG', isin='DE000A11QW68', ticker='HRPK',
        security='https://solarparken.com/aktie.php', indexes=['/aktie.php']),
    'www.datron.de': dict(
        company='DATRON AG', isin='DE000A0V9LA7', ticker='DAR',
        security='https://live.deutsche-boerse.com/equity/datron-ag', indexes=['/de/investor-relations']),
    'www.mbb.com': dict(
        company='MBB SE', isin='DE000A0ETBQ4', ticker='MBB',
        security='https://www.mbb.com/ir/aktie.html', indexes=['/ir/aktie/aktienrueckkauf.html', '/ir/news.html']),
    'www.all-for-one.com': dict(
        company='All for One Group SE', isin='DE0005110001', ticker='A1OS',
        security='https://live.deutsche-boerse.com/aktie/all-for-one-group-se?lang=en',
        indexes=['/de/company/investoren/aktie/aktienruckkaufprogramme/'],
        documents='cdn.all-for-one.com', prefix='/corporate-media/company/investor_relations/'),
    'investors.medios.group': dict(
        company='Medios AG', isin='DE000A1MMCC8', ticker='ILM1',
        security='https://investors.medios.group/aktie', indexes=['/aktie/aktienrueckkauf']),
    'www.smw-ag.de': dict(
        company='SM Wirtschaftsberatungs Aktiengesellschaft', isin='DE000A1RFMZ1', ticker='SMW',
        security='https://www.smw-ag.de/investor-relations/', indexes=['/investor-relations/corporate-news/']),
    'www.clere.de': dict(
        company='Clere AG', isin='DE000A3H2309', ticker=None,
        security='https://www.clere.de/clere-aktie/', indexes=['/clere-aktie/']),
}
HOSTS = {**FEEDS, **{f['documents']: f for f in FEEDS.values() if 'documents' in f}}
YEAR_PAGE = re.compile(r'/aktienrueckkauf20[2-9]\d/')
NOTICE = re.compile(
    r'angebotsunterlage|angebot.zum.aktienr(?:ü|ue|u)ckkauf|r(?:ü|ue|u)ckkaufs?angebot|'
    r'erwerbsangebot der|beendigung.aktienrueckkauf|finale.meldung.aktienrückkauf|'
    r'änderung der angebotsunterlage|share (?:repurchase|buyback) offer', re.I)


def feed_link(url, link, label):
    """Only follow issuer documents, plus CLERE's yearly tender directories."""
    origin, target = urlsplit(url), urlsplit(link)
    feed = FEEDS.get(origin.hostname)
    if not feed or HOSTS.get(target.hostname) is not feed:
        return False
    if origin.path not in feed['indexes'] and not YEAR_PAGE.fullmatch(origin.path):
        return False
    if origin.hostname == 'www.clere.de' and YEAR_PAGE.fullmatch(target.path):
        return True
    filename = unquote(target.path).rstrip('/').split('/')[-1]
    if origin.hostname != 'www.smw-ag.de' and not filename.lower().endswith('.pdf'):
        return False
    # Some archive filenames begin with YYMMDD instead of a four digit year.
    if re.match(r'1\d[01]\d[0-3]\d[-_]', filename) or re.search(r'20[01]\d[-_]', filename[:5]):
        return False
    return bool(NOTICE.search(filename + ' ' + label))
