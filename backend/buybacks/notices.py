"""Read formal issuer documents. Keep matching evidence separate from published offer fields."""
from decimal import Decimal
import re

from .extract import DATE, EXCLUDE, day, instant, parse

COUNT = r'(?<![\d.,])(\d{1,3}(?:\.\d{3})+|\d+)(?![\d.,]\d)'
WEEKDAY = r'(?:(?:Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag), (?:den )?)?'
WINDOW = re.compile(
    r'Annahmefrist(?::| läuft) (?:vom )?' + WEEKDAY + '(' + DATE + ')'
    r'(?:,? (\d\d?):(\d\d) Uhr(?: \(ME[S]?Z\))?)? bis (?:einschließlich |zum )?' + WEEKDAY +
    '(' + DATE + r'),? (?:um )?(\d\d?):(\d\d) Uhr', re.I)
PRICE = re.compile(r'(?:Geldbetrags von|in Höhe von|zu einem Preis von) (EUR \d+,\d{2,6}|\d+,\d{2,6} (?:Euro|EUR|€))'
                   r' je (?:auf den Namen lautender )?(?:[\w-]+-)?(?:Stück|Stamm)?aktie\b', re.I)
RESULT = re.compile(r'Ergebnis des .{0,55}Aktienrückkaufangebots|Schlussmeldung zum Aktienrückkaufangebot|'
                    r'Beendigung Aktienrückkauf|schließt öffentliches Aktienrückkaufangebot erfolgreich ab|'
                    r'vollständig zurückgekauft werden', re.I)


def integer(value):
    return int(value.replace('.', ''))


def unique(pattern, text):
    hits = set(re.findall(pattern, text, re.I))
    if len(hits) > 1:
        raise ValueError('Conflicting facts')
    return next(iter(hits), None)


def terms(text, company):
    header = text[:1600]
    window = unique(WINDOW.pattern, header)
    if not window:
        return {}
    if not re.search(r'(?:Aktienrückkauf|Aktienerwerbs|Erwerbs)angebot der ' + re.escape(company) + r'\b',
                     header, re.I):
        raise ValueError('Unconfirmed issuer')
    if not re.search(r'an ihre Aktionäre|ihren Aktionären', header, re.I):
        raise ValueError('Not an issuer tender')
    if re.search(r'Preisspanne|mindestens EUR|höchstens EUR|Auktion|Dutch auction', header, re.I):
        raise ValueError('Unverified auction')
    start, hour, minute, end, eh, em = window
    out = {'closes': instant(end, eh, em)}
    if hour:
        out['opens'] = instant(start, hour, minute)
    else:
        explicit = unique(r'Annahme des Rückkaufangebots beginnt am ' + re.escape(start) +
                          r', (\d\d?):(\d\d) Uhr', text)
        if explicit:
            out['opens'] = instant(start, *explicit)
        else:
            out['opens_on'] = day(start).date().isoformat()
    price = unique(PRICE.pattern, header)
    if not price:
        raise ValueError('Missing EUR consideration')
    out.update(kind='fixed', price=re.search(r'\d+,\d+', price)[0].replace(',', '.'))
    return out


def amendment(lead):
    change = re.search(r'Angebotspreis von ursprünglich EUR (\d+,\d+) je [\w-]+ auf EUR (\d+,\d+) '
                       r'je [\w-]+ erhöht\. Die weiteren Bedingungen des Angebots bleiben unverändert\. '
                       r'[^,]{1,60}, (' + DATE + ')', lead, re.I)
    if not change:
        raise ValueError('Incomplete amendment')
    return dict(price=change[2].replace(',', '.'), _previous_price=change[1].replace(',', '.'),
                _dated=day(change[3]).date().isoformat())


def results(lead):
    out = dict(result=True)
    closing = unique(r'(?:bis zum |Annahmefrist (?:endete )?am |und endete am |bis )(' + DATE +
                     r')(?= befristeten| endete| wurden|[,.]| \d\d?:)', lead)
    if closing:
        out['_closed_on'] = day(closing).date().isoformat()
    dated = re.search(r', (' + DATE + r') [–-] Im Rahmen', lead, re.I)
    if dated:
        out['_dated'] = day(dated[1]).date().isoformat()
    submitted = unique(COUNT + r' (?:auf den Namen lautende )?(?:Stück)?Aktien '
                       r'(?:(?:der [\w .-]{1,55}|zum Rückkauf|zu je [\d,]+ €) )?'
                       r'(?:angedient\b|zum Preis von [\d,]+ Euro angeboten)', lead)
    accepted = unique(r'(?:hat die Gesellschaft |insgesamt |endgültige Rückkaufvolumen beläuft sich auf )' +
                      COUNT + r' (?:Stück)?Aktien'
                      r'(?: zurückgekauft| zurück erworben| erworben|\. Bei einem Angebotspreis)', lead)
    if submitted:
        out['tendered'] = integer(submitted)
        if re.search(r'sämtliche fristgerecht eingereichten Aktien werden übernommen|'
                     r'Aktien angedient, welche '
                     r'zum Preis von [\d,]+ € pro Aktie vollständig zurückgekauft werden', lead, re.I):
            out['accepted'] = out['tendered']
    if accepted:
        out['accepted'] = integer(accepted)
    # A priority allotment can make the percentage for the remainder materially different.
    ratio = unique(r'endgültige Annahmequote beträgt (?:somit )?(?:rd\. )?([\d,]+)\s*%', lead)
    if ratio:
        out['reported_ratio'] = ratio.replace(',', '.')
    increase = re.search(r'zurückgekauft werden sollen, von ' + COUNT + ' auf ' + COUNT +
                         r' \(.{1,60}?\) zu erhöhen', lead)
    if increase:
        out.update(_previous_shares=integer(increase[1]), shares=integer(increase[2]))
    price = unique(r'(?:zum Preis von|Kaufpreis von|zu je) (\d+,\d+) (?:€|Euro|EUR)', lead)
    if price:
        out['price'] = price.replace(',', '.')
    return out


def notice(raw, issuer):
    text = ' '.join(raw.replace('\xad', '').split())[:120000]
    lead = text[:3500]
    if EXCLUDE.search(lead[:500]):
        return {}
    base = parse(text)
    if base.get('review') or base.get('cancelled'):
        return base
    if not re.search(r'Aktienrückkaufs?angebot|Aktienerwerbsangebot|Erwerb eigener Aktien', lead, re.I):
        return {}
    name = issuer['company']
    return identified(text, lead, name, issuer['isin'], base)


def identified(text, lead, name, isin, base):
    if not re.search(r'(?<!\w)' + re.escape(name) + r'\b', lead, re.I):
        raise ValueError('Wrong issuer')
    security = re.search(r'ISIN\s*:?\s*([A-Z]{2})\s*([A-Z0-9]{9}\d)\b', lead, re.I)
    if security and ''.join(security.groups()).upper() != isin:
        raise ValueError('Wrong security')
    out = {'company': name}
    if security:
        out['isin'] = isin
    cap = unique(r'bis zu ' + COUNT + r' (?:auf den (?:Namen|Inhaber) lautende[nr]? '
                 r'(?:nennbetragsloser )?|eigene[nr]? )?(?:Stück)?Aktien\b', lead)
    if cap:
        out['shares'] = integer(cap)
    return details(text, lead, name, base, out)


def details(text, lead, name, base, out):
    if RESULT.search(lead):
        out.update(results(lead))
        for key in ('price', 'closes'):
            if key in base:
                if key == 'price' and key in out and Decimal(out[key]) != Decimal(base[key]):
                    raise ValueError('Conflicting prices')
                out.setdefault(key, base[key])
    elif 'Änderung des Angebotspreises' in lead:
        out.update(amendment(lead))
    else:
        fields = terms(text, name)
        if not fields:
            if 'Annahmefrist:' in lead and 'Angebotsunterlage' in lead:
                return {'review': 'Check incomplete tender window'}
            # Preliminary announcements and expiry reminders do not supersede formal terms.
            if re.search(r'Änderung|Erhöhung|verlängert|aufgehoben', lead[:450], re.I):
                return {'review': 'Check modified terms'}
            return {}
        out.update(fields)
    return out
