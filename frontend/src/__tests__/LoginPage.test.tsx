import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import '@testing-library/jest-dom'
import LoginPage from '../LoginPage'

const signInWithPassword = vi.fn()
const signUp = vi.fn()
const resetPasswordForEmail = vi.fn()
const captcha = vi.hoisted(() => ({ enabled: false }))

vi.mock('../Turnstile', () => ({
  get TURNSTILE_ENABLED() { return captcha.enabled },
  default: ({ onToken }: { onToken: (token: string) => void }) =>
    <button type="button" onClick={() => onToken('test-token')}>Verify</button>,
}))

vi.mock('../supabase', () => ({
  supabase: {
    auth: {
      signInWithPassword: (...args: unknown[]) => signInWithPassword(...args),
      signUp: (...args: unknown[]) => signUp(...args),
      resetPasswordForEmail: (...args: unknown[]) => resetPasswordForEmail(...args),
    },
  },
}))

const store = new Map<string, string>()

beforeEach(() => {
  captcha.enabled = false
  store.clear()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
    clear: () => { store.clear() },
  })
  signInWithPassword.mockReset().mockResolvedValue({ data: {}, error: null })
  signUp.mockReset().mockResolvedValue({ data: { user: { id: 'u1' }, session: null }, error: null })
  resetPasswordForEmail.mockReset().mockResolvedValue({ data: {}, error: null })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('LoginPage', () => {
  it.each([
    ['new signup pending confirmation', { data: { user: { identities: [{ provider: 'email' }] }, session: null }, error: null }],
    ['masked repeat signup', { data: { user: { identities: [] }, session: null }, error: null }],
    ['missing identities', { data: { user: { id: 'u1' }, session: null }, error: null }],
    ['duplicate user', { data: null, error: { code: 'user_already_exists', message: 'Duplicate user' } }],
    ['duplicate email', { data: null, error: { code: 'email_exists', message: 'Duplicate email' } }],
    ['legacy duplicate', { data: null, error: { message: 'User already registered' } }],
  ])('offers the same sign-in guidance for %s', async (_, result) => {
    signUp.mockResolvedValueOnce(result)
    const user = userEvent.setup()
    render(<LoginPage />)
    await user.type(screen.getByLabelText('Email address'), 'a@example.com')
    await user.type(screen.getByLabelText('Password'), 'new-password')
    await user.click(screen.getByRole('button', { name: /create free account/i }))
    expect(await screen.findByText(/existing password.*confirmation link/i)).toBeInTheDocument()
    expect(screen.queryByText(/account created/i)).not.toBeInTheDocument()
    expect(screen.getByLabelText('Email address')).toHaveValue('a@example.com')
    expect(screen.getByLabelText('Password')).toHaveValue('')
    expect(screen.getByLabelText('Password')).toHaveAttribute('autocomplete', 'current-password')
    expect(signInWithPassword).not.toHaveBeenCalled()
    expect(resetPasswordForEmail).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: /forgot password/i }))
    expect(screen.getByLabelText('Email address')).toHaveValue('a@example.com')
    expect(screen.queryByText(/existing password/i)).not.toBeInTheDocument()
  })

  it('keeps actionable signup errors on the registration form', async () => {
    signUp.mockResolvedValueOnce({ data: null, error: { code: 'weak_password', message: 'Weak password' } })
    const user = userEvent.setup()
    render(<LoginPage />)
    await user.type(screen.getByLabelText('Email address'), 'a@example.com')
    await user.type(screen.getByLabelText('Password'), 'password')
    await user.click(screen.getByRole('button', { name: /create free account/i }))
    expect(await screen.findByText('Weak password')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Create your account' })).toBeInTheDocument()
  })

  it('shows and forwards the verification token on password reset when enabled', async () => {
    captcha.enabled = true
    localStorage.setItem('bourse-returning', '1')
    const user = userEvent.setup()
    render(<LoginPage />)
    await user.click(screen.getByRole('button', { name: /forgot password/i }))
    await user.type(screen.getByLabelText('Email address'), 'a@example.com')
    await user.click(screen.getByRole('button', { name: /send reset link/i }))
    expect(resetPasswordForEmail).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    await user.click(screen.getByRole('button', { name: /send reset link/i }))
    expect(resetPasswordForEmail).toHaveBeenCalledWith('a@example.com', {
      redirectTo: window.location.origin, captchaToken: 'test-token',
    })
  })

  it('validates minimum password length on registration', async () => {
    const user = userEvent.setup()
    render(<LoginPage />)
    await user.type(screen.getByPlaceholderText('Email address'), 'a@example.com')
    await user.type(screen.getByPlaceholderText(/Password \(min\. 8/), 'short')
    await user.click(screen.getByRole('button', { name: /create free account/i }))
    expect(await screen.findByText(/at least 8 characters/i)).toBeInTheDocument()
    expect(signUp).not.toHaveBeenCalled()
  })

  it('submits sign-in credentials when returning user', async () => {
    localStorage.setItem('bourse-returning', '1')
    const user = userEvent.setup()
    render(<LoginPage />)
    await user.type(screen.getByPlaceholderText('Email address'), 'a@example.com')
    await user.type(screen.getByPlaceholderText('Password'), 'password123')
    await user.click(screen.getByRole('button', { name: /^sign in$/i }))
    await waitFor(() =>
      expect(signInWithPassword).toHaveBeenCalledWith({
        email: 'a@example.com',
        password: 'password123',
        options: undefined,
      })
    )
  })

  it('sends password reset email from Forgot password flow', async () => {
    localStorage.setItem('bourse-returning', '1')
    const user = userEvent.setup()
    render(<LoginPage />)
    await user.click(screen.getByRole('button', { name: /forgot password/i }))
    await user.type(screen.getByPlaceholderText('Email address'), 'a@example.com')
    await user.click(screen.getByRole('button', { name: /send reset link/i }))
    await waitFor(() =>
      expect(resetPasswordForEmail).toHaveBeenCalledWith('a@example.com', {
        redirectTo: window.location.origin,
      })
    )
    expect(await screen.findByText(/password reset email sent/i)).toBeInTheDocument()
  })
})
