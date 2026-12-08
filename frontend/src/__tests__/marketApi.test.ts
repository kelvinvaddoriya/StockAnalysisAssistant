import { describe, it, expect } from 'vitest'
import {
  formatCompactNumber,
  formatCurrency,
  formatPercent,
  formatRatio,
  formatSignedPercent,
} from '../marketApi'

describe('marketApi formatters', () => {
  it('formats currencies and missing values', () => {
    expect(formatCurrency(225.5)).toBe('$225.50')
    expect(formatCurrency(null)).toBe('—')
  })

  it('formats compact trillions, billions, and millions', () => {
    expect(formatCompactNumber(3_420_000_000_000)).toBe('$3.42T')
    expect(formatCompactNumber(-18_500_000_000)).toBe('-$18.50B')
    expect(formatCompactNumber(45_100_000)).toBe('$45.10M')
    expect(formatCompactNumber(125_000, '')).toBe('125.0K')
    expect(formatCompactNumber(null)).toBe('—')
  })

  it('formats percentages and ratios cleanly', () => {
    expect(formatPercent(0.254)).toBe('25.40%')
    expect(formatPercent(1.75, true)).toBe('1.75%')
    expect(formatSignedPercent(4.2)).toBe('+4.20%')
    expect(formatSignedPercent(-1.5)).toBe('-1.50%')
    expect(formatRatio(31.456)).toBe('31.46')
    expect(formatRatio(undefined)).toBe('—')
  })
})
