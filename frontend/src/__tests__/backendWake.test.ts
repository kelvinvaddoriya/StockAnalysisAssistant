import { afterEach, expect, it, vi } from 'vitest'
import { createBackendWake } from '../backendWake'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('shares a single anonymous wake request and skips recently active visits', async () => {
  vi.useFakeTimers()
  const fetch = vi.fn().mockResolvedValue({ ok: true })
  vi.stubGlobal('fetch', fetch)
  const service = createBackendWake('https://api.example')
  const first = service.wake()
  expect(service.wake()).toBe(first)
  expect(service.pending()).toBe(first)
  await first
  expect(fetch).toHaveBeenCalledWith('https://api.example/api/health', expect.objectContaining({
    credentials: 'omit', cache: 'no-store',
  }))
  expect(service.pending()).toBeUndefined()
  expect(service.wake()).toBeUndefined()
  expect(fetch).toHaveBeenCalledTimes(1)
  vi.advanceTimersByTime(15 * 60_000)
  await service.wake()
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('releases waiting reads after a timeout and retries on a later visit', async () => {
  vi.useFakeTimers()
  const fetch = vi.fn().mockImplementationOnce((_url, { signal }) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(new Error('timeout')))
  })).mockResolvedValue({ ok: false })
  vi.stubGlobal('fetch', fetch)
  const service = createBackendWake('https://api.example')
  const first = service.wake()
  await vi.advanceTimersByTimeAsync(90_000)
  await first
  expect(service.pending()).toBeUndefined()
  await service.wake()
  await service.wake()
  expect(fetch).toHaveBeenCalledTimes(3)
})

it('does not send a wake request to the local proxy', () => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  expect(createBackendWake('').wake()).toBeUndefined()
  expect(fetch).not.toHaveBeenCalled()
})
