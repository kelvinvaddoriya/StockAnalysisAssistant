import { Star } from 'lucide-react'
import { useEffect, useState } from 'react'
import {
  fetchMovers,
  fetchScreener,
  formatCompactNumber,
  formatCurrency,
  formatRatio,
  formatSignedPercent,
  type ScreenerRow,
} from '../marketApi'

const PRESETS = [
  { id: 'day_gainers', label: 'Top gainers' },
  { id: 'day_losers', label: 'Top losers' },
  { id: 'most_actives', label: 'Most active' },
  { id: 'undervalued_large_caps', label: 'Undervalued large caps' },
  { id: 'growth_technology_stocks', label: 'Growth tech' },
  { id: 'most_shorted_stocks', label: 'Most shorted' },
  { id: 'screener', label: 'Custom screener' },
] as const

const SECTORS = [
  '',
  'Technology',
  'Healthcare',
  'Financial Services',
  'Consumer Cyclical',
  'Consumer Defensive',
  'Communication Services',
  'Industrials',
  'Energy',
  'Utilities',
  'Real Estate',
  'Basic Materials',
]

type SortField = 'symbol' | 'price' | 'changePercent' | 'marketCap' | 'trailingPE' | 'volume'

export default function MarketsView({
  watchlistTickers,
  onToggleWatchlist,
  onOpenStock,
  onAskTicker,
}: {
  watchlistTickers: Set<string>
  onToggleWatchlist: (symbol: string) => void
  onOpenStock: (symbol: string) => void
  onAskTicker: (symbol: string) => void
}) {
  const [preset, setPreset] = useState<string>('day_gainers')
  const [sector, setSector] = useState('')
  const [minCap, setMinCap] = useState<string>('')
  const [maxPe, setMaxPe] = useState<string>('')
  const [minChange, setMinChange] = useState<string>('')

  const [rows, setRows] = useState<ScreenerRow[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [sortBy, setSortBy] = useState<SortField>('changePercent')
  const [sortAsc, setSortAsc] = useState(false)

  useEffect(() => {
    let cancelled = false
    Promise.resolve()
      .then(() => {
        if (!cancelled) {
          setLoading(true)
          setError('')
        }
        return preset === 'screener'
          ? fetchScreener({
              sector: sector || undefined,
              minCap: minCap ? Number(minCap) : undefined,
              maxPe: maxPe ? Number(maxPe) : undefined,
              minChange: minChange ? Number(minChange) : undefined,
              count: 30,
            })
          : fetchMovers(preset, 30)
      })
      .then(data => {
        if (!cancelled) setRows(data)
      })
      .catch(err => {
        if (!cancelled) {
          setRows([])
          setError(err instanceof Error ? err.message : 'Failed to load market data')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [preset, sector, minCap, maxPe, minChange])

  function handleSort(field: SortField) {
    if (sortBy === field) {
      setSortAsc(a => !a)
    } else {
      setSortBy(field)
      setSortAsc(field === 'symbol')
    }
  }

  const sorted = [...rows].sort((a, b) => {
    const va = a[sortBy]
    const vb = b[sortBy]
    if (va === null || va === undefined) return 1
    if (vb === null || vb === undefined) return -1
    if (typeof va === 'string' && typeof vb === 'string') {
      return sortAsc ? va.localeCompare(vb) : vb.localeCompare(va)
    }
    return sortAsc ? Number(va) - Number(vb) : Number(vb) - Number(va)
  })

  return (
    <div className="view-scroll">
      <div className="view-inner">
        <div className="view-head">
          <div>
            <h2 className="view-title">Markets</h2>
            <p className="view-sub">Track daily movers or filter stocks by sector, valuation and performance.</p>
          </div>
        </div>

        <div className="preset-bar" role="tablist">
          {PRESETS.map(p => (
            <button
              key={p.id}
              type="button"
              role="tab"
              aria-selected={preset === p.id}
              className={`preset-pill${preset === p.id ? ' active' : ''}`}
              onClick={() => {
                setPreset(p.id)
                setSortBy(p.id === 'most_actives' ? 'volume' : 'changePercent')
                setSortAsc(p.id === 'day_losers')
              }}
            >
              {p.label}
            </button>
          ))}
        </div>

        {preset === 'screener' && (
          <div className="screener-filters">
            <label className="filter-item">
              <span>Sector</span>
              <select value={sector} onChange={e => setSector(e.target.value)} className="filter-select">
                {SECTORS.map(s => (
                  <option key={s || 'all'} value={s}>{s || 'All Sectors'}</option>
                ))}
              </select>
            </label>
            <label className="filter-item">
              <span>Min Market Cap</span>
              <select value={minCap} onChange={e => setMinCap(e.target.value)} className="filter-select">
                <option value="">Any</option>
                <option value="1000000000">$1B+</option>
                <option value="10000000000">$10B+</option>
                <option value="50000000000">$50B+</option>
                <option value="100000000000">$100B+</option>
              </select>
            </label>
            <label className="filter-item">
              <span>Max P/E</span>
              <select value={maxPe} onChange={e => setMaxPe(e.target.value)} className="filter-select">
                <option value="">Any</option>
                <option value="15">&lt; 15</option>
                <option value="25">&lt; 25</option>
                <option value="40">&lt; 40</option>
              </select>
            </label>
            <label className="filter-item">
              <span>Min Day Change</span>
              <select value={minChange} onChange={e => setMinChange(e.target.value)} className="filter-select">
                <option value="">Any</option>
                <option value="0">&gt; 0%</option>
                <option value="2">&gt; +2%</option>
                <option value="5">&gt; +5%</option>
              </select>
            </label>
          </div>
        )}

        {error && <div className="inline-err" role="alert">{error}</div>}

        {loading ? (
          <div className="view-loading">Loading market screen…</div>
        ) : sorted.length === 0 ? (
          <div className="view-empty">No stocks matched these filters.</div>
        ) : (
          <div className="table-scroll">
            <table className="data-table market-table">
              <thead>
                <tr>
                  <th style={{ width: 32 }}></th>
                  <th>
                    <button type="button" className="sort-btn" onClick={() => handleSort('symbol')}>
                      Symbol {sortBy === 'symbol' ? (sortAsc ? '↑' : '↓') : ''}
                    </button>
                  </th>
                  <th>Company</th>
                  <th className="num">
                    <button type="button" className="sort-btn" onClick={() => handleSort('price')}>
                      Price {sortBy === 'price' ? (sortAsc ? '↑' : '↓') : ''}
                    </button>
                  </th>
                  <th className="num">
                    <button type="button" className="sort-btn" onClick={() => handleSort('changePercent')}>
                      Change {sortBy === 'changePercent' ? (sortAsc ? '↑' : '↓') : ''}
                    </button>
                  </th>
                  <th className="num">
                    <button type="button" className="sort-btn" onClick={() => handleSort('marketCap')}>
                      Market Cap {sortBy === 'marketCap' ? (sortAsc ? '↑' : '↓') : ''}
                    </button>
                  </th>
                  <th className="num">
                    <button type="button" className="sort-btn" onClick={() => handleSort('trailingPE')}>
                      P/E {sortBy === 'trailingPE' ? (sortAsc ? '↑' : '↓') : ''}
                    </button>
                  </th>
                  <th className="num">
                    <button type="button" className="sort-btn" onClick={() => handleSort('volume')}>
                      Volume {sortBy === 'volume' ? (sortAsc ? '↑' : '↓') : ''}
                    </button>
                  </th>
                  <th className="num"></th>
                </tr>
              </thead>
              <tbody>
                {sorted.map(row => {
                  const starred = watchlistTickers.has(row.symbol)
                  const up = (row.changePercent ?? 0) >= 0
                  return (
                    <tr key={row.symbol}>
                      <td>
                        <button
                          type="button"
                          className={`star-btn${starred ? ' active' : ''}`}
                          onClick={() => onToggleWatchlist(row.symbol)}
                          aria-label={starred ? `Remove ${row.symbol} from watchlist` : `Add ${row.symbol} to watchlist`}
                          title={starred ? 'Remove from watchlist' : 'Add to watchlist'}
                        >
                          <Star size={16} fill={starred ? 'currentColor' : 'none'} />
                        </button>
                      </td>
                      <td>
                        <button type="button" className="ticker-link" aria-label={row.symbol} onClick={() => onOpenStock(row.symbol)}>
                          {row.symbol}<span className="mobile-company">{row.name}</span>
                        </button>
                      </td>
                      <td className="td-name" onClick={() => onOpenStock(row.symbol)}>{row.name}</td>
                      <td className="num">{formatCurrency(row.price)}</td>
                      <td className={`num ${up ? 'up' : 'down'}`}>{formatSignedPercent(row.changePercent)}</td>
                      <td className="num">{formatCompactNumber(row.marketCap)}</td>
                      <td className="num">{formatRatio(row.trailingPE)}</td>
                      <td className="num">{formatCompactNumber(row.volume, '')}</td>
                      <td className="num">
                        <button type="button" className="mini-btn" onClick={() => onAskTicker(row.symbol)}>
                          Ask
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
