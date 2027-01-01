import { authedFetch } from '../supabase'

export const statuses = {
  open: 'Open', upcoming: 'Upcoming', closed: 'Awaiting results', completed: 'Completed', cancelled: 'Cancelled',
}
export const events: Record<string, string> = {
  announced: 'New tender', opened: 'Tender opened', closing_soon: 'Closes within 48 hours',
  extended: 'Deadline extended', deadline_changed: 'Deadline changed', price_changed: 'Price changed',
  size_changed: 'Offer size changed', cancelled: 'Offer cancelled', acceptance: 'Acceptance published',
  results: 'Final results published',
}
type Amount = number | null
export type Offer = {
  id: number, company: string, ticker: string | null, isin: string, offer_ref: string,
  exchange: string | null, currency: string, country: string, zone: string,
  kind: 'auction' | 'fixed', status: keyof typeof statuses,
  price: Amount, high: Amount, final_price: Amount, market: Amount, premium: Amount, premium_high: Amount,
  announced: string | null, opens: string | null, opens_on?: string | null, closes: string | null, record_date: string | null,
  tendered: Amount, accepted: Amount, shares: Amount, amount: Amount, amount_basis?: string,
  reported_ratio: Amount, ratio: Amount, verified: string, source: string,
  quote_venue: string | null, indicative: boolean | null, quote_feed: 'daily' | 'intraday' | null,
  as_of: string | null, quote_checked: string | null, provider: string | null,
  version: number, provenance: Record<string, string>,
}
export type Discovery = {
  instruments: number, issuers: number, german_isins: number, directory: string | null,
  original: string | null, translation: string | null, articles: number | null, reports: number,
  listings: {isin: string, lei: string, company: string, venues: string[]}[],
  news: {url: string, company: string, seen: string, event: 'report' | 'results' | 'change'}[],
}
export type Listing = {
  discovery?: Discovery,
  total: number, items: Offer[], admin: boolean, last_success: string | null,
  latest: {outcome: string, started: string, finished: string | null} | null,
  alerts: {id: number, company: string, event: string, isin: string, created: string}[],
}
export type Version = {
  version: number, snapshot: Record<string, unknown>, changed: string[], created: string, url: string,
}
export const qty = (n: Amount) => n == null ? '—' : Number(n).toLocaleString('en-GB')
export function money(value: Amount, currency: string, compact = false) {
  return value == null ? '—' : Number(value).toLocaleString('en-GB', {
    style: 'currency', currency, maximumFractionDigits: compact ? 2 : 4, notation: compact ? 'compact' : 'standard',
  })
}
export const percent = (n: Amount) => n == null ? '—' : Number(n).toFixed(2) + '%'
export function stamp(value: string | null, zone = 'Europe/Berlin', time = true) {
  if (!value) return '—'
  const dateOnly = value.length === 10
  return new Date(value).toLocaleString('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: dateOnly ? 'UTC' : zone,
    ...(!dateOnly && time ? { hour: '2-digit', minute: '2-digit', timeZoneName: 'short' } as const : {}),
  })
}
export function tender(o: Offer) {
  return money(o.price, o.currency) + (o.high ? ' – ' + money(o.high, o.currency) : '')
}
export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await authedFetch('/api/buybacks' + path, init)
  if (!res.ok) {
    const detail = await res.json().then(data => data.detail).catch(() => null)
    if (Array.isArray(detail)) throw new Error(detail.map(x => x.loc.slice(1).join(' ') + ' ' + x.msg).join('. '))
    throw new Error(typeof detail === 'string' ? detail : 'Could not load buyback data. Please retry.')
  }
  return res.json()
}
export async function download(params: string) {
  const res = await authedFetch('/api/buybacks?' + params + '&export=true')
  if (!res.ok) throw new Error('Export failed. Try a narrower filter.')
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await res.blob())
  link.download = 'bourse-buybacks.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 5000)
}

export function estimate(shares: number, cost: number, tenderPrice: number, ratio: number, exit: number, fees: number) {
  if (![shares, cost, tenderPrice, ratio, exit, fees].every(Number.isFinite) ||
      !Number.isSafeInteger(shares) || shares < 1 || cost <= 0 || tenderPrice <= 0 ||
      ratio < 0 || ratio > 100 || exit < 0 || fees < 0) return null
  const accepted = shares * (ratio / 100)
  const remaining = shares - accepted
  const invested = shares * cost + fees
  const proceeds = accepted * tenderPrice + remaining * exit
  const profit = proceeds - invested
  const roi = profit / invested * 100
  const breakEven = remaining ? (invested - accepted * tenderPrice) / remaining : null
  if (![profit, roi, breakEven ?? 0].every(Number.isFinite)) return null
  return { accepted, profit, roi, breakEven, maxCost: (proceeds - fees) / shares }
}
