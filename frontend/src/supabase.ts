import { API_BASE, backend } from './backendWake'
import { createClient } from '@supabase/supabase-js'

const supabaseUrl = (import.meta.env.VITE_SUPABASE_URL as string | undefined) ?? ''
const supabaseAnonKey = (import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined) ?? ''

export const SUPABASE_CONFIGURED = Boolean(supabaseUrl && supabaseAnonKey)

// Keep module import safe when env vars are absent (local dev/tests without Supabase).
export const supabase = createClient(
  supabaseUrl || 'https://placeholder.invalid',
  supabaseAnonKey || 'placeholder-anon-key',
)

/** fetch() that attaches the current Supabase access token as a Bearer header.
 *  Backend endpoints under /api/* require it. */
export async function authedFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const { data: { session } } = await supabase.auth.getSession()
  const headers = new Headers(init.headers)
  if (session?.access_token) {
    headers.set('Authorization', `Bearer ${session.access_token}`)
  }
  const url = typeof input === 'string' && input.startsWith('/api') ? `${API_BASE}${input}` : input
  // During a cold start, let the single anonymous ping wake Render before
  // sending the initial burst of CORS preflights. Never replay a mutation.
  if (typeof input === 'string' && input.startsWith('/api/') && (init.method ?? 'GET') === 'GET') {
    await backend.pending()
  }
  return fetch(url, { ...init, headers })
}
