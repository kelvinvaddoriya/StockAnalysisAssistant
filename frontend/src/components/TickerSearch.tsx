import { useEffect, useId, useRef, useState } from 'react'
import { searchTickers, type SearchResult } from '../marketApi'

export default function TickerSearch({
  onSelect,
  placeholder = 'Search ticker or company (e.g. AAPL, NVDA, RELIANCE.NS)…',
  buttonLabel = 'Go',
  initialValue = '',
  clearOnSelect = false,
  disabled = false,
  onUnmatched,
}: {
  onSelect: (symbol: string) => void
  placeholder?: string
  buttonLabel?: string
  initialValue?: string
  clearOnSelect?: boolean
  disabled?: boolean
  onUnmatched?: (symbol: string) => void
}) {
  const dismissed = useRef(false)
  const listId = useId()
  const requireMatch = Boolean(onUnmatched)
  const [query, setQuery] = useState(initialValue)
  const [searched, setSearched] = useState(false)
  const [results, setResults] = useState<SearchResult[]>([])
  const [open, setOpen] = useState(false)
  const [activeIdx, setActiveIdx] = useState(-1)
  const wrapRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const trimmed = query.trim()
    if (!trimmed || trimmed === initialValue) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      searchTickers(trimmed, 8)
        .then(items => {
          if (!cancelled) {
            setSearched(true)
            setResults(items)
            setOpen(items.length > 0 && !dismissed.current)
            setActiveIdx(-1)
          }
        })
        .catch(() => {
          if (!cancelled) {
            setSearched(true)
            setResults([])
          }
        })
    }, 250)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [query, initialValue])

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
    if (!clean || disabled) return
    dismissed.current = true
    setQuery(clearOnSelect ? '' : clean)
    setSearched(false)
    setOpen(false)
    setResults([])
    onSelect(clean)
  }

  const exact = results.some(r => r.symbol === query.trim().toUpperCase())
  const needsSelection = requireMatch && !exact && (!searched || results.length > 0)

  function submit() {
    if (needsSelection) {
      setOpen(true)
      return
    }
    if (onUnmatched && !results.length) {
      onUnmatched(query.trim().toUpperCase())
      return
    }
    commit(query)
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
    } else if (e.key === 'Escape' && open) {
      dismissed.current = true
      e.stopPropagation()
      setOpen(false)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      if (open && activeIdx >= 0 && results[activeIdx]) {
        commit(results[activeIdx].symbol)
      } else {
        submit()
      }
    }
  }

  return (
    <div className="ticker-search" ref={wrapRef} onBlur={e => {
      if (!e.currentTarget.contains(e.relatedTarget)) { dismissed.current = true; setOpen(false) }
    }}>
      <div className="ticker-search-row">
        <input
          type="text"
          className="ticker-search-input"
          disabled={disabled}
          value={query}
          onChange={e => {
            dismissed.current = false
            const next = e.target.value
            setQuery(next)
            setSearched(false)
            setResults([])
            setActiveIdx(-1)
            setOpen(false)
          }}
          onFocus={() => { dismissed.current = false; setOpen(results.length > 0) }}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          aria-label="Search stock ticker"
          role="combobox"
          aria-expanded={open && results.length > 0}
          aria-autocomplete="list"
          aria-controls={open && results.length > 0 ? listId : undefined}
          aria-activedescendant={open && activeIdx >= 0 ? `${listId}-${activeIdx}` : undefined}
          maxLength={40}
        />
        <button
          type="button"
          className="rbtn ticker-search-btn"
          disabled={disabled || !query.trim() || (needsSelection && !results.length)}
          onClick={submit}
        >
          {needsSelection && results.length ? 'Choose ticker' : buttonLabel}
        </button>
      </div>
      {requireMatch && searched && !results.length && (
        <div role="status">No suggestions. Add will check the exact ticker.</div>
      )}
      {!disabled && open && results.length > 0 && (
        <ul id={listId} className="ticker-search-menu" role="listbox">
          {results.map((r, i) => (
            <li id={`${listId}-${i}`} key={r.symbol} role="option" aria-selected={i === activeIdx}>
              <button
                type="button"
                className={`ticker-search-item${i === activeIdx ? ' active' : ''}`}
                tabIndex={-1}
                onMouseDown={e => e.preventDefault()}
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
