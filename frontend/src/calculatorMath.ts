export interface DcfInputs {
  freeCashFlow: number       // annual FCF in dollars
  sharesOutstanding: number  // share count
  cash: number
  debt: number
  currentPrice: number
  growthRatePct: number      // years 1-5 FCF growth %
  terminalGrowthPct: number  // perpetual growth %
  discountRatePct: number    // WACC / discount rate %
  marginOfSafetyPct: number
}

export interface DcfResult {
  valid: boolean
  error?: string
  projectedRows: { year: number; fcf: number; discountedFcf: number }[]
  pvCashFlows: number
  terminalValue: number
  pvTerminalValue: number
  enterpriseValue: number
  equityValue: number
  intrinsicPerShare: number
  buyPrice: number
  upsidePct: number | null
}

export function calculateDcf(input: DcfInputs): DcfResult {
  const empty: DcfResult = {
    valid: false,
    projectedRows: [],
    pvCashFlows: 0,
    terminalValue: 0,
    pvTerminalValue: 0,
    enterpriseValue: 0,
    equityValue: 0,
    intrinsicPerShare: 0,
    buyPrice: 0,
    upsidePct: null,
  }
  if (input.sharesOutstanding <= 0) {
    return { ...empty, error: 'Shares outstanding must be greater than zero.' }
  }
  if (input.discountRatePct <= input.terminalGrowthPct) {
    return { ...empty, error: 'Discount rate must exceed terminal growth rate.' }
  }
  const g = input.growthRatePct / 100
  const tg = input.terminalGrowthPct / 100
  const r = input.discountRatePct / 100
  const projectedRows: { year: number; fcf: number; discountedFcf: number }[] = []
  let fcf = input.freeCashFlow
  let pvCashFlows = 0
  for (let yr = 1; yr <= 5; yr++) {
    fcf = fcf * (1 + g)
    const discountedFcf = fcf / Math.pow(1 + r, yr)
    pvCashFlows += discountedFcf
    projectedRows.push({ year: yr, fcf, discountedFcf })
  }
  const terminalValue = (fcf * (1 + tg)) / (r - tg)
  const pvTerminalValue = terminalValue / Math.pow(1 + r, 5)
  const enterpriseValue = pvCashFlows + pvTerminalValue
  const equityValue = enterpriseValue + input.cash - input.debt
  const intrinsicPerShare = equityValue / input.sharesOutstanding
  const buyPrice = intrinsicPerShare * (1 - input.marginOfSafetyPct / 100)
  const upsidePct = input.currentPrice > 0
    ? ((intrinsicPerShare - input.currentPrice) / input.currentPrice) * 100
    : null
  return {
    valid: true,
    projectedRows,
    pvCashFlows,
    terminalValue,
    pvTerminalValue,
    enterpriseValue,
    equityValue,
    intrinsicPerShare,
    buyPrice,
    upsidePct,
  }
}

export interface CagrResult {
  cagrPct: number | null
  totalReturnPct: number | null
  finalValue: number
  totalContributed: number
  totalGain: number
}

export function calculateCagr(
  initialValue: number,
  finalOrReturnValue: number,
  years: number,
  annualContribution = 0,
  mode: 'solve-cagr' | 'project-future' = 'solve-cagr',
): CagrResult {
  const safeYears = Math.max(1, years)
  if (mode === 'project-future') {
    const r = finalOrReturnValue / 100
    let balance = initialValue
    for (let y = 0; y < safeYears; y++) {
      balance = (balance + annualContribution) * (1 + r)
    }
    const totalContributed = initialValue + annualContribution * safeYears
    const totalGain = balance - totalContributed
    const totalReturnPct = totalContributed > 0 ? (totalGain / totalContributed) * 100 : null
    return {
      cagrPct: finalOrReturnValue,
      totalReturnPct,
      finalValue: balance,
      totalContributed,
      totalGain,
    }
  }
  if (initialValue <= 0 || finalOrReturnValue <= 0) {
    return {
      cagrPct: null,
      totalReturnPct: null,
      finalValue: finalOrReturnValue,
      totalContributed: initialValue,
      totalGain: finalOrReturnValue - initialValue,
    }
  }
  const cagrPct = (Math.pow(finalOrReturnValue / initialValue, 1 / safeYears) - 1) * 100
  const totalGain = finalOrReturnValue - initialValue
  const totalReturnPct = (totalGain / initialValue) * 100
  return {
    cagrPct,
    totalReturnPct,
    finalValue: finalOrReturnValue,
    totalContributed: initialValue,
    totalGain,
  }
}

export interface DcfSensitivity {
  waccSteps: number[]
  tgSteps: number[]
  cells: (number | null)[][]
}

export function calculateDcfSensitivity(
  input: DcfInputs,
  waccDeltas: number[] = [-2, -1, 0, 1, 2],
  tgDeltas: number[] = [-1, -0.5, 0, 0.5, 1],
): DcfSensitivity {
  const waccSteps = waccDeltas.map(d => Number((input.discountRatePct + d).toFixed(2)))
  const tgSteps = tgDeltas.map(d => Number(Math.max(0, input.terminalGrowthPct + d).toFixed(2)))
  const cells = waccSteps.map(wacc =>
    tgSteps.map(tg => {
      if (wacc <= tg) return null
      const res = calculateDcf({ ...input, discountRatePct: wacc, terminalGrowthPct: tg })
      return res.valid ? res.intrinsicPerShare : null
    }),
  )
  return { waccSteps, tgSteps, cells }
}

export interface WaccInputs {
  riskFreeRatePct: number
  beta: number
  equityRiskPremiumPct: number
  preTaxCostOfDebtPct: number
  taxRatePct: number
  marketCap: number
  totalDebt: number
}

export interface WaccResult {
  costOfEquityPct: number
  afterTaxCostOfDebtPct: number
  equityWeightPct: number
  debtWeightPct: number
  waccPct: number
}

export function calculateWacc(input: WaccInputs): WaccResult {
  const costOfEquityPct = input.riskFreeRatePct + input.beta * input.equityRiskPremiumPct
  const afterTaxCostOfDebtPct = input.preTaxCostOfDebtPct * (1 - input.taxRatePct / 100)
  const eq = Math.max(0, input.marketCap)
  const debt = Math.max(0, input.totalDebt)
  const total = eq + debt
  const equityWeightPct = total > 0 ? (eq / total) * 100 : 100
  const debtWeightPct = total > 0 ? (debt / total) * 100 : 0
  const waccPct = (equityWeightPct / 100) * costOfEquityPct + (debtWeightPct / 100) * afterTaxCostOfDebtPct
  return {
    costOfEquityPct,
    afterTaxCostOfDebtPct,
    equityWeightPct,
    debtWeightPct,
    waccPct,
  }
}

export interface MultiplesInputs {
  currentPrice: number
  sharesOutstanding: number
  cash: number
  debt: number
  eps: number
  ebitda: number
  revenue: number
  peerPe: number
  peerEvEbitda: number
  peerPs: number
}

export interface MultiplesResult {
  peFairPrice: number | null
  evEbitdaFairPrice: number | null
  psFairPrice: number | null
  lowPrice: number | null
  avgPrice: number | null
  highPrice: number | null
  avgUpsidePct: number | null
}

export function calculateMultiplesValuation(input: MultiplesInputs): MultiplesResult {
  const shares = input.sharesOutstanding
  const peFairPrice = input.eps > 0 && input.peerPe > 0 ? input.eps * input.peerPe : null
  const evEbitdaFairPrice =
    shares > 0 && input.ebitda > 0 && input.peerEvEbitda > 0
      ? (input.ebitda * input.peerEvEbitda + input.cash - input.debt) / shares
      : null
  const psFairPrice =
    shares > 0 && input.revenue > 0 && input.peerPs > 0
      ? (input.revenue * input.peerPs) / shares
      : null

  const valid = [peFairPrice, evEbitdaFairPrice, psFairPrice].filter(
    (v): v is number => v !== null && Number.isFinite(v),
  )
  if (!valid.length) {
    return {
      peFairPrice,
      evEbitdaFairPrice,
      psFairPrice,
      lowPrice: null,
      avgPrice: null,
      highPrice: null,
      avgUpsidePct: null,
    }
  }
  const lowPrice = Math.min(...valid)
  const highPrice = Math.max(...valid)
  const avgPrice = valid.reduce((a, b) => a + b, 0) / valid.length
  const avgUpsidePct =
    input.currentPrice > 0 ? ((avgPrice - input.currentPrice) / input.currentPrice) * 100 : null
  return {
    peFairPrice,
    evEbitdaFairPrice,
    psFairPrice,
    lowPrice,
    avgPrice,
    highPrice,
    avgUpsidePct,
  }
}
