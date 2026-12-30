import { afterEach, expect, it, vi } from 'vitest'
import { fetchWatchlist, type WatchlistEntry } from '../marketApi'
import { createWatchlistReader } from '../watchlistReader'

vi.mock('../marketApi', () => ({ fetchWatchlist: vi.fn() }))
const entry = { ticker: 'AAPL', notes: '', created_at: null, quote: null }

afterEach(() => {
  vi.resetAllMocks()
  vi.useRealTimers()
})

it('shares overlapping reads and short-lived results only inside one signed-in page', async () => {
  vi.useFakeTimers()
  vi.mocked(fetchWatchlist).mockResolvedValue([entry])
  const reader = createWatchlistReader()
  const start = reader.load()
  vi.advanceTimersByTime(6000)
  expect(reader.load()).toBe(start)
  await start
  expect(reader.load()).toBe(start)
  expect(fetchWatchlist).toHaveBeenCalledTimes(1)
  await createWatchlistReader().load()
  vi.advanceTimersByTime(5001)
  await reader.load()
  expect(fetchWatchlist).toHaveBeenCalledTimes(3)
})

it('prevents a slow pre-write read from restoring a deleted ticker', async () => {
  let finish!: (entries: WatchlistEntry[]) => void
  vi.mocked(fetchWatchlist).mockReturnValueOnce(new Promise(resolve => { finish = resolve })).mockResolvedValue([])
  const reader = createWatchlistReader()
  const old = reader.load()
  reader.invalidate()
  await reader.load()
  finish([entry])
  await expect(old).resolves.toEqual([])
  expect(fetchWatchlist).toHaveBeenCalledTimes(2)
})

it('allows immediate retry after an outage', async () => {
  vi.mocked(fetchWatchlist).mockRejectedValueOnce(new Error('offline')).mockResolvedValue([entry])
  const reader = createWatchlistReader()
  await expect(reader.load()).rejects.toThrow('offline')
  await expect(reader.load()).resolves.toEqual([entry])
})
