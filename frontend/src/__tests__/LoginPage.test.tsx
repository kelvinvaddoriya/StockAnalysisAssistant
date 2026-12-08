import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import '@testing-library/jest-dom'
import LoginPage from '../LoginPage'

const signInWithPassword = vi.fn()
const signUp = vi.fn()
const resetPasswordForEmail = vi.fn()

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
