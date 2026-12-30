import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import '@testing-library/jest-dom'
import type { StockOverview } from '../marketApi'
import CalculatorsView from '../views/CalculatorsView'
import {
  calculateCagr,
  calculateDcf,
  calculateDcfSensitivity,
  calculateMultiplesValuation,
  calculateWacc,
} from '../calculatorMath'

vi.mock('../marketApi', async () => {
  const actual = await vi.importActual<typeof import('../marketApi')>('../marketApi')
  return {
    ...actual,
    searchTickers: vi.fn().mockResolvedValue([]),
    fetchStockOverview: vi.fn(),
  }
})

describe('calculateDcf', () => {
  it('computes intrinsic value per share and upside', () => {
    const res = calculateDcf({
      freeCashFlow: 100_000_000_000,
      sharesOutstanding: 10_000_000_000,
      cash: 50_000_000_000,
      debt: 50_000_000_000,
      currentPrice: 150,
      growthRatePct: 10,
      terminalGrowthPct: 2.5,
      discountRatePct: 10,
      marginOfSafetyPct: 20,
    })
    expect(res.valid).toBe(true)
    expect(res.projectedRows).toHaveLength(5)
    expect(res.intrinsicPerShare).toBeGreaterThan(150)
    expect(res.buyPrice).toBeCloseTo(res.intrinsicPerShare * 0.8, 4)
    expect(res.upsidePct).toBeGreaterThan(0)
  })

  it('rejects discount rate <= terminal growth', () => {
    const res = calculateDcf({
      freeCashFlow: 100,
      sharesOutstanding: 10,
      cash: 0,
      debt: 0,
      currentPrice: 10,
      growthRatePct: 5,
      terminalGrowthPct: 5,
      discountRatePct: 5,
      marginOfSafetyPct: 20,
    })
    expect(res.valid).toBe(false)
    expect(res.error).toMatch(/exceed terminal growth/i)
  })
})

describe('calculateCagr', () => {
  it('solves CAGR accurately', () => {
    const res = calculateCagr(10000, 40000, 2, 0, 'solve-cagr')
    expect(res.cagrPct).toBeCloseTo(100, 4)
    expect(res.totalReturnPct).toBeCloseTo(300, 4)
  })

  it('projects future value with annual contributions', () => {
    const res = calculateCagr(10000, 10, 2, 1000, 'project-future')
    // Year 1: (10000+1000)*1.1 = 12100; Year 2: (12100+1000)*1.1 = 14410
    expect(res.finalValue).toBeCloseTo(14410, 4)
    expect(res.totalContributed).toBe(12000)
  })
})

describe('calculateDcfSensitivity, calculateWacc & calculateMultiplesValuation', () => {
  it('computes a 5x5 DCF sensitivity matrix', () => {
    const sens = calculateDcfSensitivity({
      freeCashFlow: 100_000_000_000,
      sharesOutstanding: 10_000_000_000,
      cash: 0,
      debt: 0,
      currentPrice: 150,
      growthRatePct: 10,
      terminalGrowthPct: 2.5,
      discountRatePct: 9.5,
      marginOfSafetyPct: 20,
    })
    expect(sens.waccSteps).toHaveLength(5)
    expect(sens.tgSteps).toHaveLength(5)
    expect(sens.cells[0][4]).toBeGreaterThan(sens.cells[4][0]!)
  })

  it('computes CAPM WACC cleanly', () => {
    const res = calculateWacc({
      riskFreeRatePct: 4,
      beta: 1.2,
      equityRiskPremiumPct: 5,
      preTaxCostOfDebtPct: 5,
      taxRatePct: 20,
      marketCap: 900,
      totalDebt: 100,
    })
    // Ke = 4 + 1.2*5 = 10%; Kd_after = 5*(0.8) = 4%; WACC = 0.9*10 + 0.1*4 = 9.4%
    expect(res.costOfEquityPct).toBeCloseTo(10, 4)
    expect(res.afterTaxCostOfDebtPct).toBeCloseTo(4, 4)
    expect(res.waccPct).toBeCloseTo(9.4, 4)
  })

  it('computes peer multiples implied fair value range', () => {
    const res = calculateMultiplesValuation({
      currentPrice: 100,
      sharesOutstanding: 100,
      cash: 200,
      debt: 100,
      eps: 5,
      ebitda: 800,
      revenue: 2000,
      peerPe: 24,
      peerEvEbitda: 15,
      peerPs: 6,
    })
    expect(res.peFairPrice).toBeCloseTo(120, 4)
    expect(res.evEbitdaFairPrice).toBeCloseTo(121, 4)
    expect(res.psFairPrice).toBeCloseTo(120, 4)
    expect(res.avgUpsidePct).toBeGreaterThan(20)
  })
})

describe('CalculatorsView', () => {
  it('keeps company figures separate from standalone examples when only a price is available', async () => {
    const user = userEvent.setup()
    const quote = { symbol: 'AAPL', currency: 'USD', price: 200 } as StockOverview
    render(<CalculatorsView initialOverview={quote} />)
    expect(screen.getByLabelText('Current Price')).toHaveValue(200)
    expect(screen.queryByText(/^Intrinsic Value \/ Share$/i)).not.toBeInTheDocument()
    for (const label of [/Free Cash Flow/, /Shares Outstanding/, /Total Cash/, /Total Debt/]) {
      const field = screen.getByLabelText(label)
      expect(field).toHaveValue(null)
      await user.type(field, '100')
    }
    expect(screen.getByText(/^Intrinsic Value \/ Share$/i)).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'WACC' }))
    expect(screen.queryByText(/Computed WACC/i)).not.toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Multiples' }))
    expect(screen.queryByText(/Average Fair Value/i)).not.toBeInTheDocument()
  })

  it('lets users clear and retype the investment period without silently changing it', async () => {
    const user = userEvent.setup()
    render(<CalculatorsView />)
    await user.click(screen.getByRole('tab', { name: /CAGR & Return/i }))
    const field = screen.getByLabelText('Years')
    await user.clear(field)
    expect(field).toHaveValue(null)
    expect(screen.queryByText('Ending Balance')).not.toBeInTheDocument()
    await user.type(field, '5')
    expect(field).toHaveValue(5)
    expect(screen.getByText('Ending Balance')).toBeInTheDocument()
  })

  it('switches across DCF, WACC, Multiples, and CAGR tabs', async () => {
    const user = userEvent.setup()
    render(<CalculatorsView />)
    expect(screen.getByText(/^Intrinsic Value \/ Share$/i)).toBeInTheDocument()
    expect(screen.getByText(/Sensitivity Matrix —/i)).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: /^WACC$/i }))
    expect(screen.getByText(/Computed WACC/i)).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: /^Multiples$/i }))
    expect(screen.getByText(/Average Fair Value/i)).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: /CAGR & Return/i }))
    expect(screen.getByText(/Ending Balance/i)).toBeInTheDocument()
  })
})
