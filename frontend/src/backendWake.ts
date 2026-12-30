// Dev uses Vite's local /api proxy. Only production visits wake a remote service.
export const API_BASE = ((import.meta.env.VITE_API_BASE as string | undefined) ?? '').replace(/\/+$/, '')

export function createBackendWake(base: string) {
  let lastReady = -Infinity
  let pending: Promise<void> | undefined

  async function ping() {
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 90_000)
    try {
      const res = await fetch(`${base}/api/health`, {
        credentials: 'omit', cache: 'no-store', signal: controller.signal,
      })
      if (res.ok) lastReady = Date.now()
    } catch {
      // The health check is advisory. Let real requests handle any outage.
    } finally {
      clearTimeout(timeout)
    }
  }

  return {
    wake() {
      if (!base || Date.now() - lastReady < 10 * 60_000) return
      pending ??= ping().finally(() => { pending = undefined })
      return pending
    },
    pending: () => pending,
  }
}

export const backend = createBackendWake(import.meta.env.PROD ? API_BASE : '')
