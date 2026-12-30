import { Component, useState, useEffect, lazy, Suspense, type ReactNode } from 'react'
import { Analytics } from '@vercel/analytics/react'
// Crayon's stylesheet stays here, ahead of App.css, so the overrides in App.css
// keep winning the cascade. The SDK's JS (ThemeProvider, C1Chat) is only
// imported from ChatPage — pulling it in here put the whole SDK, ~3 MB, into
// the bundle every visitor downloads just to see the login form.
import '@crayonai/react-ui/styles/index.css'
import './App.css'
import { backend } from './backendWake'
import LoginPage from './LoginPage'
import { supabase, SUPABASE_CONFIGURED } from './supabase'
import type { User } from '@supabase/supabase-js'

const ChatPage = lazy(() => import('./ChatPage'))

class ErrorBoundary extends Component<{ children: ReactNode }, { hasError: boolean }> {
  state = { hasError: false }

  static getDerivedStateFromError() {
    return { hasError: true }
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="auth-bg">
          <main className="auth-card">
            <h1 className="auth-headline">Something went wrong rendering this briefing.</h1>
            <p className="auth-pitch">Reload the page to restore your session.</p>
            <button type="button" className="auth-btn" onClick={() => window.location.reload()}>
              Reload Bourse
            </button>
          </main>
        </div>
      )
    }
    return this.props.children
  }
}

function RecoveryForm({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError('')
    if (password.length < 8) {
      setError('Password must be at least 8 characters.')
      return
    }
    setSaving(true)
    try {
      const { error: updateErr } = await supabase.auth.updateUser({ password })
      if (updateErr) {
        setError(updateErr.message)
      } else {
        onDone()
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update password')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="auth-bg">
      <main className="auth-card">
        <h1 className="auth-headline">Set a new password</h1>
        <p className="auth-pitch">Choose a new password for your Bourse account.</p>
        <form onSubmit={handleSubmit} className="auth-form">
          <label className="sr-only" htmlFor="recovery-password">New password</label>
          <input
            id="recovery-password"
            type="password"
            placeholder="New password (min. 8 characters)"
            value={password}
            onChange={e => setPassword(e.target.value)}
            className="auth-input"
            autoComplete="new-password"
            minLength={8}
            maxLength={72}
            required
            autoFocus
          />
          {error && <p className="auth-error" role="alert">{error}</p>}
          <button type="submit" className="auth-btn" disabled={saving}>
            {saving ? 'Updating…' : 'Update password'}
          </button>
        </form>
      </main>
    </div>
  )
}

function App() {
  const [user, setUser] = useState<User | null>(null)
  const [checking, setChecking] = useState(SUPABASE_CONFIGURED)
  const [waking, setWaking] = useState(false)
  const [recoveryMode, setRecoveryMode] = useState(false)

  useEffect(() => {
    if (!SUPABASE_CONFIGURED) return

    // Overlap Render startup with sign-in and downloading the chat bundle.
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    function wake() {
      if (document.hidden) return
      const ready = backend.wake()
      if (!ready || timer !== undefined) return
      timer = setTimeout(() => setWaking(true), 2500)
      void ready.then(() => {
        clearTimeout(timer)
        timer = undefined
        if (active) setWaking(false)
      })
    }
    wake()
    document.addEventListener('visibilitychange', wake)

    supabase.auth.getSession()
      .then(({ data: { session } }) => {
        setUser(session?.user ?? null)
        setChecking(false)
      })
      .catch(() => {
        setUser(null)
        setChecking(false)
      })

    const { data: { subscription } } = supabase.auth.onAuthStateChange((event, session) => {
      if (event === 'PASSWORD_RECOVERY') setRecoveryMode(true)
      setUser(session?.user ?? null)
    })

    return () => {
      active = false
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', wake)
      subscription.unsubscribe()
    }
  }, [])

  if (!SUPABASE_CONFIGURED) {
    return (
      <div className="auth-bg">
        <main className="auth-card">
          <h1 className="auth-headline">Authentication is not configured.</h1>
          <p className="auth-pitch">
            Set <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_ANON_KEY</code> in your environment to enable sign-in.
          </p>
        </main>
      </div>
    )
  }

  if (checking) {
    return (
      <div className='loading-screen'>
        <div className='loading-brand'>
          <img src="/favicon.svg" width="30" height="30" alt="" />
          <div>
            <div className='loading-brand-word'>Bourse</div>
            <div className='loading-sub'>Preparing your briefing…</div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <>
      {recoveryMode ? (
        <RecoveryForm onDone={() => setRecoveryMode(false)} />
      ) : user ? (
        <ErrorBoundary>
          <Suspense fallback={
            <div className='loading-screen'>
              <div className='loading-brand'>
                <img src="/favicon.svg" width="30" height="30" alt="" />
                <div>
                  <div className='loading-brand-word'>Bourse</div>
                  <div className='loading-sub'>Loading…</div>
                </div>
              </div>
            </div>
          }>
            <ChatPage
              key={user.id}
              user={{ email: user.email ?? '', id: user.id }}
              onLogout={() => { void supabase.auth.signOut() }}
            />
          </Suspense>
        </ErrorBoundary>
      ) : (
        <LoginPage />
      )}
      {waking && user && !recoveryMode && (
        <div className="backend-wake" role="status">Connecting to Bourse… This may take a minute.</div>
      )}
      <Analytics />
    </>
  )
}

export default App
