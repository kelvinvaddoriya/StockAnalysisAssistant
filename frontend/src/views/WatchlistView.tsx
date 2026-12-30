import { useEffect, useRef, useState } from 'react'
import TickerSearch from '../components/TickerSearch'
import {
  fetchWatchlist,
  fetchStockOverview,
  formatCompactNumber,
  formatCurrency,
  formatRatio,
  formatSignedPercent,
  type WatchlistEntry,
} from '../marketApi'

export default function WatchlistView({
  loadWatchlist = fetchWatchlist,
  onAddTicker,
  onRemoveTicker,
  onOpenStock,
  onBriefWatchlist,
}: {
  loadWatchlist?: typeof fetchWatchlist
  onAddTicker: (symbol: string) => Promise<void>
  onRemoveTicker: (symbol: string) => Promise<void>
  onOpenStock: (symbol: string) => void
  onBriefWatchlist: (tickers: string[]) => void
}) {
  const [entries, setEntries] = useState<WatchlistEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const writing = useRef(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let cancelled = false
    Promise.resolve()
      .then(() => {
        if (!cancelled) {
          setLoading(true)
          setError('')
        }
        return loadWatchlist()
      })
      .then(data => {
        if (!cancelled) setEntries(data)
      })
      .catch(err => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Could not load watchlist')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [loadWatchlist])

  async function changeEntry(sym: string, add: boolean, verify = false) {
    if (loading || writing.current || entries.some(e => e.ticker === sym) === add) return
    writing.current = true
    setSaving(true)
    setError('')
    try {
      if (add) {
        if (verify) await fetchStockOverview(sym)
        await onAddTicker(sym)
        setEntries(await loadWatchlist())
      } else {
        await onRemoveTicker(sym)
        setEntries(prev => prev.filter(e => e.ticker !== sym))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : `Could not update ${sym}`)
    } finally {
      writing.current = false
      setSaving(false)
    }
  }

  return (
    <div className="view-scroll">
      <div className="view-inner">
        <div className="view-head">
          <div>
            <h2 className="view-title">Watchlist</h2>
            <p className="view-sub">Track tickers across sessions and generate a consolidated AI briefing.</p>
          </div>
          {entries.length > 0 && (
            <button
              type="button"
              className="rbtn rbtn-accent"
              onClick={() => onBriefWatchlist(entries.map(e => e.ticker))}
            >
              Brief my watchlist
            </button>
          )}
        </div>

        <div className="view-toolbar">
          <TickerSearch
            onSelect={sym => void changeEntry(sym, true)}
            onUnmatched={sym => void changeEntry(sym, true, true)}
            disabled={loading || saving}
            placeholder="Add ticker to watchlist (e.g. AAPL, NVDA, TSLA)…"
            buttonLabel="Add"
          />
        </div>

        {error && <div className="inline-err" role="alert">{error}</div>}

        {loading ? (
          <div className="view-loading">Loading watchlist quotes…</div>
        ) : entries.length === 0 ? (
          <div className="view-empty">
            Your watchlist is empty. Search above or click ☆ on any stock in Markets or Stock Profile.
          </div>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Company</th>
                  <th className="num">Price</th>
                  <th className="num">Day %</th>
                  <th className="num">Market Cap</th>
                  <th className="num">P/E</th>
                  <th className="num">Target Upside</th>
                  <th className="num"></th>
                </tr>
              </thead>
              <tbody>
                {entries.map(entry => {
                  const q = entry.quote
                  const up = (q?.changePercent ?? 0) >= 0
                  const upside = q?.targetMeanPrice && q?.price
                    ? ((q.targetMeanPrice - q.price) / q.price) * 100
                    : null
                  return (
                    <tr key={entry.ticker}>
                      <td>
                        <button type="button" className="ticker-link" onClick={() => onOpenStock(entry.ticker)}>
                          {entry.ticker}
                        </button>
                      </td>
                      <td className="td-name" onClick={() => onOpenStock(entry.ticker)}>
                        {q?.name ?? 'Unavailable'}
                      </td>
                      <td className="num">{q ? formatCurrency(q.price, q.currency) : '—'}</td>
                      <td className={`num ${up ? 'up' : 'down'}`}>
                        {q ? formatSignedPercent(q.changePercent) : '—'}
                      </td>
                      <td className="num">{formatCompactNumber(q?.marketCap)}</td>
                      <td className="num">{formatRatio(q?.trailingPE)}</td>
                      <td className={`num ${(upside ?? 0) >= 0 ? 'up' : 'down'}`}>
                        {formatSignedPercent(upside)}
                      </td>
                      <td className="num">
                        <button
                          type="button"
                          className="mini-btn"
                          disabled={saving}
                          onClick={() => void changeEntry(entry.ticker, false)}
                        >
                          Remove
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
