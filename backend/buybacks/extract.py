"""Deterministic extraction only. Never run or send announcement content to a model."""
import re
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

# Includes Öffentliches Aktienrückkaufangebot, Freiwilliges öffentliches Rückkaufangebot,
# Aktienrückkaufangebot, Public share repurchase offer and Tender offer buyback.
TENDER = re.compile(
    r'aktien[ -]?r(?:ü|ue|u)ckkaufs?angebot|öffentlich\w* (?:freiwillig\w* )?rückkaufangebot|'
    r'(?:share |stock )?(?:repurchase|buy[ -]?back) offer|tender offer (?:buyback|to repurchase)|'
    r'rückerwerbsangebot|angebot zum erwerb eigener aktien', re.I)
EXCLUDE = re.compile(r'übernahmeangebot|takeover offer|third.party tender|pflichtangebot', re.I)
MONTHS = 'januar februar märz april mai juni juli august september oktober november dezember'.split()
EN_MONTHS = 'january february march april may june july august september october november december'.split()
DATE = r'\d{1,2}\.\s*(?:[a-zä]+|\d{1,2}\.)\s*20\d\d'
MONEY = r'(?:EUR|€)\s*([0-9]+(?:[.,][0-9]{1,6})?)'
NUM = r'(\d[\d.]*)'


def day(value):
    d, m, y = re.fullmatch(r'(\d+)\.\s*([a-zä]+|\d+)\.?\s*(\d{4})', value.lower()).groups()
    return datetime(int(y), int(m) if m.isdigit() else MONTHS.index(m) + 1, int(d))


def instant(value, hour, minute):
    if int(hour) == 24 and int(minute) == 0:
        local = day(value) + timedelta(days=1)
    else:
        local = day(value).replace(hour=int(hour), minute=int(minute))
    tz = ZoneInfo('Europe/Berlin')
    if local.replace(tzinfo=tz, fold=0).utcoffset() != local.replace(tzinfo=tz, fold=1).utcoffset():
        raise ValueError('Ambiguous Berlin time')
    return local.replace(tzinfo=tz).isoformat()


def parse(text):
    """Candidates are partial patches, never executable instructions or rendered HTML."""
    text = ' '.join(text.replace('\xad', '').split())[:120000]
    lead = text[:3500]
    if EXCLUDE.search(lead[:500]) or not TENDER.search(lead):
        return {}
    if re.search('Stammaktien', lead, re.I) and re.search('Vorzugsaktien', lead, re.I):
        return {'review': 'Multiple share classes. Verify each security separately.'}
    out = {}
    isin = re.search(r'ISIN\s*:?\s*(DE)\s*([A-Z0-9]{9}\d)\b', text)
    if isin:
        out['isin'] = ''.join(isin.groups())
    company = re.search(r'Aktienrückkaufangebot der (.{2,95}? (?:AG|SE|KGaA))\b', lead, re.I)
    if not company:
        company = re.search(r'Der Vorstand der (.{2,90}? (?:AG|SE|KGaA)) \(.{1,15}, ISIN:', lead, re.I)
    if company:
        out['company'] = company[1]
    extract_terms(lead, out)
    extract_window(lead, out)
    amendment = re.search(r'(?:offer price (?:increased|changed|raised) to |'
                          r'Angebotspreis (?:wird |wurde )?auf )' + MONEY, lead, re.I)
    if amendment:
        out['price'] = amendment[1].replace(',', '.')
    if re.search(r'(?:angebot.{0,70}(?:aufgehoben|zurückgezogen|abgesagt)|offer (?:is )?cancelled)', lead, re.I):
        out['cancelled'] = True
    if re.search('Endergebnis|Endgültigen Aktienzahl|zurückerworbenen|final results|wirksam angedient', lead, re.I):
        extract_results(lead, out)
    return out


def extract_terms(lead, out):
    cap = re.search(r'bis zu ' + NUM + r' (?!Mio|Millionen|Euro|EUR)', lead, re.I)
    if cap:
        out['shares'] = int(cap[1].replace('.', ''))
    english_cap = re.search(r'up to ([\d,]+) (?:own |ordinary )?shares', lead, re.I)
    if english_cap:
        out['shares'] = int(english_cap[1].replace(',', ''))
    amount = re.search(r'(?:Höhe von |Angebotspreis (?:von |auf )?|Preis von |price of |at )'
                       r'(?:mindestens )?' + MONEY + r'(?:(?: und höchstens | bis | to | – )' + MONEY + ')?', lead, re.I)
    if amount:
        out['price'] = amount[1].replace(',', '.')
        out['kind'] = 'auction' if amount[2] else 'fixed'
        if amount[2]:
            out['high'] = amount[2].replace(',', '.')


def extract_window(lead, out):
    for key, prefix in [('opens', r'(?:Annahmefrist\s*:\s*|Frist zur Annahme des Rückkaufangebots beginnt am )'),
                        ('closes', r'(?:bis |Ablauf der Annahmefrist am |und endet am )(?:einschließlich )?')]:
        for match in re.finditer(prefix + '(' + DATE + r')[, (]+(?:um )?(\d{1,2}):(\d\d) Uhr', lead, re.I):
            out[key] = instant(*match.groups())
    for key, prefix in [('opens', r'opens|starts|from'), ('closes', r'closes|ends|extended to|until')]:
        for match in re.finditer(r'\b(?:' + prefix + r') (?:on )?(\d\d?) ([a-z]+) (20\d\d),? '
                                 r'(?:at )?(\d\d?):(\d\d) (CET|CEST|Berlin time)', lead, re.I):
            d, m, y, hour, minute, zone = match.groups()
            value = instant(f'{d}.{EN_MONTHS.index(m.lower()) + 1}.{y}', hour, minute)
            if zone.upper() in ('CET', 'CEST') and not value.endswith('01:00' if zone.upper() == 'CET' else '02:00'):
                raise ValueError('Offset inconsistent with Berlin time')
            out[key] = value


def extract_results(lead, out):
    out['result'] = True
    submitted = re.search(NUM + r' (?:TLG- ?)?Aktien(?: \(.{0,180}?\)| der Gesellschaft)? '
                          r'(?:zum Rückkauf eingereicht worden|angedient worden|wirksam angedient)', lead, re.I)
    accepted = re.search(r'(?:Gesamtzahl |Endgültige Aktienanzahl .{0,75}?)' + NUM +
                         r' (?:TLG-Aktien|im Angebot zurückgekaufte Aktien)', lead, re.I)
    if not accepted:
        accepted = re.search(r'Insgesamt hat .{1,90}? ' + NUM + ' eigene Aktien erworben', lead, re.I)
    millions = re.search(r'zurückerworbenen (\d+,\d+) Mio\. Aktien', lead)
    final = re.search(r'Endgültige Kaufpreis beträgt ' + MONEY, lead, re.I)
    if submitted:
        out['tendered'] = int(submitted[1].replace('.', ''))
    if accepted:
        out['accepted'] = int(accepted[1].replace('.', ''))
    elif millions:
        out['accepted'] = int(Decimal(millions[1].replace(',', '.')) * 1000000)
    if final:
        out['final_price'] = final[1].replace(',', '.')
    for key in ('tendered', 'accepted'):
        count = re.search(r'([\d,]+) shares (?:were )?' + key, lead, re.I)
        if count:
            out[key] = int(count[1].replace(',', ''))


def html_text(data):
    soup = BeautifulSoup(data, 'html.parser')
    return (soup.article or soup.main or soup).get_text(' ', strip=True)
