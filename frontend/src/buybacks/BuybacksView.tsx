import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp, Bell, ChevronRight, Download, RefreshCw, Search } from 'lucide-react'
import { download, events, money, percent, qty, request, stamp, statuses, tender, type Listing, type Offer } from './data'
import Details, { Source } from './Details'
import Review from './Review'
import DiscoveryFeed from './DiscoveryFeed'
import './buybacks.css'

const columns = {
  company: 'Company', status: 'Status', market: 'Market', price: 'Tender price', premium: 'Premium',
  closes: 'Deadline', ratio: 'Acceptance', announced: 'Announced', opens: 'Opens', record_date: 'Record date',
  shares: 'Shares', amount: 'Issue value', tendered: 'Tendered', accepted: 'Accepted', verified: 'Last verified',
}
type Column = keyof typeof columns
const views: Record<string, Column[]> = {
  Overview: ['company', 'status', 'market', 'price', 'premium', 'closes', 'ratio'],
  Calendar: ['company', 'status', 'announced', 'record_date', 'opens', 'closes', 'verified'],
  Results: ['company', 'shares', 'amount', 'tendered', 'accepted', 'ratio', 'verified'],
}
const pageSize = 20
const nowYear = new Date().getFullYear()

function cell(o: Offer, k: Column, open: () => void) {
  switch (k) {
    case 'company': return <button className="bb-issuer" onClick={open}>
      <strong>{o.company}<ChevronRight size={14}/></strong>
      <small>{[o.ticker, o.isin].filter(Boolean).join(' · ')}</small>
      <small>{[o.country, o.quote_venue ?? o.exchange].filter(Boolean).join(' · ')}</small>
    </button>
    case 'status': return <span className={'bb-status ' + o.status}>{statuses[o.status]}</span>
    case 'price': return <>{tender(o)}<small>{o.kind === 'auction' ? 'Auction' : 'Fixed price'}</small></>
    case 'market': return <>{money(o.market, o.currency)}{o.market && <>
      <small>{stamp(o.as_of, o.zone, false)}</small>
      {o.quote_feed === 'daily' && <small>{o.indicative ? 'Indicative' : 'Last trade'}</small>}
    </>}</>
    case 'premium': return <span className={o.premium == null ? '' : o.premium >= 0 ? 'up' : (o.premium_high ?? o.premium) < 0 ? 'down' : ''}>
      {percent(o.premium)}{o.premium_high != null && ' – ' + percent(o.premium_high)}</span>
    case 'ratio': return percent(o.ratio)
    case 'amount': return <>{money(o.amount, o.currency, true)}<small>{o.amount_basis}</small></>
    case 'shares': case 'accepted': case 'tendered': return qty(o[k])
    default: {
      const [date, time] = stamp(k === 'opens' ? o.opens ?? o.opens_on ?? null : o[k], o.zone).split(', ')
      return <>{date}<small>{time}</small></>
    }
  }
}

export default function BuybacksView({userId}: {userId: string}) {
  const [query, search] = useState('')
  const [status, filter] = useState('')
  const [year, chooseYear] = useState('')
  const [kind, chooseKind] = useState('')
  const [view, chooseView] = useState('Overview')
  const [order, sort] = useState<{key: Column, desc: boolean}>({key: 'closes', desc: true})
  const [page, go] = useState(1)
  const [data, set] = useState<Listing>()
  const [error, fail] = useState('')
  const [loading, busy] = useState(true)
  const [revision, refresh] = useState(0)
  const [selected, select] = useState<Offer>()
  const [alerts, showAlerts] = useState(false)
  const [review, showReview] = useState(false)
  const [starting, start] = useState(false)
  const readKey = 'bourse-buyback-alerts-' + userId
  const [seen, mark] = useState(() => {
    try { return Number(localStorage.getItem(readKey)) || 0 }
    catch { return 0 }
  })
  const unread = data?.alerts.filter(a => a.id > seen).length ?? 0
  const params = new URLSearchParams({ q: query, status, kind, page: String(page), size: String(pageSize),
    sort: order.key, desc: String(order.desc), ...(year ? {year} : {}) }).toString()
  const syncing = data?.latest?.outcome === 'running'
  const reload = () => refresh(x => x + 1)

  useEffect(() => {
    const ctl = new AbortController()
    const timer = setTimeout(async () => {
      busy(true); fail('')
      try {
        const list = await request<Listing>('?' + params, {signal: ctl.signal})
        if (!ctl.signal.aborted) set(list)
      } catch (e) {
        if (!ctl.signal.aborted) { set(undefined); fail((e as Error).message) }
      } finally { if (!ctl.signal.aborted) busy(false) }
    }, 220)
    return () => {clearTimeout(timer); ctl.abort()}
  }, [params, revision])
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden) refresh(x => x + 1) }, syncing ? 10000 : 300000)
    return () => clearInterval(timer)
  }, [syncing])

  async function sync() {
    start(true)
    try { await request('/refresh', {method: 'POST'}); reload() }
    catch (e) { fail((e as Error).message) }
    finally { start(false) }
  }
  const changeSort = (key: Column) => { sort({key, desc: key === order.key ? !order.desc : key !== 'company'}); go(1) }
  const Arrow = order.desc ? ArrowDown : ArrowUp
  const pages = Math.ceil((data?.total ?? 0) / pageSize)

  return <div className="view-scroll">
    <div className="view-inner bb" aria-busy={loading}>
      <header className="view-head"><div>
        <h2 className="view-title">Tender buybacks</h2>
        <p className="view-sub">Germany · {data?.last_success ? 'Last synced ' + stamp(data.last_success) : 'No successful sync recorded'}</p>
      </div>
        <div className="bb-actions">
          <button className="rbtn" aria-expanded={alerts} onClick={() => showAlerts(!alerts)}><Bell size={15}/> Alerts {unread > 0 && <b>{unread}</b>}</button>
          <button className="rbtn" disabled={!data?.total || loading} onClick={() => download(params).catch(e => fail(e.message))}><Download size={15}/> CSV</button>
          {data?.admin && <>
            <button className="rbtn" aria-expanded={review} onClick={() => showReview(!review)}>Review</button>
            <button className="rbtn" disabled={starting || syncing} onClick={sync}><RefreshCw size={15}/> Refresh</button>
          </>}
        </div>
      </header>
      {syncing && <p role="status">Checking issuer announcements…</p>}
      {['partial','failed'].includes(data?.latest?.outcome ?? '') && <p role="status">Some sources could not be verified during the latest check. Coverage may be incomplete.</p>}
      {review && data?.admin && <Review done={() => {showReview(false); reload()}}/>}
      {alerts && <section className="bb-box">
        <div className="bb-line"><h3>Recent alerts</h3>{unread > 0 && <button className="mini-btn" onClick={() => {
          const id = data?.alerts[0]?.id ?? 0
          mark(id)
          try { localStorage.setItem(readKey, String(id)) } catch { /* Storage is optional. */ }
        }}>Mark all read</button>}</div>
        {!data?.alerts.length && <p>New offers, openings, closing reminders, changes and results will appear here.</p>}
        {data?.alerts.map(a => <button key={a.id} className="bb-alert" onClick={() => {
          search(a.isin); go(1); filter(''); chooseKind(''); chooseYear(''); showAlerts(false)
        }}><span>{a.id > seen ? '● ' : ''}{a.company} · {events[a.event] ?? a.event}</span><small>{stamp(a.created)}</small></button>)}
      </section>}
      <div className="bb-tools">
        <label className="bb-search"><Search size={16}/><input aria-label="Search buybacks" type="search" maxLength={100}
          placeholder="Company, ticker or ISIN" value={query} onChange={e => {search(e.target.value); go(1)}}/></label>
        <select aria-label="Offer status" value={status} onChange={e => {filter(e.target.value); go(1)}}>
          <option value="">All statuses</option>{Object.entries(statuses).map(([v, name]) => <option value={v} key={v}>{name}</option>)}
        </select>
        <select aria-label="Tender mechanism" value={kind} onChange={e => {chooseKind(e.target.value); go(1)}}>
          <option value="">All tenders</option><option value="fixed">Fixed price</option><option value="auction">Auction</option>
        </select>
        <select aria-label="Offer year" value={year} onChange={e => {chooseYear(e.target.value); go(1)}}>
          <option value="">All years</option>{Array.from({length: nowYear - 2018}, (_, i) => <option key={i}>{nowYear + 1 - i}</option>)}
        </select>
      </div>
      <div className="bb-line">
        <div className="seg-tabs">{Object.keys(views).map(k => <button key={k} className={'seg-tab' + (k === view ? ' active' : '')}
          aria-pressed={k === view} onClick={() => chooseView(k)}>{k}</button>)}</div>
        <div className="bb-actions">
          <select aria-label="Sort offers" value={order.key} onChange={e => changeSort(e.target.value as Column)}>
            {Object.entries(columns).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <button className="mini-btn" aria-label="Reverse order" onClick={() => changeSort(order.key)}><Arrow size={15}/></button>
        </div>
      </div>
      {data?.discovery && <DiscoveryFeed data={data.discovery} />}
      {error && <div role="alert" className="inline-err">{error}<button onClick={reload}>Retry</button></div>}
      {!data && loading ? <div className="view-loading">Loading tenders…</div> : data && !data.items.length ?
        <div className="view-empty">No verified offers match these filters. Check market reports for newly discovered announcements.
          <button className="rbtn" onClick={() => {search(''); chooseKind(''); filter(''); chooseYear(''); go(1)}}>Reset filters</button>
        </div> : data && <div className="table-scroll bb-table">
          <table className="data-table" aria-label="Tender buybacks">
            <thead><tr>{views[view].map(key => <th key={key} aria-sort={order.key !== key ? 'none' : order.desc ? 'descending' : 'ascending'}>
              <button onClick={() => changeSort(key)}>{columns[key]} {order.key === key && <Arrow size={13}/>}</button>
            </th>)}<th>Source</th></tr></thead>
            <tbody>{data.items.map(o => <tr key={o.id}>{views[view].map(k =>
              <td key={k} data-label={columns[k]}>{cell(o, k, () => select(o))}</td>)}
              <td><Source url={o.source} label="Notice"/></td></tr>)}</tbody>
          </table>
        </div>}
      <div className="bb-line">
        <small>{data?.total ?? 0} offers · Select a company for sources and calculator</small>
        {pages > 1 && <div className="bb-actions">
          <button className="mini-btn" disabled={page === 1} onClick={() => go(page-1)}>Previous</button>
          {page} / {pages}<button className="mini-btn" disabled={page >= pages} onClick={() => go(page+1)}>Next</button>
        </div>}
      </div>
      <p className="view-sub">Coverage starts in 2020 and is partial. Times use the offer’s local zone. Premium compares offer terms with the latest available market snapshot, even for completed offers. It is not a guaranteed return. A dash means unavailable or inapplicable.</p>
      {selected && <Details offer={selected} close={() => select(undefined)}/>}
    </div>
  </div>
}
