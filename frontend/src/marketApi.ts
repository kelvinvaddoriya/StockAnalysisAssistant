import { authedFetch } from './supabase'

export type ChartRange = '1d' | '1w' | '1m' | '3m' | '6m' | '1y' | '5y'

export interface SearchResult {
  symbol: string
  name: string
  exchange: string
  quoteType: string
  sector: string
}

export interface StockOverview {
  quoteSource?: string
  quoteTime?: string | null
  quoteDate?: string | null
  symbol: string
  name: string
  exchange: string
  currency: string
  sector: string
  industry: string
  website: string
  summary: string
  employees: number | null
  price: number
  previousClose: number | null
  change: number | null
  changePercent: number | null
  open: number | null
  dayLow: number | null
  dayHigh: number | null
  volume: number | null
  avgVolume: number | null
  fiftyTwoWeekLow: number | null
  fiftyTwoWeekHigh: number | null
  marketCap: number | null
  enterpriseValue: number | null
  trailingPE: number | null
  forwardPE: number | null
  pegRatio: number | null
  priceToBook: number | null
  priceToSales: number | null
  evToEbitda: number | null
  evToRevenue: number | null
  beta: number | null
  profitMargins: number | null
  operatingMargins: number | null
  grossMargins: number | null
  returnOnEquity: number | null
  returnOnAssets: number | null
  revenueGrowth: number | null
  earningsGrowth: number | null
  totalRevenue: number | null
  ebitda: number | null
  totalCash: number | null
  totalDebt: number | null
  debtToEquity: number | null
  currentRatio: number | null
  freeCashflow: number | null
  operatingCashflow: number | null
  sharesOutstanding: number | null
  dividendRate: number | null
  dividendYield: number | null
  payoutRatio: number | null
  exDividendDate: string | null
  targetLowPrice: number | null
  targetMeanPrice: number | null
  nasdaqOneYearTarget?: number | null
  targetMedianPrice: number | null
  targetHighPrice: number | null
  recommendationKey: string
  recommendationMean: number | null
  numberOfAnalystOpinions: number | null
}

export interface ChartPoint {
  date: string
  close: number
  open: number | null
  high: number | null
  low: number | null
  volume: number | null
}

export interface FinancialTable {
  periods: string[]
  rows: { label: string; values: (number | null)[] }[]
}

export interface FinancialsResponse {
  ticker: string
  period: 'annual' | 'quarterly'
  income: FinancialTable
  balance: FinancialTable
  cashflow: FinancialTable
}

export interface ForecastResponse {
  ticker: string
  priceTargets: Record<string, number | null>
  recommendations: Record<string, string | number | null>[]
  earningsEstimate: Record<string, string | number | null>[]
  revenueEstimate: Record<string, string | number | null>[]
  earningsHistory: Record<string, string | number | null>[]
  nextEarningsDate: string | null
}

export interface DividendsResponse {
  ticker: string
  dividendRate: number | null
  dividendYield: number | null
  payoutRatio: number | null
  exDividendDate: string | null
  history: { date: string; amount: number }[]
}

export interface NewsItem {
  title?: string
  summary?: string
  pubDate?: string
  provider?: string
  url?: string
}

export interface ScreenerRow {
  symbol: string
  name: string
  price: number | null
  change: number | null
  changePercent: number | null
  marketCap: number | null
  trailingPE: number | null
  volume: number | null
  sector: string
  fiftyTwoWeekChange: number | null
}

export interface ComparePoint {
  date: string
  close: number
  pct: number
}

export interface CompareResponse {
  tickers: string[]
  range: ChartRange
  overviews: Record<string, StockOverview | null>
  series: Record<string, ComparePoint[]>
}

export interface WatchlistEntry {
  ticker: string
  notes: string
  created_at: string | null
  quote: StockOverview | null
}

export interface HistoricalStats {
  periodHigh: number
  periodLow: number
  periodAvg: number
  upDays: number
  downDays: number
  flatDays: number
  maxDailyGainPct: number | null
  maxDailyDropPct: number | null
  totalReturnPct: number | null
  avgTurnover: number | null
  totalTurnover: number | null
}

export interface HistoricalRow {
  date: string
  open: number | null
  high: number | null
  low: number | null
  close: number
  volume: number | null
  changePct: number | null
  turnover: number | null
}

export interface HistoricalStatsResponse {
  ticker: string
  range: ChartRange
  stats: HistoricalStats | null
  rows: HistoricalRow[]
}

export interface HoldersResponse {
  ticker: string
  majorHolders: Record<string, string | number | null>[]
  institutionalHolders: Record<string, string | number | null>[]
  insiderTransactions: Record<string, string | number | null>[]
  upgradesDowngrades: Record<string, string | number | null>[]
}

export interface SecFiling {
  date: string
  type: string
  title: string
  edgarUrl: string
}

export interface DiscoverStory {
  id: string
  title: string
  summary: string
  pubDate: string
  provider: string
  url: string
  tickers: string[]
  relatedQuestions: string[]
}

async function getJson<T>(url: string): Promise<T> {
  const res = await authedFetch(url)
  if (!res.ok) {
    const detail = await res.json().then(b => b?.detail).catch(() => null)
    throw new Error(detail || `Request failed (${res.status})`)
  }
  return res.json() as Promise<T>
}

export function searchTickers(q: string, limit = 8): Promise<SearchResult[]> {
  return getJson(`/api/market/search?q=${encodeURIComponent(q)}&limit=${limit}`)
}

export async function fetchMovers(preset = 'day_gainers', count = 25): Promise<ScreenerRow[]> {
  const data = await getJson<{ quotes: ScreenerRow[] }>(
    `/api/market/movers?preset=${encodeURIComponent(preset)}&count=${count}`,
  )
  return data.quotes
}

export async function fetchScreener(params: {
  sector?: string
  minCap?: number
  maxPe?: number
  minChange?: number
  count?: number
}): Promise<ScreenerRow[]> {
  const qs = new URLSearchParams()
  if (params.sector) qs.set('sector', params.sector)
  if (params.minCap !== undefined) qs.set('min_cap', String(params.minCap))
  if (params.maxPe !== undefined) qs.set('max_pe', String(params.maxPe))
  if (params.minChange !== undefined) qs.set('min_change', String(params.minChange))
  if (params.count !== undefined) qs.set('count', String(params.count))
  const data = await getJson<{ quotes: ScreenerRow[] }>(`/api/market/screener?${qs.toString()}`)
  return data.quotes
}

export function fetchStockOverview(ticker: string): Promise<StockOverview> {
  return getJson(`/api/stocks/${encodeURIComponent(ticker)}/overview`)
}

export async function fetchStockChart(ticker: string, range: ChartRange = '3m'): Promise<ChartPoint[]> {
  const data = await getJson<{ points: ChartPoint[] }>(
    `/api/stocks/${encodeURIComponent(ticker)}/chart?range=${encodeURIComponent(range)}`,
  )
  return data.points
}

export function fetchStockFinancials(
  ticker: string,
  period: 'annual' | 'quarterly' = 'annual',
): Promise<FinancialsResponse> {
  return getJson(`/api/stocks/${encodeURIComponent(ticker)}/financials?period=${period}`)
}

export function fetchStockForecast(ticker: string): Promise<ForecastResponse> {
  return getJson(`/api/stocks/${encodeURIComponent(ticker)}/forecast`)
}

export function fetchStockDividends(ticker: string): Promise<DividendsResponse> {
  return getJson(`/api/stocks/${encodeURIComponent(ticker)}/dividends`)
}

export async function fetchStockNews(ticker: string): Promise<NewsItem[]> {
  const data = await getJson<{ items: NewsItem[] }>(`/api/stocks/${encodeURIComponent(ticker)}/news`)
  return data.items
}

export function fetchCompare(tickers: string[], range: ChartRange = '1y'): Promise<CompareResponse> {
  return getJson(
    `/api/market/compare?tickers=${encodeURIComponent(tickers.join(','))}&range=${encodeURIComponent(range)}`,
  )
}

export function fetchWatchlist(): Promise<WatchlistEntry[]> {
  return getJson('/api/watchlist')
}

export async function addToWatchlist(ticker: string, notes?: string): Promise<{ ok: boolean; ticker?: string; error?: string }> {
  const res = await authedFetch('/api/watchlist', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ticker, notes }),
  })
  if (!res.ok) {
    const detail = await res.json().then(b => b?.detail).catch(() => null)
    throw new Error(detail || `Failed to save ${ticker}`)
  }
  return res.json()
}

export async function removeFromWatchlist(ticker: string): Promise<{ ok: boolean }> {
  const res = await authedFetch(`/api/watchlist/${encodeURIComponent(ticker)}`, { method: 'DELETE' })
  if (!res.ok) throw new Error(`Failed to remove ${ticker}`)
  return res.json()
}

export function fetchStockHistory(ticker: string, range: ChartRange = '3m'): Promise<HistoricalStatsResponse> {
  return getJson(`/api/stocks/${encodeURIComponent(ticker)}/history?range=${encodeURIComponent(range)}`)
}

export function fetchStockHolders(ticker: string): Promise<HoldersResponse> {
  return getJson(`/api/stocks/${encodeURIComponent(ticker)}/holders`)
}

export async function fetchStockFilings(ticker: string): Promise<SecFiling[]> {
  const data = await getJson<{ filings: SecFiling[] }>(`/api/stocks/${encodeURIComponent(ticker)}/filings`)
  return data.filings
}

export async function fetchDiscoverFeed(limit = 18): Promise<DiscoverStory[]> {
  const data = await getJson<{ stories: DiscoverStory[] }>(`/api/market/discover?limit=${limit}`)
  return data.stories
}

// ── Formatting helpers ────────────────────────────────────────────────────────

export function formatCurrency(value: number | null | undefined, currency = 'USD'): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(value)
  } catch {
    return `${currency} ${value.toFixed(2)}`
  }
}

export function formatCompactNumber(value: number | null | undefined, prefix = '$'): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  const sign = value < 0 ? '-' : ''
  const abs = Math.abs(value)
  if (abs >= 1e12) return `${sign}${prefix}${(abs / 1e12).toFixed(2)}T`
  if (abs >= 1e9) return `${sign}${prefix}${(abs / 1e9).toFixed(2)}B`
  if (abs >= 1e6) return `${sign}${prefix}${(abs / 1e6).toFixed(2)}M`
  if (abs >= 1e3) return `${sign}${prefix}${(abs / 1e3).toFixed(1)}K`
  return `${sign}${prefix}${abs.toFixed(2)}`
}

export function formatPercent(value: number | null | undefined, alreadyPercent = false): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  const pct = alreadyPercent ? value : value * 100
  return `${pct.toFixed(2)}%`
}

export function formatSignedPercent(value: number | null | undefined, alreadyPercent = true): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  const pct = alreadyPercent ? value : value * 100
  const prefix = pct > 0 ? '+' : ''
  return `${prefix}${pct.toFixed(2)}%`
}

export function formatRatio(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return value.toFixed(2)
}
