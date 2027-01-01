"""Public issuer tenders. Date-times represent real instants, including 24:00 cutoffs."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Money = Annotated[Decimal, Field(gt=0, max_digits=26, decimal_places=8)]
Count = Annotated[int, Field(strict=True, ge=0, le=9_000_000_000_000_000)]


def valid_isin(value):
    digits = ''.join(str(int(c, 36)) for c in value)
    return sum(sum(divmod(int(d) * (1 + i % 2), 10)) for i, d in enumerate(reversed(digits))) % 10 == 0


class Offer(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)
    isin: str = Field(pattern=r'^[A-Z]{2}[A-Z0-9]{9}[0-9]$')
    offer_ref: str = Field(pattern=r'^[a-zA-Z0-9_.-]{1,60}$')
    company: str = Field(min_length=2, max_length=160)
    country: str = Field(default='DE', pattern='^[A-Z]{2}$')
    zone: str = 'Europe/Berlin'
    currency: Literal['EUR', 'GBP', 'USD', 'CHF', 'SEK', 'DKK', 'NOK', 'PLN'] = 'EUR'
    exchange: str | None = Field(default=None, max_length=60)
    ticker: str | None = Field(default=None, pattern=r'^[A-Z0-9][A-Z0-9.-]{0,13}$')
    kind: Literal['fixed', 'auction'] = 'fixed'
    price: Money | None = None
    high: Money | None = None
    final_price: Money | None = None
    announced: date | None = None
    record_date: date | None = None
    opens_on: date | None = None
    opens: AwareDatetime | None = None
    closes: AwareDatetime | None = None
    shares: Count | None = None
    amount: Money | None = None
    tendered: Count | None = None
    accepted: Count | None = None
    reported_ratio: Decimal | None = Field(default=None, ge=0, le=100)
    result: bool = False
    cancelled: bool = False

    @model_validator(mode='after')
    def validate_dates(self):
        try:
            tz = ZoneInfo(self.zone)
        except ZoneInfoNotFoundError as e:
            raise ValueError('Unknown time zone') from e
        if not valid_isin(self.isin):
            raise ValueError('Invalid ISIN check digit')
        if not (self.announced or self.opens or self.closes):
            raise ValueError('Provide an announcement date or tender window')
        if self.opens and self.closes and self.opens >= self.closes:
            raise ValueError('Opening must precede closing')
        if self.opens_on and (self.opens or not self.closes or self.opens_on > self.closes.astimezone(tz).date()
                              or (self.announced and self.announced > self.opens_on)):
            raise ValueError('Invalid calendar opening')
        start = self.opens or self.closes
        if start and self.announced and self.announced > start.astimezone(tz).date():
            raise ValueError('Invalid announcement date')
        if self.record_date and self.closes and self.record_date > self.closes.astimezone(tz).date():
            raise ValueError('Record date after deadline')
        return self

    @model_validator(mode='after')
    def validate_terms(self):
        if self.high and (self.kind != 'auction' or not self.price or self.high < self.price):
            raise ValueError('Invalid price range')
        if self.final_price and self.price and not self.price <= self.final_price <= (self.high or self.price):
            raise ValueError('Settlement outside price range')
        if self.shares == 0 or (self.accepted is not None and any(
                n is not None and self.accepted > n for n in (self.shares, self.tendered))):
            raise ValueError('Inconsistent share quantities')
        if self.cancelled and self.result:
            raise ValueError('Cancelled offers cannot be completed')
        if not self.result and any(v is not None for v in (self.reported_ratio, self.accepted, self.final_price)):
            raise ValueError('Final values require published results')
        if self.reported_ratio is not None and self.tendered and self.accepted is not None:
            if abs(self.reported_ratio - Decimal(100) * self.accepted / self.tendered) > Decimal('0.05'):
                raise ValueError('Conflicting aggregate acceptance ratios')
        return self


def events(old, new):
    if not old and not new['cancelled'] and not new['result']:
        yield 'announced'
    elif old:
        if any(old[k] != new[k] for k in ('price', 'high')):
            yield 'price_changed'
        if new['closes'] and old['closes'] and new['closes'] > old['closes']:
            yield 'extended'
        elif new['closes'] != old['closes']:
            yield 'deadline_changed'
        if any(old[k] != new[k] for k in ('shares', 'amount')):
            yield 'size_changed'
    if new['cancelled'] and not (old or {}).get('cancelled'):
        yield 'cancelled'
    if new['result']:
        yield from result_events(old, new)


def result_events(old, new):
    if not (old or {}).get('result'):
        yield 'results'
    if any((old or {}).get(k) != new[k] for k in ('accepted', 'tendered', 'reported_ratio')):
        if new['reported_ratio'] is not None or (new['tendered'] and new['accepted'] is not None):
            yield 'acceptance'


def date_events(row, now=None):
    now = now or datetime.now(timezone.utc)
    if row['result'] or row['cancelled'] or (row['closes'] and row['closes'] <= now):
        return
    if row.get('opens_on') and row['opens_on'] <= now.astimezone(ZoneInfo(row['zone'])).date():
        yield 'opened', row['opens_on'].isoformat()
    if row['opens'] and row['opens'] <= now:
        yield 'opened', row['opens'].astimezone(timezone.utc).isoformat()
    if row['closes'] and row['closes'] - now <= timedelta(hours=48):
        yield 'closing_soon', row['closes'].astimezone(timezone.utc).isoformat()
