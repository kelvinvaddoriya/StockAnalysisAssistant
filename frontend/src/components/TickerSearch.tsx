import { useEffect, useRef, useState } from 'react'
import { searchTickers, type SearchResult } from '../marketApi'

export default function TickerSearch({
  onSelect,
  placeholder = 'Search ticker or company (e.g. AAPL, NVDA, RELIANCE.NS)…',
  buttonLabel = 'Go',
  initialValue = '',
}: {
  onSelect: (symbol: string) => void
  placeholder?: string
  buttonLabel?: string
  initialValue?: string
}) {
  const [query, setQuery] = useState(initialValue)
  const [results, setResults] = useState<SearchResult[]>([])
  const [open, setOpen] = useState(false)
  const [activeIdx, setActiveIdx] = useState(-1)
  const wrapRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const trimmed = query.trim()
    if (!trimmed) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      searchTickers(trimmed, 8)
        .then(items => {
          if (!cancelled) {
            setResults(items)
            setOpen(items.length > 0)
            setActiveIdx(-1)
          }
        })
        .catch(() => {
          if (!cancelled) setResults([])
        })
    }, 250)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [query])

  useEffect(() => {
    function onDocClick(e: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [])

  function commit(symbol: string) {
    const clean = symbol.trim().toUpperCase()
    if (!clean) return
    setQuery(clean)
    setOpen(false)
    setResults([])
    onSelect(clean)
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'ArrowDown' && results.length > 0) {
      e.preventDefault()
      setOpen(true)
      setActiveIdx(i => (i + 1) % results.length)
    } else if (e.key === 'ArrowUp' && results.length > 0) {
      e.preventDefault()
      setOpen(true)
      setActiveIdx(i => (i <= 0 ? results.length - 1 : i - 1))
    } else if (e.key === 'Escape') {
      setOpen(false)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      if (open && activeIdx >= 0 && results[activeIdx]) {
        commit(results[activeIdx].symbol)
      } else {
        commit(query)
      }
    }
  }

  return (
    <div className="ticker-search" ref={wrapRef}>
      <div className="ticker-search-row">
        <input
          type="text"
          className="ticker-search-input"
          value={query}
          onChange={e => {
            const next = e.target.value
            setQuery(next)
            if (!next.trim()) {
              setResults([])
              setOpen(false)
            }
          }}
          onFocus={() => results.length > 0 && setOpen(true)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          aria-label="Search stock ticker"
          maxLength={40}
        />
        <button
          type="button"
          className="rbtn ticker-search-btn"
          onClick={() => commit(query)}
        >
          {buttonLabel}
        </button>
      </div>
      {open && results.length > 0 && (
        <ul className="ticker-search-menu" role="listbox">
          {results.map((r, i) => (
            <li key={r.symbol} role="option" aria-selected={i === activeIdx}>
              <button
                type="button"
                className={`ticker-search-item${i === activeIdx ? ' active' : ''}`}
                onClick={() => commit(r.symbol)}
              >
                <span className="ts-sym">{r.symbol}</span>
                {r.quoteType && <span className="ts-type">{r.quoteType}</span>}
                <span className="ts-name">{r.name}</span>
                <span className="ts-exch">{r.exchange}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
