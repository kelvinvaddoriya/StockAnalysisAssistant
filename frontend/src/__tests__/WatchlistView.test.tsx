import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import WatchlistView from '../views/WatchlistView'
import { fetchStockOverview, fetchWatchlist, searchTickers, formatSignedPercent, type StockOverview } from '../marketApi'

vi.mock('../marketApi', () => ({
  fetchWatchlist: vi.fn(),
  fetchStockOverview: vi.fn(),
  searchTickers: vi.fn(),
  formatSignedPercent: vi.fn(),
  formatCompactNumber: vi.fn(),
  formatRatio: vi.fn(),
  formatCurrency: vi.fn(),
}))

const entry = { ticker: 'AAPL', notes: '', created_at: '2026-12-29', quote: null }
function mount(add = vi.fn(), remove = vi.fn()) {
  vi.mocked(searchTickers).mockResolvedValue([
    { symbol: 'AAPL', name: 'Apple Inc.', quoteType: 'EQUITY', sector: 'Technology', exchange: 'NASDAQ' },
  ])
  render(<WatchlistView onAddTicker={add} onRemoveTicker={remove} onOpenStock={vi.fn()} onBriefWatchlist={vi.fn()} />)
  return screen.getByLabelText('Search stock ticker')
}

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

describe('watchlist writes', () => {
  it('requires an actual symbol and sends one add and one refresh for repeated actions', async () => {
    let finish!: () => void
    const add = vi.fn(() => new Promise<void>(resolve => { finish = resolve }))
    vi.mocked(fetchWatchlist).mockResolvedValueOnce([]).mockResolvedValue([entry])
    const field = mount(add)
    await waitFor(() => expect(field).toBeEnabled())
    fireEvent.change(field, { target: { value: 'apple' } })
    await screen.findByRole('option')
    fireEvent.keyDown(field, { key: 'Enter' })
    expect(add).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('Apple Inc.'))
    expect(field).toBeDisabled()
    fireEvent.keyDown(field, { key: 'Enter' })
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(add).toHaveBeenCalledExactlyOnceWith('AAPL')
    finish()
    await screen.findByRole('button', { name: 'Remove' })
    expect(fetchWatchlist).toHaveBeenCalledTimes(2)
    fireEvent.change(field, { target: { value: 'aapl' } })
    await screen.findByRole('option')
    fireEvent.keyDown(field, { key: 'Enter' })
    expect(add).toHaveBeenCalledTimes(1)
  })

  it('checks a typed ticker if suggestions are unavailable', async () => {
    vi.mocked(fetchWatchlist).mockResolvedValue([])
    const add = vi.fn()
    const field = mount(add)
    vi.mocked(searchTickers).mockResolvedValue([])
    vi.mocked(fetchStockOverview).mockRejectedValue(new Error('Unknown symbol'))
    await waitFor(() => expect(field).toBeEnabled())
    fireEvent.change(field, { target: { value: 'apple' } })
    await screen.findByRole('status')
    fireEvent.keyDown(field, { key: 'Enter' })
    await screen.findByText('Unknown symbol')
    expect(fetchStockOverview).toHaveBeenCalledWith('APPLE')
    expect(add).not.toHaveBeenCalled()
  })

  it('blocks duplicate deletes and allows retry after a rejected request', async () => {
    vi.mocked(fetchWatchlist).mockResolvedValue([entry])
    const remove = vi.fn().mockRejectedValueOnce(new Error('Retry')).mockResolvedValueOnce(undefined)
    mount(vi.fn(), remove)
    const button = await screen.findByRole('button', { name: 'Remove' })
    fireEvent.click(button)
    fireEvent.click(button)
    await screen.findByText('Retry')
    expect(remove).toHaveBeenCalledTimes(1)
    fireEvent.click(button)
    await screen.findByText(/Your watchlist is empty/)
    expect(remove).toHaveBeenCalledTimes(2)
  })
})

it('explains unavailable targets without an empty column', async () => {
  const quote = { price: 100, targetMeanPrice: null } as StockOverview
  vi.mocked(fetchWatchlist).mockResolvedValue([{ ...entry, quote }])
  mount()
  expect(await screen.findByText(/Analyst targets are currently unavailable/)).toBeInTheDocument()
  expect(screen.queryByText('Target Upside')).not.toBeInTheDocument()
})

it('retains analyst upside when a target is available', async () => {
  const quote = { price: 100, targetMeanPrice: 125 } as StockOverview
  vi.mocked(fetchWatchlist).mockResolvedValue([{ ...entry, quote }])
  mount()
  expect(await screen.findByText('Target Upside')).toBeInTheDocument()
  expect(formatSignedPercent).toHaveBeenCalledWith(25)
})
