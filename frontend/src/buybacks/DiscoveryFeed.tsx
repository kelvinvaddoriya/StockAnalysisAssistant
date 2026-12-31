import { Radio } from 'lucide-react'
import { qty, stamp, type Discovery } from './data'
import { Source } from './Details'

const labels = { report: 'Tender report', change: 'Reported amendment', results: 'Reported results' }

export default function DiscoveryFeed({data: d}: {data: Discovery}) {
  const latest = d.news[0]
  const through = d.original && d.translation ? [d.original, d.translation].sort()[0] : null
  return <details className="bb-feed">
    <summary>
      <span><Radio size={15}/> Market reports · {latest ? latest.company : 'Coverage'}</span>
      <small>{d.instruments ? qty(d.instruments) + ' instruments' : 'Directory pending'}
        {d.listings.length > 0 && ' · Listing matches'} · {through ? stamp(through) : 'Awaiting scan'}</small>
    </summary>
    <div>
      <p>Automated news matches may be incomplete. Only verified terms enter the offers table.</p>
      {d.news.map(n => <div key={n.url} className="bb-line">
        <span>{n.company} · {labels[n.event]}<small>{stamp(n.seen)}</small></span>
        <Source url={n.url} label="Read report"/>
      </div>)}
      {!latest && <p>No matching news reports yet.</p>}
      <h3>German trading venues</h3>
      <p>{qty(d.issuers)} issuer IDs · {qty(d.german_isins)} German ISINs · Directory dated {stamp(d.directory)}</p>
      <p>Search by company, ISIN or LEI to check up to 20 listings, including foreign issuers traded in Germany.</p>
      {d.listings.map(row => <div key={row.isin}>
        <strong>{row.company}</strong>
        <small>{row.isin} · {row.lei}</small>
        <small>{row.venues.join(' · ')}</small>
      </div>)}
      <p>English feed · {stamp(d.original)}<br/>Multilingual feed · {stamp(d.translation)}<br/>
        {qty(d.articles)} articles scanned in the last 24 hours</p>
      <p>News metadata from the <Source url="https://www.gdeltproject.org/" label="GDELT Project"/>.<br/>
        Listings transformed from the free <Source url="https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds_files" label="ESMA Registers"/>
        {' '}using <Source url="https://www.iso20022.org/market-identifier-codes" label="ISO venue codes"/>.</p>
    </div>
  </details>
}
