import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { CompareChart } from '../components/PriceChart'

vi.mock('../supabase', () => ({ authedFetch: vi.fn() }))

const series = {
  A: [
    { date: '2026-01-02', close: 10, pct: 0 },
    { date: '2026-01-05', close: 20, pct: 100 },
    { date: '2026-01-06', close: 22, pct: 120 },
  ],
  B: [
    { date: '2026-01-05', close: 50, pct: 0 },
    { date: '2026-01-06', close: 40, pct: -20 },
    { date: '2026-01-07', close: 60, pct: 20 },
  ],
}

describe('comparison chart', () => {
  afterEach(() => { vi.unstubAllGlobals() })

  it('uses the same start and end dates when trading days differ', () => {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
    render(<CompareChart tickers={['A', 'B']} series={series} />)
    expect(screen.getByText('2026-01-05')).toBeInTheDocument()
    expect(screen.getByText('+10.00%')).toBeInTheDocument()
    expect(screen.getByText('-20.00%')).toBeInTheDocument()
    expect(screen.queryByText('2026-01-07')).not.toBeInTheDocument()
  })

  it('does not draw a comparison without two shared dates', () => {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
    render(<CompareChart tickers={['A', 'B']} series={{ ...series, B: series.B.slice(1) }} />)
    expect(screen.getByText(/No overlapping chart history/)).toBeInTheDocument()
  })
})
