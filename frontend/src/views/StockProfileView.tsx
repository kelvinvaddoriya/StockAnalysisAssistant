import { Star, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { PriceChart } from '../components/PriceChart'
import TickerSearch from '../components/TickerSearch'
import {
  fetchStockChart,
  fetchStockDividends,
  fetchStockFilings,
  fetchStockFinancials,
  fetchStockForecast,
  fetchStockHistory,
  fetchStockHolders,
  fetchStockNews,
  fetchStockOverview,
  formatCompactNumber,
  formatCurrency,
  formatPercent,
  formatRatio,
  formatSignedPercent,
  type ChartPoint,
  type ChartRange,
  type DividendsResponse,
  type FinancialsResponse,
  type FinancialTable,
  type ForecastResponse,
  type HistoricalStatsResponse,
  type HoldersResponse,
  type NewsItem,
  type SecFiling,
  type StockOverview,
} from '../marketApi'
import CalculatorsView from './CalculatorsView'

type ProfileTab =
  | 'overview'
  | 'financials'
  | 'statistics'
  | 'forecast'
  | 'history'
  | 'holders'
  | 'filings'
  | 'calculators'

type StatementKind = 'income' | 'balance' | 'cashflow'

const QUICK_TICKERS = ['AAPL', 'NVDA', 'MSFT', 'GOOGL', 'TSLA', 'RELIANCE.NS']
const CHART_RANGES: { id: ChartRange; label: string }[] = [
  { id: '1d', label: '1D' },
  { id: '1w', label: '1W' },
  { id: '1m', label: '1M' },
  { id: '3m', label: '3M' },
  { id: '6m', label: '6M' },
  { id: '1y', label: '1Y' },
  { id: '5y', label: '5Y' },
]

function RangeBar({
  low,
  high,
  current,
  currency,
}: {
  low: number | null
  high: number | null
  current: number
  currency: string
}) {
  if (low == null || high == null || !Number.isFinite(current) || high <= low) return <span>—</span>
  const pct = Math.max(0, Math.min(100, ((current - low) / (high - low)) * 100))
  return (
    <div className="range-bar-wrap">
      <div className="range-bar-track">
        <div className="range-bar-pin" style={{ left: `${pct}%` }} />
      </div>
      <div className="range-bar-labels">
        <span>{formatCurrency(low, currency)}</span>
        <span>{formatCurrency(high, currency)}</span>
      </div>
    </div>
  )
}

function StatementTable({ table }: { table: FinancialTable }) {
  if (!table.periods.length || !table.rows.length) {
    return <div className="view-empty">No financial statement rows available.</div>
  }
  return (
    <div className="table-scroll">
      <table className="data-table">
        <thead>
          <tr>
            <th>Line Item</th>
            <th className="num">YoY %</th>
            {table.periods.map(p => (
              <th key={p} className="num">{p}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map(row => {
            const latest = row.values[0]
            const prev = row.values[1]
            const yoy = latest !== null && prev !== null && prev !== 0
              ? ((latest - prev) / Math.abs(prev)) * 100
              : null
            return (
              <tr key={row.label}>
                <td>{row.label}</td>
                <td className={`num ${yoy === null ? '' : yoy >= 0 ? 'up' : 'down'}`}>
                  {formatSignedPercent(yoy)}
                </td>
                {row.values.map((v, idx) => (
                  <td key={idx} className="num">{formatCompactNumber(v)}</td>
                ))}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function RecordTable({ rows, emptyText = 'No records available.' }: {
  rows: Record<string, string | number | null>[]
  emptyText?: string
}) {
  if (!rows.length) return <div className="view-empty">{emptyText}</div>
  const cols = Object.keys(rows[0])
  return (
    <div className="table-scroll">
      <table className="data-table">
        <thead>
          <tr>
            {cols.map(c => (
              <th key={c} className={c === 'period' ? '' : 'num'}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {cols.map(c => {
                const v = r[c]
                const text = typeof v === 'number'
                  ? (Math.abs(v) >= 1e5 ? formatCompactNumber(v) : formatRatio(v))
                  : (v ?? '—')
                return <td key={c} className={c === 'period' ? '' : 'num'}>{String(text)}</td>
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function StockProfileView({
  ticker,
  watchlistTickers,
  onSelectTicker,
  onToggleWatchlist,
  onCompare,
  onAskBourse,
  compact = false,
  onExpandFull,
  onCloseDrawer,
}: {
  ticker: string
  watchlistTickers: Set<string>
  onSelectTicker: (symbol: string) => void
  onToggleWatchlist: (symbol: string) => void
  onCompare: (symbol: string) => void
  onAskBourse: (symbol: string) => void
  compact?: boolean
  onExpandFull?: () => void
  onCloseDrawer?: () => void
}) {
  const [tab, setTab] = useState<ProfileTab>('overview')
  const [range, setRange] = useState<ChartRange>('3m')
  const [histRange, setHistRange] = useState<ChartRange>('3m')
  const [period, setPeriod] = useState<'annual' | 'quarterly'>('annual')
  const [stmtKind, setStmtKind] = useState<StatementKind>('income')

  const [overview, setOverview] = useState<StockOverview | null>(null)
  const [chart, setChart] = useState<ChartPoint[]>([])
  const [news, setNews] = useState<NewsItem[]>([])
  const [financials, setFinancials] = useState<FinancialsResponse | null>(null)
  const [forecast, setForecast] = useState<ForecastResponse | null>(null)
  const [dividends, setDividends] = useState<DividendsResponse | null>(null)
  const [historyData, setHistoryData] = useState<HistoricalStatsResponse | null>(null)
  const [holdersData, setHoldersData] = useState<HoldersResponse | null>(null)
  const [filingsData, setFilingsData] = useState<SecFiling[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const [sectionFailed, setSectionFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  const [chartPending, setChartPending] = useState(true)

  useEffect(() => {
    if (!ticker) return
    let cancelled = false
    Promise.resolve().then(async () => {
      if (cancelled) return
      setLoading(true)
      setError('')
      try {
        const data = await fetchStockOverview(ticker)
        if (!cancelled) setOverview(data)
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : `Could not load ${ticker}`)
      } finally {
        if (!cancelled) setLoading(false)
      }
    })
    return () => { cancelled = true }
  }, [ticker, retry])

  useEffect(() => {
    if (!ticker) return
    let cancelled = false
    fetchStockNews(ticker).then(items => { if (!cancelled) setNews(items) }).catch(() => {})
    return () => { cancelled = true }
  }, [ticker])

  useEffect(() => {
    if (!ticker) return
    let cancelled = false
    fetchStockChart(ticker, range)
      .then(points => { if (!cancelled) setChart(points) })
      .catch(() => { if (!cancelled) setChart([]) })
      .finally(() => { if (!cancelled) setChartPending(false) })
    return () => { cancelled = true }
  }, [ticker, range])

  useEffect(() => {
    if (!ticker) return
    let cancelled = false
    async function load<T>(request: Promise<T>, save: (data: T) => void) {
      try {
        const data = await request
        if (!cancelled) save(data)
      } catch {
        if (!cancelled) setSectionFailed(true)
      }
    }
    if (tab === 'financials' && !financials) void load(fetchStockFinancials(ticker, period), setFinancials)
    if (tab === 'forecast' && !forecast) void load(fetchStockForecast(ticker), setForecast)
    if (tab === 'statistics' && !dividends) void load(fetchStockDividends(ticker), setDividends)
    if (tab === 'history' && !historyData) void load(fetchStockHistory(ticker, histRange), setHistoryData)
    if (tab === 'holders' && !holdersData) void load(fetchStockHolders(ticker), setHoldersData)
    if (tab === 'filings' && !filingsData) void load(fetchStockFilings(ticker), setFilingsData)
    return () => { cancelled = true }
  }, [ticker, tab, period, histRange, financials, forecast, dividends, historyData, holdersData, filingsData, retry])

  const starred = ticker ? watchlistTickers.has(ticker) : false
  const up = (overview?.change ?? 0) >= 0

  return (
    <div className="view-scroll">
      <div className={`view-inner${compact ? ' view-inner-compact' : ''}`}>
        {compact ? (
          <div className="drawer-bar">
            <TickerSearch key={ticker} onSelect={onSelectTicker} initialValue={ticker} placeholder="Switch ticker…" />
            <div className="drawer-bar-actions">
              {onExpandFull && (
                <button type="button" className="mini-btn" onClick={onExpandFull}>Expand</button>
              )}
              {onCloseDrawer && (
                <button type="button" className="mini-btn" onClick={onCloseDrawer} aria-label="Close drawer"><X size={17} /></button>
              )}
            </div>
          </div>
        ) : (
          <div className="stock-search-bar">
            <TickerSearch key={ticker} onSelect={onSelectTicker} initialValue={ticker} />
            {!ticker && (
              <div className="quick-pills">
                {QUICK_TICKERS.map(sym => (
                  <button key={sym} type="button" className="preset-pill" onClick={() => onSelectTicker(sym)}>
                    {sym}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {!ticker && (
          <div className="view-empty">
            Search any stock symbol above or select a quick ticker to view price charts, financial statements, valuation ratios, Wall Street forecasts, history stats, holders, SEC filings, and DCF models.
          </div>
        )}

        {error && <div className="inline-err" role="alert">{error}
          <button type="button" className="mini-btn" onClick={() => setRetry(n => n + 1)}>Retry</button>
        </div>}
        {loading && !overview && <div className="view-loading">Loading {ticker}…</div>}

        {overview && (
          <>
            <div className="stock-hero">
              <div>
                <div className="stock-badges">
                  <span className="stock-sym">{overview.symbol}</span>
                  {overview.exchange && <span className="stock-badge">{overview.exchange}</span>}
                  {overview.sector && <span className="stock-badge">{overview.sector}</span>}
                </div>
                <h2 className="stock-name">{overview.name}</h2>
                {overview.quoteSource && overview.quoteSource !== 'Yahoo Finance' && (
                  <small>
                    {overview.quoteSource} · Limited profile
                    {overview.quoteTime ? ` · ${new Date(overview.quoteTime).toLocaleString()}`
                      : overview.quoteDate && ` · ${overview.quoteDate}`}
                  </small>
                )}
              </div>
              <div className="stock-hero-right">
                <div className="stock-price-block">
                  <span className="stock-price">{formatCurrency(overview.price, overview.currency)}</span>
                  <span className={`stock-chg ${up ? 'up' : 'down'}`}>
                    {overview.change != null ? `${overview.change >= 0 ? '+' : ''}${overview.change.toFixed(2)}` : '—'}{' '}
                    ({formatSignedPercent(overview.changePercent)})
                  </span>
                </div>
                <div className="stock-actions">
                  <button
                    type="button"
                    aria-pressed={starred} className={`rbtn${starred ? ' is-watching' : ''}`}
                    onClick={() => onToggleWatchlist(overview.symbol)}
                  >
                    <Star size={15} fill={starred ? 'currentColor' : 'none'} />{starred ? 'Watching' : 'Watch'}
                  </button>
                  <button type="button" className="rbtn" onClick={() => onCompare(overview.symbol)}>
                    Compare
                  </button>
                  {!compact && (
                    <button type="button" className="rbtn rbtn-accent" onClick={() => onAskBourse(overview.symbol)}>
                      Ask Bourse
                    </button>
                  )}
                </div>
              </div>
            </div>

            <div className="seg-tabs stock-tabs" role="tablist">
              {(
                [
                  ['overview', 'Overview'],
                  ['financials', 'Financials'],
                  ['statistics', 'Statistics'],
                  ['forecast', 'Forecast'],
                  ['history', 'History'],
                  ['holders', 'Holders'],
                  ['filings', 'Filings'],
                  ['calculators', 'DCF & WACC'],
                ] as [ProfileTab, string][]
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={tab === id}
                  className={`seg-tab${tab === id ? ' active' : ''}`}
                  onClick={() => {
                    if (tab !== id) {
                      setSectionFailed(false)
                      setTab(id)
                    }
                  }}
                >
                  {label}
                </button>
              ))}
            </div>

            {sectionFailed && (
              <div className="inline-err" role="alert">
                This section could not be loaded.
                <button className="mini-btn" type="button" onClick={() => {
                  setSectionFailed(false)
                  setRetry(n => n + 1)
                }}>Retry</button>
              </div>
            )}
            {tab === 'overview' && (
              <div className="stock-tab-body">
                <div className="panel-card">
                  <div className="chart-bar-head">
                    <span className="calc-section-label">Price History</span>
                    <div className="seg-tabs">
                      {CHART_RANGES.map(r => (
                        <button
                          key={r.id}
                          type="button"
                          className={`seg-tab${range === r.id ? ' active' : ''}`}
                          onClick={() => {
                            if (range !== r.id) {
                              setSectionFailed(false)
                              setChartPending(true)
                              setRange(r.id)
                            }
                          }}
                        >
                          {r.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  {chartPending ? <div className="view-loading">Loading chart…</div>
                    : <PriceChart points={chart} currency={overview.currency} height={compact ? 190 : 240} />}
                </div>

                <div className="stats-grid">
                  <div className="stat-box"><span>Market Cap</span><strong>{formatCompactNumber(overview.marketCap)}</strong></div>
                  <div className="stat-box"><span>Trailing P/E</span><strong>{formatRatio(overview.trailingPE)}</strong></div>
                  <div className="stat-box"><span>Forward P/E</span><strong>{formatRatio(overview.forwardPE)}</strong></div>
                  <div className="stat-box"><span>EV / EBITDA</span><strong>{formatRatio(overview.evToEbitda)}</strong></div>
                  <div className="stat-box"><span>Revenue Growth</span><strong>{formatPercent(overview.revenueGrowth)}</strong></div>
                  <div className="stat-box"><span>Profit Margin</span><strong>{formatPercent(overview.profitMargins)}</strong></div>
                  <div className="stat-box"><span>Dividend Yield</span><strong>{formatPercent(overview.dividendYield, true)}</strong></div>
                  <div className="stat-box"><span>Beta</span><strong>{formatRatio(overview.beta)}</strong></div>
                  <div className="stat-box"><span>Volume</span><strong>{formatCompactNumber(overview.volume, '')}</strong></div>
                  <div className="stat-box"><span>Analyst Target</span><strong>{formatCurrency(overview.targetMeanPrice, overview.currency)}</strong></div>
                  <div className="stat-box stat-box-wide">
                    <span>52-Week Range</span>
                    <RangeBar
                      low={overview.fiftyTwoWeekLow}
                      high={overview.fiftyTwoWeekHigh}
                      current={overview.price}
                      currency={overview.currency}
                    />
                  </div>
                </div>

                {overview.summary && (
                  <div className="panel-card">
                    <div className="calc-section-label">About {overview.name}</div>
                    <p className="company-summary">{overview.summary}</p>
                  </div>
                )}

                {news.length > 0 && (
                  <div className="panel-card">
                    <div className="calc-section-label">Recent News</div>
                    <ul className="news-list">
                      {news.map((n, i) => (
                        <li key={i} className="news-item">
                          <div className="news-title">
                            {n.url ? (
                              <a href={n.url} target="_blank" rel="noopener noreferrer">{n.title || 'Article'}</a>
                            ) : (
                              n.title || 'Article'
                            )}
                          </div>
                          {(n.provider || n.pubDate) && (
                            <div className="news-meta">
                              {[n.provider, n.pubDate?.slice(0, 10)].filter(Boolean).join(' · ')}
                            </div>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}

            {tab === 'financials' && (
              <div className="stock-tab-body">
                <div className="fin-controls">
                  <div className="seg-tabs">
                    {(['income', 'balance', 'cashflow'] as StatementKind[]).map(kind => (
                      <button
                        key={kind}
                        type="button"
                        className={`seg-tab${stmtKind === kind ? ' active' : ''}`}
                        onClick={() => setStmtKind(kind)}
                      >
                        {kind === 'income' ? 'Income Statement' : kind === 'balance' ? 'Balance Sheet' : 'Cash Flow'}
                      </button>
                    ))}
                  </div>
                  <div className="seg-tabs">
                    {(['annual', 'quarterly'] as const).map(p => (
                      <button
                        key={p}
                        type="button"
                        className={`seg-tab${period === p ? ' active' : ''}`}
                        onClick={() => {
                            if (period !== p) {
                              setSectionFailed(false)
                              setFinancials(null)
                              setPeriod(p)
                            }
                          }}
                      >
                        {p === 'annual' ? 'Annual' : 'Quarterly'}
                      </button>
                    ))}
                  </div>
                </div>

                {financials ? (
                  <StatementTable table={financials[stmtKind]} />
                ) : !sectionFailed && (
                  <div className="view-loading">Loading financial statements…</div>
                )}
              </div>
            )}

            {tab === 'statistics' && (
              <div className="stock-tab-body">
                <div className="stats-cards-grid">
                  <div className="panel-card">
                    <div className="calc-section-label">Valuation</div>
                    <div className="kv-list">
                      <div><span>Market Cap</span><strong>{formatCompactNumber(overview.marketCap)}</strong></div>
                      <div><span>Enterprise Value</span><strong>{formatCompactNumber(overview.enterpriseValue)}</strong></div>
                      <div><span>Trailing P/E</span><strong>{formatRatio(overview.trailingPE)}</strong></div>
                      <div><span>Forward P/E</span><strong>{formatRatio(overview.forwardPE)}</strong></div>
                      <div><span>PEG Ratio</span><strong>{formatRatio(overview.pegRatio)}</strong></div>
                      <div><span>Price / Sales</span><strong>{formatRatio(overview.priceToSales)}</strong></div>
                      <div><span>Price / Book</span><strong>{formatRatio(overview.priceToBook)}</strong></div>
                      <div><span>EV / Revenue</span><strong>{formatRatio(overview.evToRevenue)}</strong></div>
                      <div><span>EV / EBITDA</span><strong>{formatRatio(overview.evToEbitda)}</strong></div>
                    </div>
                  </div>
                  <div className="panel-card">
                    <div className="calc-section-label">Profitability &amp; Returns</div>
                    <div className="kv-list">
                      <div><span>Gross Margin</span><strong>{formatPercent(overview.grossMargins)}</strong></div>
                      <div><span>Operating Margin</span><strong>{formatPercent(overview.operatingMargins)}</strong></div>
                      <div><span>Profit Margin</span><strong>{formatPercent(overview.profitMargins)}</strong></div>
                      <div><span>Return on Equity</span><strong>{formatPercent(overview.returnOnEquity)}</strong></div>
                      <div><span>Return on Assets</span><strong>{formatPercent(overview.returnOnAssets)}</strong></div>
                      <div><span>Revenue Growth</span><strong>{formatPercent(overview.revenueGrowth)}</strong></div>
                      <div><span>Earnings Growth</span><strong>{formatPercent(overview.earningsGrowth)}</strong></div>
                    </div>
                  </div>
                  <div className="panel-card">
                    <div className="calc-section-label">Balance Sheet &amp; Cash Flow</div>
                    <div className="kv-list">
                      <div><span>Total Revenue</span><strong>{formatCompactNumber(overview.totalRevenue)}</strong></div>
                      <div><span>EBITDA</span><strong>{formatCompactNumber(overview.ebitda)}</strong></div>
                      <div><span>Operating Cash Flow</span><strong>{formatCompactNumber(overview.operatingCashflow)}</strong></div>
                      <div><span>Free Cash Flow</span><strong>{formatCompactNumber(overview.freeCashflow)}</strong></div>
                      <div><span>Total Cash</span><strong>{formatCompactNumber(overview.totalCash)}</strong></div>
                      <div><span>Total Debt</span><strong>{formatCompactNumber(overview.totalDebt)}</strong></div>
                      <div><span>Debt / Equity</span><strong>{formatRatio(overview.debtToEquity)}</strong></div>
                      <div><span>Current Ratio</span><strong>{formatRatio(overview.currentRatio)}</strong></div>
                    </div>
                  </div>
                  <div className="panel-card">
                    <div className="calc-section-label">Dividends</div>
                    <div className="kv-list">
                      <div><span>Annual Rate</span><strong>{formatCurrency(overview.dividendRate, overview.currency)}</strong></div>
                      <div><span>Dividend Yield</span><strong>{formatPercent(overview.dividendYield, true)}</strong></div>
                      <div><span>Payout Ratio</span><strong>{formatPercent(overview.payoutRatio)}</strong></div>
                      <div><span>Ex-Dividend Date</span><strong>{overview.exDividendDate ?? '—'}</strong></div>
                    </div>
                  </div>
                </div>

                {dividends && dividends.history.length > 0 && (
                  <div className="panel-card">
                    <div className="calc-section-label">Recent Dividend Payouts</div>
                    <table className="data-table">
                      <thead>
                        <tr><th>Date</th><th className="num">Amount</th></tr>
                      </thead>
                      <tbody>
                        {dividends.history.slice(0, 10).map(d => (
                          <tr key={d.date}>
                            <td>{d.date}</td>
                            <td className="num">{formatCurrency(d.amount, overview.currency)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            {tab === 'forecast' && (
              <div className="stock-tab-body">
                <div className="kpi-strip">
                  <div className="kpi-card">
                    <span className="kpi-label">Consensus Rating</span>
                    <span className="kpi-value" style={{ textTransform: 'uppercase' }}>
                      {overview.recommendationKey || '—'}
                    </span>
                  </div>
                  <div className="kpi-card">
                    <span className="kpi-label">Mean Target</span>
                    <span className="kpi-value">{formatCurrency(overview.targetMeanPrice, overview.currency)}</span>
                  </div>
                  <div className="kpi-card">
                    <span className="kpi-label">Implied Upside</span>
                    <span className={`kpi-value ${
                      (overview.targetMeanPrice ?? 0) >= overview.price ? 'up' : 'down'
                    }`}>
                      {overview.targetMeanPrice
                        ? formatSignedPercent(((overview.targetMeanPrice - overview.price) / overview.price) * 100)
                        : '—'}
                    </span>
                  </div>
                  <div className="kpi-card">
                    <span className="kpi-label">Next Earnings</span>
                    <span className="kpi-value">{forecast?.nextEarningsDate ?? '—'}</span>
                  </div>
                </div>

                <div className="panel-card">
                  <div className="calc-section-label">
                    Analyst price targets {overview.numberOfAnalystOpinions != null && `(${overview.numberOfAnalystOpinions} analysts)`}
                  </div>
                  <RangeBar
                    low={overview.targetLowPrice}
                    high={overview.targetHighPrice}
                    current={overview.price}
                    currency={overview.currency}
                  />
                </div>

                {forecast ? (
                  <>
                    <div className="panel-card">
                      <div className="calc-section-label">Analyst Recommendations</div>
                      <RecordTable rows={forecast.recommendations} />
                    </div>
                    <div className="panel-card">
                      <div className="calc-section-label">EPS Estimates</div>
                      <RecordTable rows={forecast.earningsEstimate} />
                    </div>
                    <div className="panel-card">
                      <div className="calc-section-label">Revenue Estimates</div>
                      <RecordTable rows={forecast.revenueEstimate} />
                    </div>
                    <div className="panel-card">
                      <div className="calc-section-label">Earnings History</div>
                      <RecordTable rows={forecast.earningsHistory} />
                    </div>
                  </>
                ) : !sectionFailed && (
                  <div className="view-loading">Loading Wall Street estimates…</div>
                )}
              </div>
            )}

            {tab === 'history' && (
              <div className="stock-tab-body">
                <div className="chart-bar-head">
                  <span className="calc-section-label">Price Statistics &amp; Turnover</span>
                  <div className="seg-tabs">
                    {CHART_RANGES.filter(r => r.id !== '1d' && r.id !== '1w').map(r => (
                      <button
                        key={r.id}
                        type="button"
                        className={`seg-tab${histRange === r.id ? ' active' : ''}`}
                        onClick={() => {
                            if (histRange !== r.id) {
                              setSectionFailed(false)
                              setHistoryData(null)
                              setHistRange(r.id)
                            }
                          }}
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>
                </div>

                {historyData ? (
                  <>
                    {historyData.stats && (
                      <div className="kpi-strip">
                        <div className="kpi-card">
                          <span className="kpi-label">Up / Down Days</span>
                          <span className="kpi-value">
                            <span className="up">{historyData.stats.upDays}</span>
                            {' / '}
                            <span className="down">{historyData.stats.downDays}</span>
                          </span>
                        </div>
                        <div className="kpi-card">
                          <span className="kpi-label">Period High / Low</span>
                          <span className="kpi-value" style={{ fontSize: 14 }}>
                            {formatCurrency(historyData.stats.periodHigh, overview.currency)} /{' '}
                            {formatCurrency(historyData.stats.periodLow, overview.currency)}
                          </span>
                        </div>
                        <div className="kpi-card">
                          <span className="kpi-label">Max Gain / Drop</span>
                          <span className="kpi-value" style={{ fontSize: 14 }}>
                            <span className="up">{formatSignedPercent(historyData.stats.maxDailyGainPct)}</span>
                            {' / '}
                            <span className="down">{formatSignedPercent(historyData.stats.maxDailyDropPct)}</span>
                          </span>
                        </div>
                        <div className="kpi-card">
                          <span className="kpi-label">Avg Daily Turnover</span>
                          <span className="kpi-value">{formatCompactNumber(historyData.stats.avgTurnover)}</span>
                        </div>
                      </div>
                    )}

                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Date</th>
                            <th className="num">Open</th>
                            <th className="num">High</th>
                            <th className="num">Low</th>
                            <th className="num">Close</th>
                            <th className="num">Change</th>
                            <th className="num">Volume</th>
                            <th className="num">Turnover</th>
                          </tr>
                        </thead>
                        <tbody>
                          {historyData.rows.slice(0, 60).map(r => (
                            <tr key={r.date}>
                              <td>{r.date}</td>
                              <td className="num">{formatCurrency(r.open, overview.currency)}</td>
                              <td className="num">{formatCurrency(r.high, overview.currency)}</td>
                              <td className="num">{formatCurrency(r.low, overview.currency)}</td>
                              <td className="num">{formatCurrency(r.close, overview.currency)}</td>
                              <td className={`num ${(r.changePct ?? 0) >= 0 ? 'up' : 'down'}`}>
                                {formatSignedPercent(r.changePct)}
                              </td>
                              <td className="num">{formatCompactNumber(r.volume, '')}</td>
                              <td className="num">{formatCompactNumber(r.turnover)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                ) : !sectionFailed && (
                  <div className="view-loading">Loading historical price data…</div>
                )}
              </div>
            )}

            {tab === 'holders' && (
              <div className="stock-tab-body">
                {holdersData ? (
                  <>
                    <div className="panel-card">
                      <div className="calc-section-label">Major Ownership</div>
                      <RecordTable rows={holdersData.majorHolders} emptyText="No major holder breakdown available." />
                    </div>
                    <div className="panel-card">
                      <div className="calc-section-label">Top Institutional Holders</div>
                      <RecordTable rows={holdersData.institutionalHolders} emptyText="No institutional holder records available." />
                    </div>
                    <div className="panel-card">
                      <div className="calc-section-label">Insider Transactions</div>
                      <RecordTable rows={holdersData.insiderTransactions} emptyText="No recent insider transactions." />
                    </div>
                    <div className="panel-card">
                      <div className="calc-section-label">Analyst Upgrades &amp; Downgrades</div>
                      <RecordTable rows={holdersData.upgradesDowngrades} emptyText="No recent upgrades or downgrades." />
                    </div>
                  </>
                ) : !sectionFailed && (
                  <div className="view-loading">Loading ownership and insider transactions…</div>
                )}
              </div>
            )}

            {tab === 'filings' && (
              <div className="stock-tab-body">
                {filingsData ? (
                  filingsData.length === 0 ? (
                    <div className="view-empty">No SEC filings returned for {overview.symbol}.</div>
                  ) : (
                    <div className="table-scroll">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Date</th>
                            <th>Form</th>
                            <th>Filing</th>
                            <th className="num">EDGAR</th>
                          </tr>
                        </thead>
                        <tbody>
                          {filingsData.map((f, i) => (
                            <tr key={`${f.date}-${f.type}-${i}`}>
                              <td>{f.date || '—'}</td>
                              <td><span className="filing-badge">{f.type || 'DOC'}</span></td>
                              <td className="td-name" style={{ cursor: 'default', maxWidth: 420 }}>{f.title || '—'}</td>
                              <td className="num">
                                {f.edgarUrl ? (
                                  <a
                                    href={f.edgarUrl}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="ticker-link"
                                  >
                                    Open ↗
                                  </a>
                                ) : '—'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )
                ) : !sectionFailed && (
                  <div className="view-loading">Loading SEC filings…</div>
                )}
              </div>
            )}

            {tab === 'calculators' && <CalculatorsView key={overview.symbol} initialOverview={overview} />}
          </>
        )}
      </div>
    </div>
  )
}
