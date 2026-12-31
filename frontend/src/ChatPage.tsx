import {
  ArrowLeft, ArrowUpRight, Calculator, ChartCandlestick, ChartNoAxesCombined, ChevronRight,
  CalendarRange, Columns2, Compass, GitCompareArrows, LogOut, MessageSquare, Moon, PanelLeft, Plus,
  Search, Sparkles, Star, Sun, Wallet, X, type LucideIcon,
} from 'lucide-react'
import { useState, useEffect, useCallback, useRef } from 'react'
import { C1Chat, ThemeProvider, useThreadListManager, useThreadManager } from '@thesysai/genui-sdk'
import { supabase, authedFetch } from './supabase'
import { chatProcessMessage, displayAnswer, displayStream } from './chatApi'
import { addToWatchlist, removeFromWatchlist, formatSignedPercent, type WatchlistEntry, type DiscoverStory } from './marketApi'
import { createWatchlistReader } from './watchlistReader'
import SettingsPage from './SettingsPage'
import BuybacksView from './buybacks/BuybacksView'
import MarketsView from './views/MarketsView'
import StockProfileView from './views/StockProfileView'
import CompareView from './views/CompareView'
import WatchlistView from './views/WatchlistView'
import CalculatorsView from './views/CalculatorsView'
import DiscoverView from './views/DiscoverView'
import { formatDate, profileInitials } from './utils'

interface User {
  email: string
  id: string
}

interface Thread {
  thread_id: string
  title: string
  updated_at: string
}


interface Props {
  user: User
  onLogout: () => void
}

function MarketStatus() {
  const [, setTick] = useState(0)

  useEffect(() => {
    const id = window.setInterval(() => setTick(t => t + 1), 60_000)
    return () => window.clearInterval(id)
  }, [])

  const now = new Date()
  const et = new Date(now.toLocaleString('en-US', { timeZone: 'America/New_York' }))
  const day = et.getDay()
  const mins = et.getHours() * 60 + et.getMinutes()
  const isOpen = day >= 1 && day <= 5 && mins >= 570 && mins < 960

  return (
    <div className="market-status">
      <span className={`ms-dot${isOpen ? ' open' : ''}`} />
      <span>{isOpen ? 'US trading hours' : 'Outside US trading hours'}</span>
    </div>
  )
}

// ── ContinuationChat: loads an existing thread AND allows sending new messages ──

function ContinuationChatInner({
  thread,
  processMessage,
  onRetry,
}: {
  thread: Thread
  processMessage: typeof chatProcessMessage
  onRetry: () => void
}) {
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')

  const threadListManager = useThreadListManager({
    fetchThreadList: async () => [{
      threadId: thread.thread_id,
      title: thread.title,
      createdAt: new Date(thread.updated_at),
    }],
    createThread: async () => ({
      threadId: crypto.randomUUID(),
      title: 'New Enquiry',
      createdAt: new Date(),
    }),
    deleteThread: async () => {},
    updateThread: async (t) => t,
    onSwitchToNew: () => {},
    onSelectThread: () => {},
  })

  const threadManager = useThreadManager({
    threadListManager,
    loadThread: async (tid) => {
      try {
        const res = await authedFetch(`/api/chats/${tid}`)
        if (!res.ok) {
          setLoadError('Could not load this enquiry.')
          return []
        }
        const rows: { role: string; content: string }[] = await res.json()
        return rows.map((m, i) => ({
          id: `${tid}-${i}`,
          role: m.role as 'user' | 'assistant',
          content: m.role === 'assistant' ? displayAnswer(m.content) : m.content,
        }))
      } catch {
        setLoadError('Network error while loading this enquiry.')
        return []
      } finally {
        setLoading(false)
      }
    },
    onUpdateMessage: () => {},
    processMessage,
  })

  useEffect(() => {
    threadListManager.selectThread(thread.thread_id)
  }, [thread.thread_id]) // eslint-disable-line react-hooks/exhaustive-deps

  if (loading) {
    return (
      <div className="conversation">
        <div className="view-loading" role="status">Loading enquiry…</div>
      </div>
    )
  }

  if (loadError) {
    return (
      <div className="conversation">
        <div className="chat-error" role="alert">
          <p>{loadError}</p>
          <button type="button" className="rbtn" onClick={onRetry}>Retry</button>
        </div>
      </div>
    )
  }

  return <C1Chat threadManager={threadManager} agentName="Bourse" logoUrl="/favicon.svg" />
}

function ContinuationChat({
  thread,
  processMessage,
}: {
  thread: Thread
  processMessage: typeof chatProcessMessage
}) {
  const [retryKey, setRetryKey] = useState(0)
  return (
    <ContinuationChatInner
      key={`${thread.thread_id}-${retryKey}`}
      thread={thread}
      processMessage={processMessage}
      onRetry={() => setRetryKey(k => k + 1)}
    />
  )
}

// ── DeleteModal ───────────────────────────────────────────────────────────────

function DeleteModal({
  title,
  onConfirm,
  onCancel,
}: {
  title: string
  onConfirm: () => void
  onCancel: () => void
}) {
  const cancelRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    cancelRef.current?.focus()
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCancel()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onCancel])

  return (
    <div className="del-overlay" onClick={onCancel}>
      <div className="del-modal" role="alertdialog" aria-modal="true" aria-labelledby="del-heading" onClick={e => e.stopPropagation()}>
        <div className="del-icon">
          <svg viewBox="0 0 24 24" width="26" height="26" fill="none" aria-hidden="true">
            <path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/>
            <path d="M10 11v5M14 11v5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
          </svg>
        </div>
        <div className="del-body">
          <p className="del-heading" id="del-heading">Delete enquiry</p>
          <p className="del-sub">
            <span className="del-name">"{title}"</span> will be permanently removed.
            This cannot be undone.
          </p>
        </div>
        <div className="del-actions">
          <button ref={cancelRef} type="button" className="del-btn del-btn-cancel" onClick={onCancel}>Cancel</button>
          <button type="button" className="del-btn del-btn-confirm" onClick={onConfirm}>Delete</button>
        </div>
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────────────────────────────

type View = 'chat' | 'discover' | 'markets' | 'buybacks' | 'stock' | 'compare' | 'watchlist' | 'calculators' | 'settings'

const sections: [View, string, LucideIcon][] = [
  ['chat', 'Enquiries', MessageSquare],
  ['discover', 'Discover', Compass],
  ['markets', 'Markets & screener', ChartCandlestick],
  ['buybacks', 'Buybacks', CalendarRange],
  ['stock', 'Stock profile', ChartNoAxesCombined],
  ['compare', 'Compare', GitCompareArrows],
  ['watchlist', 'Watchlist', Star],
  ['calculators', 'DCF & WACC', Calculator],
]
const starterIcons = [ChartCandlestick, GitCompareArrows, Wallet, ChartNoAxesCombined]

const DEFAULT_QUICK_TICKERS = ['AAPL', 'NVDA', 'MSFT', 'TSLA']

function extractPillTickers(text: string): string[] {
  const matches = text.match(/\b[A-Z]{2,5}(?:\.[A-Z]{1,3})?\b/g) ?? []
  const stop = new Set(['VS', 'AND', 'THE', 'FOR', 'NEW', 'WHAT', 'ARE', 'HOW', 'DCF', 'WACC', 'ETF'])
  const out: string[] = []
  for (const m of matches) {
    if (!stop.has(m) && !out.includes(m)) out.push(m)
    if (out.length >= 4) break
  }
  return out
}

interface StarterContext {
  title: string
  description: string
  options: { displayText: string; prompt: string }[]
}

const DEFAULT_STARTERS: StarterContext = {
  title: 'What are you researching?',
  description: 'Ask about a stock, compare companies or explore a market trend.',
  options: [
    { displayText: 'NVIDIA valuation', prompt: 'Give me a full briefing on NVDA including valuation ratios, analyst price targets, and recent news.' },
    { displayText: 'Apple vs. Microsoft', prompt: 'Compare AAPL and MSFT on valuation, margins, free cash flow, and growth.' },
    { displayText: 'Tesla financial health', prompt: 'Analyse TSLA balance sheet, cash flow, and recent news.' },
    { displayText: 'Reliance overview', prompt: 'Pull the current price, trend, and fundamentals for RELIANCE.NS.' },
  ],
}

export default function ChatPage({ user, onLogout }: Props) {
  const [threads, setThreads] = useState<Thread[]>([])
  const [selectedThread, setSelectedThread] = useState<Thread | null>(null)
  const [chatKey, setChatKey] = useState(0)
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth > 820)
  const priorView = useRef<View>('chat')
  const [view, setView] = useState<View>('chat')
  const [activeTicker, setActiveTicker] = useState('AAPL')
  const [drawerTicker, setDrawerTicker] = useState<string | null>(null)
  const [drawerInput, setDrawerInput] = useState('')
  const [compareTickers, setCompareTickers] = useState<string[]>(['AAPL', 'MSFT'])
  const [watchlistTickers, setWatchlistTickers] = useState<Set<string>>(() => new Set())
  const [quotes, setQuotes] = useState<WatchlistEntry[]>([])
  const [writeError, setWriteError] = useState('')
  const [mobile, setMobile] = useState(() => window.innerWidth <= 820)
  const menuButton = useRef<HTMLButtonElement>(null)
  const closeMenu = useRef<HTMLButtonElement>(null)
  const [starterContext, setStarterContext] = useState<StarterContext>(DEFAULT_STARTERS)
  const [theme, setTheme] = useState<'dark' | 'light'>(() => {
    return (localStorage.getItem('bourse-theme') as 'dark' | 'light') ?? 'dark'
  })
  const [displayName, setDisplayName] = useState('')
  const [avatarUrl, setAvatarUrl] = useState(
    () => localStorage.getItem(`bourse-avatar-${user.id}`) ?? '',
  )
  const [pendingDelete, setPendingDelete] = useState<Thread | null>(null)
  const [deleteError, setDeleteError] = useState('')

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    localStorage.setItem('bourse-theme', theme)
  }, [theme])

  // load saved display name on mount
  useEffect(() => {
    let active = true
    supabase.auth.getUser().then(({ data }) => {
      if (active) setDisplayName(data.user?.user_metadata?.display_name ?? '')
    })
    return () => { active = false }
  }, [user.id])

  useEffect(() => {
    const media = window.matchMedia('(max-width: 820px)')
    const update = () => {
      setMobile(media.matches)
      setSidebarOpen(!media.matches)
    }
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    if (mobile && sidebarOpen) closeMenu.current?.focus()
    function dismiss(event: KeyboardEvent) {
      if (event.key !== 'Escape' || pendingDelete) return
      if (mobile && sidebarOpen) {
        setSidebarOpen(false)
        menuButton.current?.focus()
      } else if (drawerTicker) setDrawerTicker(null)
    }
    window.addEventListener('keydown', dismiss)
    return () => window.removeEventListener('keydown', dismiss)
  }, [mobile, sidebarOpen, drawerTicker, pendingDelete])

  function toggleTheme() {
    setTheme(t => t === 'dark' ? 'light' : 'dark')
  }

  const fetchThreads = useCallback(async () => {
    try {
      const res = await authedFetch('/api/chats')
      if (res.ok) setThreads(await res.json())
    } catch {
      // keep existing sidebar list on transient network error
    }
  }, [])

  useEffect(() => {
    let active = true
    authedFetch('/api/chats')
      .then(res => (res.ok ? res.json() : null))
      .then(data => { if (active && data) setThreads(data) })
      .catch(() => {})
    const onVisibility = () => {
      if (!document.hidden) void fetchThreads()
    }
    document.addEventListener('visibilitychange', onVisibility)
    const id = window.setInterval(() => {
      if (!document.hidden) void fetchThreads()
    }, 60_000)
    return () => {
      active = false
      document.removeEventListener('visibilitychange', onVisibility)
      window.clearInterval(id)
    }
  }, [fetchThreads])

  const [watchlist] = useState(createWatchlistReader)
  const loadWatchlist = useCallback(async () => {
    const items = await watchlist.load()
    setQuotes(items)
    setWatchlistTickers(new Set(items.map(i => i.ticker)))
    return items
  }, [watchlist])

  useEffect(() => {
    void Promise.resolve().then(loadWatchlist).catch(() => {})
  }, [loadWatchlist])

  // The markets table, drawer and profile can all star the same ticker.
  const pendingWrites = useRef(new Map<string, Promise<void>>())
  const updateWatchlist = useCallback((sym: string, add: boolean) => {
    const clean = sym.trim().toUpperCase()
    const pending = pendingWrites.current.get(clean)
    if (pending) return pending
    if (!clean || watchlistTickers.has(clean) === add) return Promise.resolve()
    const write = (add ? addToWatchlist(clean) : removeFromWatchlist(clean))
      .then(result => {
        if (!result.ok) throw new Error('Watchlist is temporarily unavailable.')
        watchlist.invalidate()
        setWatchlistTickers(prev => {
          const next = new Set(prev)
          if (add) next.add(clean)
          else next.delete(clean)
          return next
        })
      })
      .finally(() => pendingWrites.current.delete(clean))
    pendingWrites.current.set(clean, write)
    return write
  }, [watchlistTickers, watchlist])

  const addWatchlistTicker = useCallback((sym: string) => updateWatchlist(sym, true), [updateWatchlist])
  const removeWatchlistTicker = useCallback((sym: string) => updateWatchlist(sym, false), [updateWatchlist])

  const toggleWatchlist = useCallback((sym: string) => {
    const clean = sym.trim().toUpperCase()
    setWriteError('')
    const change = watchlistTickers.has(clean) ? removeWatchlistTicker : addWatchlistTicker
    void change(clean).catch(() => setWriteError(`Could not update ${clean}. Please try again.`))
  }, [watchlistTickers, addWatchlistTicker, removeWatchlistTicker])

  const handleProcessMessage = useCallback(async (
    args: Parameters<typeof chatProcessMessage>[0],
  ) => {
    const res = await chatProcessMessage(args)
    window.setTimeout(fetchThreads, 1500)
    window.setTimeout(fetchThreads, 5000)
    return displayStream(res)
  }, [fetchThreads])

  function closeSidebarOnMobile() {
    if (window.matchMedia('(max-width: 820px)').matches) {
      setSidebarOpen(false)
    }
  }

  function openThread(thread: Thread) {
    setDeleteError('')
    setDrawerTicker(null)
    setView('chat')
    setSelectedThread(thread)
    closeSidebarOnMobile()
  }

  function closeThread() {
    setSelectedThread(null)
  }

  function deleteThread(e: React.MouseEvent, thread: Thread) {
    e.stopPropagation()
    setDeleteError('')
    setPendingDelete(thread)
  }

  async function confirmDelete() {
    if (!pendingDelete) return
    const target = pendingDelete
    setDeleteError('')
    try {
      const res = await authedFetch(`/api/chats/${target.thread_id}`, { method: 'DELETE' })
      const body = res.ok ? await res.json().catch(() => null) : null
      if (!res.ok || body?.ok === false) {
        setDeleteError('Could not delete enquiry. Please try again.')
        setPendingDelete(null)
        return
      }
      setThreads(prev => prev.filter(t => t.thread_id !== target.thread_id))
      if (selectedThread?.thread_id === target.thread_id) closeThread()
    } catch {
      setDeleteError('Could not delete enquiry. Please try again.')
    }
    setPendingDelete(null)
  }

  function newChat() {
    setDeleteError('')
    setDrawerTicker(null)
    setStarterContext(DEFAULT_STARTERS)
    setView('chat')
    closeThread()
    setChatKey(k => k + 1)
    window.setTimeout(fetchThreads, 1000)
    closeSidebarOnMobile()
  }

  function navigateTo(nextView: View) {
    if (nextView === 'settings' && view !== 'settings') priorView.current = view
    setView(nextView)
    closeSidebarOnMobile()
  }

  function openStock(symbol: string) {
    setActiveTicker(symbol.trim().toUpperCase())
    setView('stock')
    closeSidebarOnMobile()
  }

  function openCompareWith(symbol: string) {
    const clean = symbol.trim().toUpperCase()
    setCompareTickers(prev => {
      if (prev.includes(clean)) return prev
      return [clean, ...prev].slice(0, 4)
    })
    setView('compare')
    closeSidebarOnMobile()
  }

  function askBourse(ctx: StarterContext) {
    setDrawerTicker(null)
    setStarterContext(ctx)
    setSelectedThread(null)
    setView('chat')
    setChatKey(k => k + 1)
    closeSidebarOnMobile()
  }

  function askTicker(symbol: string) {
    const clean = symbol.trim().toUpperCase()
    askBourse({
      title: `Briefing: ${clean}`,
      description: `Choose an analysis angle or type your own question about ${clean}.`,
      options: [
        { displayText: `Full investment briefing on ${clean}`, prompt: `Give me a complete briefing on ${clean}: price trend, valuation, financials, analyst targets, and recent news.` },
        { displayText: `${clean} financial health & cash flow`, prompt: `Analyse ${clean}'s income statement, balance sheet, debt, and free cash flow.` },
        { displayText: `${clean} Wall Street targets & news`, prompt: `What are Wall Street analyst price targets, consensus ratings, and recent news for ${clean}?` },
      ],
    })
  }

  function askCompare(tickers: string[]) {
    const list = tickers.join(', ')
    askBourse({
      title: `Compare ${tickers.join(' vs ')}`,
      description: 'Run a side-by-side AI analyst comparison or ask a follow-up.',
      options: [
        { displayText: `Compare ${tickers.join(' vs ')}`, prompt: `Compare ${list} across valuation, growth, margins, balance sheet strength, and analyst targets.` },
      ],
    })
  }

  function briefWatchlist(tickers: string[]) {
    const list = tickers.slice(0, 8).join(', ')
    askBourse({
      title: 'Watchlist Briefing',
      description: `AI desk summary for ${list}.`,
      options: [
        { displayText: `Brief my watchlist (${list})`, prompt: `Give me a concise market and news briefing on my watchlist: ${list}.` },
      ],
    })
  }

  function askDiscoverFollowUp(story: DiscoverStory, prompt: string) {
    const first = story.tickers[0]
    askBourse({
      title: story.title,
      description: `Follow-up context: ${story.provider}`,
      options: [
        { displayText: prompt, prompt },
        ...story.relatedQuestions.filter(q => q !== prompt).slice(0, 2).map(q => ({ displayText: q, prompt: q })),
      ],
    })
    if (first && window.innerWidth > 1024) setDrawerTicker(first)
  }

  function handleDrawerLookup(e: React.FormEvent) {
    e.preventDefault()
    const clean = drawerInput.trim().toUpperCase()
    if (!clean) return
    setDrawerTicker(clean)
    setDrawerInput('')
  }

  function handleLogout() {
    onLogout()
  }

  function handleProfileSave(name: string, avatar: string) {
    setDisplayName(name)
    setAvatarUrl(avatar)
  }

  const initials = profileInitials(displayName, user.email)
  const threadTitle = selectedThread?.title ?? 'New enquiry'
  const topbarMeta: Record<View, { eyebrow: string; title: string }> = {
    chat: { eyebrow: 'Research', title: threadTitle },
    discover: { eyebrow: 'Briefings', title: 'Discover' },
    markets: { eyebrow: 'Research', title: 'Markets & screener' },
    buybacks: { eyebrow: 'Research', title: 'Buybacks' },
    stock: { eyebrow: 'Stock Profile', title: activeTicker || 'Lookup' },
    compare: { eyebrow: 'Research', title: 'Compare Stocks' },
    watchlist: { eyebrow: 'Portfolio', title: 'Watchlist' },
    calculators: { eyebrow: 'Models', title: 'DCF & WACC' },
    settings: { eyebrow: 'Account', title: 'Settings' },
  }
  const { eyebrow: topbarEyebrow, title: topbarTitle } = topbarMeta[view]
  const suggestedTickers = (() => {
    const fromContext = extractPillTickers(`${threadTitle} ${starterContext.title}`)
    if (fromContext.length > 0) return fromContext
    const fromWatchlist = Array.from(watchlistTickers).slice(0, 4)
    return fromWatchlist.length > 0 ? fromWatchlist : DEFAULT_QUICK_TICKERS
  })()

  return (
    <ThemeProvider mode={theme}>
      <div className={`app${sidebarOpen ? '' : ' sidebar-collapsed'}`}>

        {/* SIDEBAR */}
        <aside id="workspace-menu" inert={!sidebarOpen || !!pendingDelete} className={`sidebar${sidebarOpen ? ' open' : ' closed'}`}>
          <div className="brand">
            <img src="/favicon.svg" width="30" height="30" alt="" />
            <span className="brand-word">Bourse</span>
            {mobile && <button className="icon-btn" ref={closeMenu} aria-label="Close navigation" onClick={() => {
              setSidebarOpen(false)
              menuButton.current?.focus()
            }}><X size={18} /></button>}
          </div>
          <button className="new-chat" onClick={newChat}>
            <Plus size={17} /> New enquiry
          </button>
          <nav className="side-nav" aria-label="Workspace sections">
            {sections.map(([id, label, Icon]) => (
              <button
                key={id}
                type="button"
                aria-current={view === id ? 'page' : undefined}
                className={`side-nav-btn${view === id ? ' active' : ''}`}
                onClick={() => navigateTo(id)}
              >
                <Icon size={17} aria-hidden />
                {label}
                {id === 'watchlist' && <span className="nav-count">{watchlistTickers.size}</span>}
              </button>
            ))}
          </nav>

          <div className="side-section">
            <div className="side-label">Recent enquiries</div>
            {deleteError && <div className="hist-error" role="alert">{deleteError}</div>}
            <ul className="hist">
              {threads.length === 0 && (
                <li className="hist-empty">No past enquiries yet</li>
              )}
              {threads.map(t => (
                <li
                  key={t.thread_id}
                  className={`hist-item${selectedThread?.thread_id === t.thread_id ? ' active' : ''}`}
                >
                  <button
                    type="button"
                    className="hist-item-btn"
                    onClick={() => openThread(t)}
                  >
                    <span className="hist-title">{t.title}</span>
                    <span className="hist-time">{formatDate(t.updated_at)}</span>
                  </button>
                  <button
                    type="button"
                    className="hist-delete"
                    onClick={(e) => deleteThread(e, t)}
                    title="Delete enquiry"
                    aria-label={`Delete enquiry "${t.title}"`}
                  >
                    <svg viewBox="0 0 16 16" width="13" height="13" fill="none" aria-hidden="true">
                      <path d="M2 4h12M6 4V2.5h4V4M13 4l-.75 9.5H3.75L3 4" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/>
                      <path d="M6.5 7.5v4M9.5 7.5v4" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
                    </svg>
                  </button>
                </li>
              ))}
            </ul>
          </div>

          <div className="side-foot">
            <MarketStatus />
            <div className="user-row">
              <button className="user-row-main" onClick={() => navigateTo('settings')}>
                <div className="avatar">
                  {avatarUrl
                    ? <img src={avatarUrl} alt="" className="avatar-img" />
                    : initials
                  }
                </div>
                <div className="user-row-text">
                  <div className="user-name">{displayName || user.email}</div>
                  <div className="user-plan">Account &amp; settings</div>
                </div>
              </button>
              <button className="logout-small" onClick={handleLogout} title="Sign out" aria-label="Sign out"><LogOut size={16} /></button>
            </div>
            <p className="side-legal">
              For information only, not investment advice.{' '}
              <a href="/terms" target="_blank" rel="noopener">Terms</a>
              {' · '}
              <a href="/privacy" target="_blank" rel="noopener">Privacy</a>
            </p>
          </div>
        </aside>

        {/* MAIN */}
        <main className="main" inert={!!pendingDelete || (mobile && sidebarOpen)}>
          <header className="topbar">
            <button
              className="icon-btn"
              onClick={() => setSidebarOpen(s => !s)}
              ref={menuButton} aria-controls="workspace-menu" aria-expanded={sidebarOpen} aria-label="Toggle sidebar"
            >
              <PanelLeft size={18} />
            </button>

            <div className="thread-title">
              <span className="thread-eyebrow">{topbarEyebrow}</span><ChevronRight size={14} aria-hidden />
              <h1>{topbarTitle}</h1>
            </div>

            <div className="top-actions">
              {view === 'settings' ? (
                <button className="rbtn rbtn-ghost" onClick={() => navigateTo(priorView.current)}>
                  <ArrowLeft size={15} /> Back
                </button>
              ) : selectedThread && view === 'chat' ? (
                <button className="rbtn rbtn-ghost" onClick={newChat}>
                  <Plus size={15} /> New enquiry
                </button>
              ) : null}
              <button className="theme-toggle" onClick={toggleTheme} aria-label="Toggle theme" title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}>
                {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
              </button>
            </div>
          </header>
          {writeError && <div role="alert" className="inline-err">{writeError}
            <button type="button" aria-label="Dismiss error" onClick={() => setWriteError('')}><X size={16} /></button>
          </div>}

          {view === 'settings' ? (
            <SettingsPage
              user={user}
              displayName={displayName}
              avatarUrl={avatarUrl}
              onSave={handleProfileSave}
            />
          ) : view === 'discover' ? (
            <DiscoverView
              onOpenStock={openStock}
              onAskFollowUp={askDiscoverFollowUp}
            />
          ) : view === 'buybacks' ? (
            <BuybacksView userId={user.id}/>
          ) : view === 'markets' ? (
            <MarketsView
              watchlistTickers={watchlistTickers}
              onToggleWatchlist={toggleWatchlist}
              onOpenStock={openStock}
              onAskTicker={askTicker}
            />
          ) : view === 'stock' ? (
            <StockProfileView
              key={activeTicker}
              ticker={activeTicker}
              watchlistTickers={watchlistTickers}
              onSelectTicker={openStock}
              onToggleWatchlist={toggleWatchlist}
              onCompare={openCompareWith}
              onAskBourse={askTicker}
            />
          ) : view === 'compare' ? (
            <CompareView
              initialTickers={compareTickers}
              onOpenStock={openStock}
              onAskCompare={askCompare}
            />
          ) : view === 'watchlist' ? (
            <WatchlistView
              loadWatchlist={loadWatchlist}
              onAddTicker={addWatchlistTicker}
              onRemoveTicker={removeWatchlistTicker}
              onOpenStock={openStock}
              onBriefWatchlist={briefWatchlist}
            />
          ) : view === 'calculators' ? (
            <CalculatorsView />
          ) : (
            <div className="chat-split">
              <div className="chat-main-col">
                <div className="chat-research-bar">
                  <span className="chat-research-label">Quick look</span>
                  <div className="chat-research-pills">
                    {suggestedTickers.map(sym => {
                      const move = quotes.find(row => row.ticker === sym)?.quote?.changePercent
                      return (
                        <button
                          key={sym}
                          type="button"
                          className={`preset-pill${drawerTicker === sym ? ' active' : ''}`}
                          onClick={() => setDrawerTicker(cur => (cur === sym ? null : sym))}
                        >
                          {sym}
                          {move != null && <span className={move >= 0 ? 'up' : 'down'}>{formatSignedPercent(move)}</span>}
                        </button>
                      )
                    })}
                  </div>
                  <form onSubmit={handleDrawerLookup} className="chat-drawer-form">
                    <Search size={15} aria-hidden />
                    <input
                      type="text"
                      className="chat-drawer-input"
                      placeholder="Ticker"
                      value={drawerInput}
                      onChange={e => setDrawerInput(e.target.value)}
                      maxLength={15}
                      aria-label="Open ticker in research drawer"
                    />
                    <button aria-label="Look up ticker" disabled={!drawerInput.trim()}><ArrowUpRight size={16} /></button>
                  </form>
                  <button
                    type="button"
                    className="mini-btn pane-toggle"
                    aria-label={drawerTicker ? 'Close panel' : 'Open panel'}
                    onClick={() => setDrawerTicker(cur => (cur ? null : suggestedTickers[0] ?? 'AAPL'))}
                  >
                    <Columns2 size={16} /><span>{drawerTicker ? 'Close panel' : 'Open panel'}</span>
                  </button>
                </div>

                <div className="c1chat-wrap">
                  {selectedThread ? (
                    <ContinuationChat
                      key={selectedThread.thread_id}
                      thread={selectedThread}
                      processMessage={handleProcessMessage}
                    />
                  ) : (
                    <C1Chat
                      key={chatKey}
                      logoUrl="/favicon.svg"
                      agentName="Bourse"
                      processMessage={handleProcessMessage}
                      welcomeMessage={{
                        title: starterContext.title,
                        description: starterContext.description,
                      }}
                      conversationStarters={{
                        variant: 'short',
                        options: starterContext.options.map((option, i) => {
                          const Icon = starterContext === DEFAULT_STARTERS ? starterIcons[i] : Sparkles
                          return { ...option, icon: <Icon size={17} /> }
                        }),
                      }}
                    />
                  )}
                </div>
              </div>

              {drawerTicker && (
                <aside className="chat-drawer" aria-label="Stock research drawer">
                  <StockProfileView
                    compact
                    key={drawerTicker}
                    ticker={drawerTicker}
                    watchlistTickers={watchlistTickers}
                    onSelectTicker={sym => setDrawerTicker(sym)}
                    onToggleWatchlist={toggleWatchlist}
                    onCompare={openCompareWith}
                    onAskBourse={askTicker}
                    onExpandFull={() => openStock(drawerTicker)}
                    onCloseDrawer={() => setDrawerTicker(null)}
                  />
                </aside>
              )}
            </div>
          )}
        </main>

        {sidebarOpen && (
          <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} />
        )}

        {pendingDelete && (
          <DeleteModal
            title={pendingDelete.title}
            onConfirm={confirmDelete}
            onCancel={() => setPendingDelete(null)}
          />
        )}
      </div>
    </ThemeProvider>
  )
}
