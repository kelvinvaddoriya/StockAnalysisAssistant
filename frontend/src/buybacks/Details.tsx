import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, X } from 'lucide-react'
import { estimate, money, percent, qty, request, stamp, statuses, tender, type Offer, type Version } from './data'

export function Source({ url, label = 'Official notice' }: {url: string, label?: string}) {
  if (!url.startsWith('https://')) return null
  return <a className="bb-link" href={url} target="_blank" rel="noopener noreferrer">{label} <ArrowUpRight size={13} /></a>
}

function Calculator({ offer: o }: {offer: Offer}) {
  const labels = ['Shares purchased', 'Purchase price', 'Tender price', 'Assumed acceptance (%)', 'Exit price of remaining shares', 'Total transaction costs']
  const [values, set] = useState(['', String(o.market ?? ''), String(o.final_price ?? o.price ?? ''), '', '', '0'])
  const [count, cost, bid, ratio, exit, fees] = values.map(x => x === '' ? NaN : Number(x))
  const result = estimate(count, cost, bid, ratio, ratio === 100 ? 0 : exit, fees)
  const outside = o.price != null && (bid < o.price || bid > (o.high ?? o.price))
  return <section className="bb-box">
    <h3>Tender calculator · {o.currency}</h3>
    <p>Model a hypothetical trade. A premium does not guarantee a profit. Actual allocations may be rounded or prioritised.</p>
    <div className="bb-grid">{labels.map((label, i) => <label key={label}>{label}
      <input type="number" min={i === 0 ? 1 : 0} step={i === 0 ? 1 : 'any'} max={i === 3 ? 100 : undefined}
        disabled={i === 4 && ratio === 100} value={values[i]} placeholder="Enter value"
        onChange={e => set(values.map((v, j) => i === j ? e.target.value : v))} />
    </label>)}</div>
    {outside && <p role="status">Your scenario uses a price outside the announced range.</p>}
    {result ? <div aria-live="polite">
      <dl className="bb-metrics">
        <div><dt>Estimated profit / loss</dt><dd className={result.profit < 0 ? 'down' : 'up'}>{money(result.profit, o.currency)}</dd></div>
        <div><dt>Estimated ROI</dt><dd>{percent(result.roi)}</dd></div>
        <div><dt>Break-even exit price</dt><dd>{result.breakEven == null ? 'No shares left' :
          result.breakEven <= 0 ? 'Covered by tender' : money(result.breakEven, o.currency)}</dd></div>
        <div><dt>Break-even purchase price</dt><dd>{money(result.maxCost, o.currency)}</dd></div>
      </dl>
      <p>Based on {qty(result.accepted)} expected accepted shares. ROI uses purchase value plus costs. Taxes are excluded.</p>
    </div> : <p>Enter whole shares, positive prices, acceptance from 0 to 100%, and nonnegative costs and exit price.</p>}
  </section>
}

export default function Details({ offer: o, close }: {offer: Offer, close: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [history, setHistory] = useState<Version[]>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    const c = new AbortController()
    request<Version[]>('/' + o.id + '/history', {signal: c.signal}).then(setHistory)
      .catch(() => { if (!c.signal.aborted) setFailed(true) })
    return () => { c.abort(); modal.close() }
  }, [o.id])
  const metrics = [
    [o.indicative ? 'Indicative price' : 'Market price', money(o.market, o.currency)], ['Offer price', tender(o)],
    ['Premium vs quoted price', percent(o.premium) + (o.premium_high != null ? ' – ' + percent(o.premium_high) : '')],
    ['Settlement price', money(o.final_price ?? (o.status === 'completed' && o.kind === 'fixed' ? o.price : null), o.currency)],
    ['Announced', stamp(o.announced)], ['Record date', stamp(o.record_date)],
    ['Opened', stamp(o.opens ?? o.opens_on ?? null, o.zone)], ['Deadline', stamp(o.closes, o.zone)], ['Issue size', qty(o.shares) + ' shares'],
    [o.amount_basis ?? 'Issue value', money(o.amount, o.currency)], ['Shares tendered', qty(o.tendered)],
    ['Shares accepted', qty(o.accepted)], [o.accepted == null && o.reported_ratio != null ? 'Issuer-reported acceptance' : 'Actual aggregate acceptance', percent(o.ratio)],
    ['Last verified', stamp(o.verified)],
  ]
  return <dialog ref={dialog} className="bb-dialog" aria-label="Offer details and calculator"
    onCancel={e => {e.preventDefault(); close()}}>
    <header><div><h2>{o.company}</h2><p>{[o.ticker, o.isin, o.quote_venue ?? o.exchange, o.country].filter(Boolean).join(' · ')}</p></div>
      <button className="icon-btn" onClick={close} aria-label="Close offer"><X size={20}/></button></header>
    <div className="bb-body">
      <div className="bb-line"><strong>{statuses[o.status]} · {o.kind === 'auction' ? 'Auction' : 'Fixed price'}</strong><Source url={o.source}/></div>
      <dl className="bb-metrics">{metrics.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <p>{o.market ? <>
        {o.quote_feed === 'daily' ? <>{o.indicative ? 'Indicative price' : 'Last trade'} from {o.quote_venue}
          {' via '}<Source url="https://fileservice.sparcero.com/" label="Sparcero"/> (daily file)</>
          : <>Snapshot from {o.provider}</>}
        {' · '}{stamp(o.as_of, o.zone)}.
        {o.indicative && ' The exchange reported no volume at this price.'}
        {' '}Historical premiums use the latest available quote.
      </> : 'No recent quote available.'}</p>
      <p>Actual acceptance uses published accepted and tendered totals when available. It can differ from individual allocations.</p>
      <Calculator offer={o}/>
      <h3>Sources &amp; revisions</h3>
      {failed && <p role="alert">Could not load version history.</p>}
      {history?.map(h => <details key={h.version}>
        <summary>Version {h.version} · {stamp(h.created)}</summary>
        <Source url={h.url} label="View document"/>
        {h.changed.map(k => <p key={k}>{k.replaceAll('_', ' ')} · {String(h.snapshot[k] ?? '—')}</p>)}
      </details>)}
      <details><summary>Field sources</summary>
        {Object.entries(o.provenance).map(([field, url]) => <div key={field}><Source url={url} label={field.replaceAll('_', ' ')}/></div>)}
      </details>
    </div>
  </dialog>
}
