import { X } from 'lucide-react'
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
            <p className="view-sub">Follow your saved stocks and get a briefing on the whole list.</p>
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
          <TickerSearch clearOnSelect
            onSelect={sym => void changeEntry(sym, true)}
            onUnmatched={sym => void changeEntry(sym, true, true)}
            disabled={loading || saving}
            placeholder="Find a stock to add…"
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
            <table className="data-table watch-table">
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
                  const movement = q?.changePercent == null ? '' : q.changePercent >= 0 ? 'up' : 'down'
                  const target = q?.targetMeanPrice ?? q?.nasdaqOneYearTarget
                  const upside = target && q?.price
                    ? ((target - q.price) / q.price) * 100
                    : null
                  return (
                    <tr key={entry.ticker}>
                      <td>
                        <button type="button" className="ticker-link" aria-label={entry.ticker} onClick={() => onOpenStock(entry.ticker)}>
                          {entry.ticker}<span className="mobile-company">{q?.name ?? 'Unavailable'}</span>
                        </button>
                      </td>
                      <td className="td-name" onClick={() => onOpenStock(entry.ticker)}>
                        {q?.name ?? 'Unavailable'}
                      </td>
                      <td className="num">{q ? formatCurrency(q.price, q.currency) : '—'}</td>
                      <td className={`num ${movement}`}>
                        {q ? formatSignedPercent(q.changePercent) : '—'}
                      </td>
                      <td className="num"><span className="mobile-metric">Market cap</span>{formatCompactNumber(q?.marketCap)}</td>
                      <td className="num"><span className="mobile-metric">P/E</span>{formatRatio(q?.trailingPE)}</td>
                      <td className={`num ${upside == null ? '' : upside >= 0 ? 'up' : 'down'}`}>
                        <span className="mobile-metric">Target upside</span>{formatSignedPercent(upside)}
                        {q?.nasdaqOneYearTarget && !q.targetMeanPrice && <sup>*</sup>}
                      </td>
                      <td className="num">
                        <button
                          type="button"
                          className="mini-btn remove-stock" title={`Remove ${entry.ticker}`}
                          disabled={saving}
                          onClick={() => void changeEntry(entry.ticker, false)}
                        >
                          <X size={15} aria-hidden /><span>Remove</span>
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {entries.some(({ quote }) => quote?.nasdaqOneYearTarget && !quote.targetMeanPrice) && (
          <p className="view-sub">* Based on Nasdaq’s one-year target. Other targets use Yahoo’s analyst average.</p>
        )}
      </div>
    </div>
  )
}
