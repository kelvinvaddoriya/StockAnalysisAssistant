import { useEffect, useState } from 'react'
import { request, stamp } from './data'
import { Source } from './Details'

type Fields = Record<string, unknown>
type Draft = { id: number, url: string, proposal: Fields, fetched: string, reason: string, expected: number, snapshot?: Fields }
type ReviewList = {pending: Draft[], runs: Fields[], matches: { version: number, snapshot: Fields }[]}
const template = {
  company: '', isin: '', ticker: null, offer_ref: '', country: 'DE', currency: 'EUR', zone: 'Europe/Berlin',
  exchange: null, kind: 'fixed', price: null, high: null, final_price: null, announced: null,
  record_date: null, opens: null, opens_on: null, closes: null, shares: null, amount: null, tendered: null,
  accepted: null, reported_ratio: null, result: false, cancelled: false,
}

function Editor({ draft: d, matches, done }: {draft: Draft, matches: ReviewList['matches'], done: () => void}) {
  const merged = (base?: Fields) => JSON.stringify({...template, ...base, ...d.proposal,
    provenance: undefined, review: undefined}, null, 2)
  const [text, setText] = useState(() => merged(d.snapshot))
  const [expected, setExpected] = useState(d.expected)
  const [previous, setPrevious] = useState(d.snapshot)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [checked, setChecked] = useState(false)
  async function submit(approve: boolean) {
    setSaving(true)
    try {
      const offer = approve ? JSON.parse(text) : null
      if (approve && !offer) throw new Error('Review the offer before publishing.')
      await request('/review/' + d.id, { method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({offer, expected}) })
      done()
    } catch (e) { setError((e as Error).message); setSaving(false) }
  }
  return <details>
    <summary>{String(d.proposal.company ?? d.proposal.isin ?? new URL(d.url).hostname)} · {d.reason}</summary>
    <Source url={d.url} label={'Verify source · ' + stamp(d.fetched)}/>
    <p>{String(d.proposal.review ?? 'Check every proposed field against the issuer document.')}</p>
    {!d.snapshot && <label>Apply to
      <select defaultValue="" onChange={e => {
        const match = e.target.value ? matches[Number(e.target.value)] : undefined
        setPrevious(match?.snapshot)
        setText(merged(match?.snapshot)); setExpected(match?.version ?? 0); setChecked(false)
      }}>
        <option value="">New tender</option>
        {matches.map(({snapshot: s}, i) => <option key={i} value={i}>{String(s.company)} · {String(s.offer_ref)}</option>)}
      </select>
    </label>}
    {previous && <details>
      <summary>Compare with published terms · Version {expected}</summary>
      <pre>{JSON.stringify(previous, null, 2)}</pre>
    </details>}
    <p>Use a stable offer_ref per ISIN, ISO dates and timestamps with offsets. Use null for unknowns.
      For revisions keep the original identity. Only publish confirmed issuer tenders.</p>
    <textarea aria-label="Verified offer JSON" spellCheck={false} rows={16} value={text}
      onChange={e => { setText(e.target.value); setChecked(false) }}/>
    <label className="bb-check"><input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)}/>
      I verified the issuer, listing, offer and changes.</label>
    {error && <p role="alert">{error}</p>}
    <div className="bb-actions">
      <button className="rbtn rbtn-accent" disabled={saving || !checked} onClick={() => submit(true)}>Publish verified offer</button>
      <button className="rbtn" disabled={saving} onClick={() => submit(false)}>Reject notice</button>
    </div>
  </details>
}

export default function Review({done}: {done: () => void}) {
  const [review, set] = useState<ReviewList>()
  const [error, fail] = useState(false)
  useEffect(() => { request<ReviewList>('/review').then(set).catch(() => fail(true)) }, [])
  if (!review) return <p>{error ? 'Could not load review queue.' : 'Loading review queue…'}</p>
  return <section className="bb-box">
    <h3>Manual review</h3>
    {!review.pending.length && <p>No pending announcements.</p>}
    {review.pending.map(d => <Editor key={d.id} draft={d} matches={review.matches} done={done}/>)}
    <details><summary>Recent ingestion logs</summary><pre>{JSON.stringify(review.runs, null, 2)}</pre></details>
  </section>
}
