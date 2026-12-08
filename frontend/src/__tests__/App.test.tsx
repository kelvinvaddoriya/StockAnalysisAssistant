import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import '@testing-library/jest-dom'

const getSession = vi.fn()
const onAuthStateChange = vi.fn()

vi.mock('../supabase', () => ({
  SUPABASE_CONFIGURED: true,
  supabase: {
    auth: {
      getSession: () => getSession(),
      onAuthStateChange: (...args: unknown[]) => onAuthStateChange(...args),
      signOut: vi.fn(),
    },
  },
}))

vi.mock('@vercel/analytics/react', () => ({
  Analytics: () => null,
}))

vi.mock('../ChatPage', () => ({
  default: ({ user }: { user: { email: string } }) => <div>ChatPage:{user.email}</div>,
}))

import App from '../App'

beforeEach(() => {
  getSession.mockReset()
  onAuthStateChange.mockReset().mockReturnValue({
    data: { subscription: { unsubscribe: vi.fn() } },
  })
})

describe('App', () => {
  it('renders LoginPage when unauthenticated', async () => {
    getSession.mockResolvedValue({ data: { session: null } })
    render(<App />)
    expect(await screen.findByPlaceholderText('Email address')).toBeInTheDocument()
  })

  it('recovers cleanly to LoginPage if getSession rejects', async () => {
    getSession.mockRejectedValue(new Error('network down'))
    render(<App />)
    await waitFor(() =>
      expect(screen.getByPlaceholderText('Email address')).toBeInTheDocument()
    )
  })

  it('renders ChatPage when a session exists', async () => {
    getSession.mockResolvedValue({
      data: { session: { user: { id: 'u1', email: 'alice@example.com' } } },
    })
    render(<App />)
    expect(await screen.findByText('ChatPage:alice@example.com')).toBeInTheDocument()
  })
})
