import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { authedFetch } from '../supabase'
import BuybacksView from '../buybacks/BuybacksView'
import { estimate, stamp } from '../buybacks/data'

vi.mock('../supabase', () => ({authedFetch: vi.fn()}))

const timestamp = '2024-06-26T22:00:00Z'
const item = {
  id: 1, company: 'Beispiel AG', ticker: 'XYZ', isin: 'DE0006942808', exchange: 'Frankfurt', country: 'DE',
  zone: 'Europe/Berlin', currency: 'EUR', status: 'completed', kind: 'auction', market: 10, price: 12, high: 13,
  premium: 20, premium_high: 30, closes: timestamp, verified: timestamp, record_date: null,
  tendered: 2000, accepted: 500, ratio: 25, shares: 500, source: 'https://www.tlg.de/', provenance: {},
}
const listing = {items: [item], total: 1, last_success: timestamp, alerts: [
  {id: 42, event: 'extended', company: item.company, isin: item.isin, created: timestamp},
]}
const fetcher = vi.mocked(authedFetch)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

describe('tender estimates', () => {
  it('models costs, losses, partial acceptance and full acceptance', () => {
    const scenario = estimate(100, 10, 12, 50, 9, 10)!
    expect(scenario.profit).toBe(40)
    expect(scenario.roi).toBeCloseTo(40 / 1010 * 100)
    expect(scenario.maxCost).toBe(10.4)
    expect(scenario.breakEven).toBe(8.2)
    expect(estimate(100, 10, 12, 0, 9, 5)?.profit).toBe(-105)
    expect(estimate(100, 10, 12, 100, 0, 10)?.breakEven).toBeNull()
    expect(estimate(1.5, 10, 12, 50, 10, 0)).toBeNull()
    expect(estimate(10, 10, 12, 101, 10, 0)).toBeNull()
    expect(estimate(10, 10, 12, 50, 10, -1)).toBeNull()
  })
  it('uses the Berlin date at summer midnight and leaves unknown dates blank', () => {
    expect(stamp(timestamp)).toMatch(/27 Jun 2024.*00:00/)
    expect(stamp(null)).toBe('—')
  })
})

describe('buybacks dashboard', () => {
  it('shows results, calendar, responsive labels, sorting and server filters', async () => {
    vi.stubGlobal('localStorage', {getItem: () => null, setItem: vi.fn()})
    fetcher.mockImplementation(async () => Response.json(listing))
    render(<BuybacksView userId="reader"/>)
    const table = await screen.findByRole('table')
    expect(within(table).getByText(/20.00%/)).toHaveTextContent('20.00% – 30.00%')
    expect(screen.queryByText('Refresh')).toBeNull()
    fireEvent.click(screen.getByText('Results'))
    expect(within(table).getByText('2,000')).toHaveAttribute('data-label', 'Tendered')
    fireEvent.click(screen.getByText('Calendar'))
    expect(table.querySelector('[data-label="Record date"]')).toHaveTextContent('—')
    fireEvent.click(within(table).getByText('Company'))
    fireEvent.change(screen.getByLabelText('Search buybacks'), {target: {value: 'XYZ'}})
    fireEvent.change(screen.getByLabelText('Tender mechanism'), {target: {value: 'auction'}})
    await waitFor(() => expect(fetcher).toHaveBeenLastCalledWith(
      expect.stringMatching(/q=XYZ.*kind=auction.*sort=company&desc=false/), expect.anything()))
    fireEvent.click(screen.getByText('Alerts'))
    expect(screen.getByText(/Deadline extended/)).toBeVisible()
    fireEvent.click(screen.getByText('Mark all read'))
    expect(localStorage.setItem).toHaveBeenCalledWith('bourse-buyback-alerts-reader', '42')
  })
  it('keeps published acceptance separate from the calculator assumption', async () => {
    HTMLDialogElement.prototype.showModal = function () { this.open = true }
    HTMLDialogElement.prototype.close = function () { this.open = false }
    fetcher.mockResolvedValueOnce(Response.json(listing)).mockResolvedValueOnce(Response.json([]))
    render(<BuybacksView userId="reader"/>)
    fireEvent.click(await screen.findByText(item.company))
    const modal = within(screen.getByRole('dialog'))
    expect(modal.getByText('25.00%')).toBeVisible()
    expect(modal.getByLabelText('Assumed acceptance (%)')).toHaveValue(null)
    fireEvent.change(modal.getByLabelText('Shares purchased'), {target: {value: '100'}})
    fireEvent.change(modal.getByLabelText('Assumed acceptance (%)'), {target: {value: '100'}})
    expect(modal.getByText('€200.00')).toBeVisible()
    expect(modal.getByText('No shares left')).toBeVisible()
    fireEvent.click(modal.getByLabelText('Close offer'))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
  it('shows a retry on service errors and restricts review to an admin listing', async () => {
    fetcher.mockResolvedValueOnce(Response.json({detail: 'Unavailable'}, {status: 503}))
      .mockResolvedValueOnce(Response.json({...listing, admin: true}))
      .mockResolvedValueOnce(Response.json({pending: [], runs: [], matches: []}))
    render(<BuybacksView userId="admin"/>)
    fireEvent.click(await screen.findByText('Retry'))
    fireEvent.click(await screen.findByText('Review'))
    expect(await screen.findByText('No pending announcements.')).toBeVisible()
  })
})

it('separates news matches from verified offer terms and shows listing coverage', async () => {
  fetcher.mockResolvedValueOnce(Response.json({...listing, discovery: {
    issuers: 2, instruments: 3, german_isins: 1, directory: '2024-06-22', original: timestamp,
    translation: timestamp, articles: 470, reports: 1, listings: [
      {company: 'SAP SE', lei: '529900D6BF99LW9R2E68', isin: 'DE0007164600', venues: ['XETA']},
    ], news: [{company: 'SAP SE', event: 'report', seen: timestamp, url: 'https://news.example/report'}],
  }}))
  render(<BuybacksView userId="reader"/>)
  fireEvent.click(await screen.findByText(/Market reports/))
  expect(screen.getByText('Read report')).toHaveAttribute('href', 'https://news.example/report')
  expect(screen.getByText('XETA')).toBeVisible()
  expect(within(screen.getByRole('table')).queryByText(/SAP SE/)).toBeNull()
})

it('identifies an indicative daily price and its actual venue and date', async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  const daily = {...item, quote_feed: 'daily', provider: 'Sparcero', indicative: true, quote_venue: 'Hamburg',
    as_of: '2026-12-30T07:16:00Z', quote_checked: '2027-01-01T10:00:00Z'}
  fetcher.mockResolvedValueOnce(Response.json({...listing, items: [daily]})).mockResolvedValueOnce(Response.json([]))
  render(<BuybacksView userId="reader"/>)
  expect(await screen.findByText('Indicative')).toBeVisible()
  expect(screen.getByText('DE · Hamburg')).toBeVisible()
  expect(screen.getByText('30 Dec 2026')).toBeVisible()
  fireEvent.click(screen.getByText(item.company))
  const modal = within(screen.getByRole('dialog'))
  expect(modal.getByText(/reported no volume/)).toHaveTextContent('08:16')
  expect(modal.getByRole('link', {name: 'Sparcero'})).toHaveAttribute('href', 'https://fileservice.sparcero.com/')
})
