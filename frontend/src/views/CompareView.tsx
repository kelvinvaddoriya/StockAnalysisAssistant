import { useEffect, useState } from 'react'
import { CompareChart } from '../components/PriceChart'
import TickerSearch from '../components/TickerSearch'
import {
  fetchCompare,
  formatCompactNumber,
  formatCurrency,
  formatPercent,
  formatRatio,
  formatSignedPercent,
  type ChartRange,
  type CompareResponse,
  type StockOverview,
} from '../marketApi'

const RANGES: { id: ChartRange; label: string }[] = [
  { id: '1m', label: '1M' },
  { id: '3m', label: '3M' },
  { id: '6m', label: '6M' },
  { id: '1y', label: '1Y' },
  { id: '5y', label: '5Y' },
]

interface MetricRow {
  label: string
  getVal: (ov: StockOverview) => number | null
  format: (ov: StockOverview) => string
  prefer?: 'high' | 'low'
}

const COMPARE_METRICS: MetricRow[] = [
  {
    label: 'Price',
    getVal: o => o.price,
    format: o => formatCurrency(o.price, o.currency),
  },
  {
    label: 'Day Change',
    getVal: o => o.changePercent,
    format: o => formatSignedPercent(o.changePercent),
    prefer: 'high',
  },
  {
    label: 'Market Cap',
    getVal: o => o.marketCap,
    format: o => formatCompactNumber(o.marketCap),
    prefer: 'high',
  },
  {
    label: 'Trailing P/E',
    getVal: o => (o.trailingPE && o.trailingPE > 0 ? o.trailingPE : null),
    format: o => formatRatio(o.trailingPE),
    prefer: 'low',
  },
  {
    label: 'Forward P/E',
    getVal: o => (o.forwardPE && o.forwardPE > 0 ? o.forwardPE : null),
    format: o => formatRatio(o.forwardPE),
    prefer: 'low',
  },
  {
    label: 'EV / EBITDA',
    getVal: o => (o.evToEbitda && o.evToEbitda > 0 ? o.evToEbitda : null),
    format: o => formatRatio(o.evToEbitda),
    prefer: 'low',
  },
  {
    label: 'Price / Book',
    getVal: o => o.priceToBook,
    format: o => formatRatio(o.priceToBook),
    prefer: 'low',
  },
  {
    label: 'Revenue Growth',
    getVal: o => o.revenueGrowth,
    format: o => formatPercent(o.revenueGrowth),
    prefer: 'high',
  },
  {
    label: 'Gross Margin',
    getVal: o => o.grossMargins,
    format: o => formatPercent(o.grossMargins),
    prefer: 'high',
  },
  {
    label: 'Operating Margin',
    getVal: o => o.operatingMargins,
    format: o => formatPercent(o.operatingMargins),
    prefer: 'high',
  },
  {
    label: 'Profit Margin',
    getVal: o => o.profitMargins,
    format: o => formatPercent(o.profitMargins),
    prefer: 'high',
  },
  {
    label: 'Return on Equity',
    getVal: o => o.returnOnEquity,
    format: o => formatPercent(o.returnOnEquity),
    prefer: 'high',
  },
  {
    label: 'Debt / Equity',
    getVal: o => o.debtToEquity,
    format: o => formatRatio(o.debtToEquity),
    prefer: 'low',
  },
  {
    label: 'Free Cash Flow',
    getVal: o => o.freeCashflow,
    format: o => formatCompactNumber(o.freeCashflow),
    prefer: 'high',
  },
  {
    label: 'Dividend Yield',
    getVal: o => o.dividendYield,
    format: o => formatPercent(o.dividendYield, true),
    prefer: 'high',
  },
  {
    label: 'Analyst Upside',
    getVal: o => (o.targetMeanPrice && o.price ? ((o.targetMeanPrice - o.price) / o.price) * 100 : null),
    format: o => formatSignedPercent(
      o.targetMeanPrice && o.price ? ((o.targetMeanPrice - o.price) / o.price) * 100 : null,
    ),
    prefer: 'high',
  },
]

export default function CompareView({
  initialTickers,
  onOpenStock,
  onAskCompare,
}: {
  initialTickers: string[]
  onOpenStock: (symbol: string) => void
  onAskCompare: (tickers: string[]) => void
}) {
  const [tickers, setTickers] = useState<string[]>(
    () => (initialTickers.length >= 2 ? initialTickers.slice(0, 4) : ['AAPL', 'MSFT']),
  )
  const [range, setRange] = useState<ChartRange>('1y')
  const [data, setData] = useState<CompareResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    if (tickers.length < 2) return
    let cancelled = false
    Promise.resolve()
      .then(() => {
        if (cancelled) return
        setLoading(true)
        setError('')
        return fetchCompare(tickers, range)
      })
      .then(res => {
        if (!cancelled && res) setData(res)
      })
      .catch(err => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Comparison failed')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [tickers, range])

  function addTicker(sym: string) {
    const clean = sym.trim().toUpperCase()
    if (!clean || tickers.includes(clean) || tickers.length >= 4) return
    setTickers(prev => [...prev, clean])
  }

  function removeTicker(sym: string) {
    if (tickers.length <= 1) return
    setTickers(prev => prev.filter(t => t !== sym))
  }

  return (
    <div className="view-scroll">
      <div className="view-inner">
        <div className="view-head">
          <div>
            <h2 className="view-title">Compare stocks</h2>
            <p className="view-sub">Compare returns and fundamentals for two to four stocks.</p>
          </div>
          <button
            type="button"
            className="rbtn rbtn-accent"
            disabled={tickers.length < 2}
            onClick={() => onAskCompare(tickers)}
          >
            Ask Bourse to compare
          </button>
        </div>

        <div className="compare-controls">
          <div className="chip-row">
            {tickers.map(t => (
              <span key={t} className="ticker-chip">
                <button type="button" className="ticker-link" onClick={() => onOpenStock(t)}>{t}</button>
                {tickers.length > 1 && (
                  <button
                    type="button"
                    className="chip-remove"
                    onClick={() => removeTicker(t)}
                    aria-label={`Remove ${t}`}
                  >
                    ×
                  </button>
                )}
              </span>
            ))}
          </div>
          {tickers.length < 4 && (
            <div style={{ flex: 1, minWidth: 220 }}>
              <TickerSearch clearOnSelect
                onSelect={addTicker}
                placeholder="Add a stock…"
                buttonLabel="Add"
              />
            </div>
          )}
          <div className="seg-tabs">
            {RANGES.map(r => (
              <button
                key={r.id}
                type="button"
                className={`seg-tab${range === r.id ? ' active' : ''}`}
                onClick={() => setRange(r.id)}
              >
                {r.label}
              </button>
            ))}
          </div>
        </div>

        {tickers.length >= 2 && error && <div className="inline-err" role="alert">{error}</div>}

        {tickers.length < 2 ? (
          <div className="view-empty">Add another stock to compare with {tickers[0]}.</div>
        ) : loading ? (
          <div className="view-loading">Loading comparison…</div>
        ) : data && !error ? (
          <>
            <div className="panel-card">
              <CompareChart tickers={data.tickers} series={data.series} />
            </div>

            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Metric</th>
                    {data.tickers.map(t => (
                      <th key={t} className="num">
                        <button type="button" className="ticker-link" onClick={() => onOpenStock(t)}>
                          {t}
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {COMPARE_METRICS.map(row => {
                    const vals = data.tickers.map(t => {
                      const ov = data.overviews[t]
                      return ov ? row.getVal(ov) : null
                    })
                    const validNums = vals.filter((v): v is number => v !== null)
                    const best = validNums.length > 1 && row.prefer
                      ? (row.prefer === 'high' ? Math.max(...validNums) : Math.min(...validNums))
                      : null
                    return (
                      <tr key={row.label}>
                        <td>{row.label}</td>
                        {data.tickers.map((t, idx) => {
                          const ov = data.overviews[t]
                          const isBest = best !== null && vals[idx] === best
                          return (
                            <td key={t} className={`num${isBest ? ' cell-best' : ''}`}>
                              {ov ? row.format(ov) : '—'}
                            </td>
                          )
                        })}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </>
        ) : null}
      </div>
    </div>
  )
}
