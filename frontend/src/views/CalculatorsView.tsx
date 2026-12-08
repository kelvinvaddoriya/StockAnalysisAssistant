import { useState } from 'react'
import TickerSearch from '../components/TickerSearch'
import {
  calculateCagr,
  calculateDcf,
  calculateDcfSensitivity,
  calculateMultiplesValuation,
  calculateWacc,
  type DcfInputs,
  type MultiplesInputs,
  type WaccInputs,
} from '../calculatorMath'
import {
  fetchStockOverview,
  formatCompactNumber,
  formatCurrency,
  formatSignedPercent,
  type StockOverview,
} from '../marketApi'

type CalcTab = 'dcf' | 'wacc' | 'multiples' | 'cagr'

function dcfDefaults(ov?: StockOverview | null): DcfInputs {
  if (!ov) {
    return {
      freeCashFlow: 95_000_000_000,
      sharesOutstanding: 15_000_000_000,
      cash: 60_000_000_000,
      debt: 95_000_000_000,
      currentPrice: 220,
      growthRatePct: 10,
      terminalGrowthPct: 2.5,
      discountRatePct: 9.5,
      marginOfSafetyPct: 20,
    }
  }
  return {
    freeCashFlow: ov.freeCashflow ?? 1_000_000_000,
    sharesOutstanding: ov.sharesOutstanding ?? 100_000_000,
    cash: ov.totalCash ?? 0,
    debt: ov.totalDebt ?? 0,
    currentPrice: ov.price,
    growthRatePct: 10,
    terminalGrowthPct: 2.5,
    discountRatePct: 9.5,
    marginOfSafetyPct: 20,
  }
}

function waccDefaults(ov?: StockOverview | null): WaccInputs {
  return {
    riskFreeRatePct: 4.25,
    beta: ov?.beta && ov.beta > 0 ? Number(ov.beta.toFixed(2)) : 1.15,
    equityRiskPremiumPct: 5.0,
    preTaxCostOfDebtPct: 5.5,
    taxRatePct: 21,
    marketCap: ov?.marketCap ?? 3_000_000_000_000,
    totalDebt: ov?.totalDebt ?? 95_000_000_000,
  }
}

function multiplesDefaults(ov?: StockOverview | null): MultiplesInputs {
  const eps = ov?.price && ov?.trailingPE && ov.trailingPE > 0 ? ov.price / ov.trailingPE : 6.5
  return {
    currentPrice: ov?.price ?? 220,
    sharesOutstanding: ov?.sharesOutstanding ?? 15_000_000_000,
    cash: ov?.totalCash ?? 60_000_000_000,
    debt: ov?.totalDebt ?? 95_000_000_000,
    eps: Number(eps.toFixed(2)),
    ebitda: ov?.ebitda ?? 130_000_000_000,
    revenue: ov?.totalRevenue ?? 390_000_000_000,
    peerPe: 28,
    peerEvEbitda: 20,
    peerPs: 7,
  }
}

export default function CalculatorsView({
  initialOverview,
}: {
  initialOverview?: StockOverview | null
}) {
  const [tab, setTab] = useState<CalcTab>('dcf')
  const [loadedTicker, setLoadedTicker] = useState(initialOverview?.symbol ?? '')
  const [currency, setCurrency] = useState(initialOverview?.currency ?? 'USD')
  const [loadError, setLoadError] = useState('')

  const [dcf, setDcf] = useState<DcfInputs>(() => dcfDefaults(initialOverview))
  const [wacc, setWacc] = useState<WaccInputs>(() => waccDefaults(initialOverview))
  const [mult, setMult] = useState<MultiplesInputs>(() => multiplesDefaults(initialOverview))

  const [cagrMode, setCagrMode] = useState<'solve-cagr' | 'project-future'>('solve-cagr')
  const [cagrInitial, setCagrInitial] = useState(10000)
  const [cagrTarget, setCagrTarget] = useState(25000)
  const [cagrRate, setCagrRate] = useState(12)
  const [cagrYears, setCagrYears] = useState(10)
  const [cagrAnnualAdd, setCagrAnnualAdd] = useState(1200)

  async function handleLoadTicker(sym: string) {
    setLoadError('')
    try {
      const ov = await fetchStockOverview(sym)
      setLoadedTicker(ov.symbol)
      setCurrency(ov.currency)
      setDcf(dcfDefaults(ov))
      setWacc(waccDefaults(ov))
      setMult(multiplesDefaults(ov))
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : `Could not load ${sym}`)
    }
  }

  const dcfRes = calculateDcf(dcf)
  const sensitivity = dcfRes.valid ? calculateDcfSensitivity(dcf) : null
  const waccRes = calculateWacc(wacc)
  const multRes = calculateMultiplesValuation(mult)
  const cagrRes = calculateCagr(
    cagrInitial,
    cagrMode === 'solve-cagr' ? cagrTarget : cagrRate,
    cagrYears,
    cagrMode === 'project-future' ? cagrAnnualAdd : 0,
    cagrMode,
  )

  return (
    <div className="view-scroll">
      <div className="view-inner">
        <div className="view-head">
          <div>
            <h2 className="view-title">Valuation &amp; Return Calculators</h2>
            <p className="view-sub">
              DCF fair value + sensitivity matrix, CAPM WACC, peer multiples, and CAGR models.
            </p>
          </div>
          <div className="seg-tabs" role="tablist">
            {(
              [
                ['dcf', 'DCF Fair Value'],
                ['wacc', 'WACC'],
                ['multiples', 'Multiples'],
                ['cagr', 'CAGR & Return'],
              ] as [CalcTab, string][]
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={tab === id}
                className={`seg-tab${tab === id ? ' active' : ''}`}
                onClick={() => setTab(id)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {!initialOverview && tab !== 'cagr' && (
          <div className="panel-card">
            <div className="calc-section-label">Prefill model inputs from live stock</div>
            <TickerSearch
              onSelect={handleLoadTicker}
              placeholder="Load financials for a ticker (e.g. AAPL, MSFT, NVDA)…"
              buttonLabel="Load"
              initialValue={loadedTicker}
            />
            {loadedTicker && (
              <div className="calc-loaded-note">
                Prefilled from <strong>{loadedTicker}</strong> ({currency})
              </div>
            )}
            {loadError && <div className="inline-err" role="alert">{loadError}</div>}
          </div>
        )}

        {tab === 'dcf' && (
          <>
            <div className="calc-grid">
              <div className="calc-panel">
                <div className="calc-inputs">
                  <label className="calc-field">
                    <span>Free Cash Flow ($M)</span>
                    <input
                      type="number"
                      className="calc-num"
                      value={Math.round(dcf.freeCashFlow / 1e6)}
                      onChange={e => setDcf(s => ({ ...s, freeCashFlow: Number(e.target.value) * 1e6 }))}
                    />
                  </label>
                  <label className="calc-field">
                    <span>Shares Outstanding (M)</span>
                    <input
                      type="number"
                      className="calc-num"
                      value={Math.round(dcf.sharesOutstanding / 1e6)}
                      onChange={e => setDcf(s => ({ ...s, sharesOutstanding: Number(e.target.value) * 1e6 }))}
                    />
                  </label>
                  <label className="calc-field">
                    <span>Total Cash ($M)</span>
                    <input
                      type="number"
                      className="calc-num"
                      value={Math.round(dcf.cash / 1e6)}
                      onChange={e => setDcf(s => ({ ...s, cash: Number(e.target.value) * 1e6 }))}
                    />
                  </label>
                  <label className="calc-field">
                    <span>Total Debt ($M)</span>
                    <input
                      type="number"
                      className="calc-num"
                      value={Math.round(dcf.debt / 1e6)}
                      onChange={e => setDcf(s => ({ ...s, debt: Number(e.target.value) * 1e6 }))}
                    />
                  </label>
                  <label className="calc-field">
                    <span>Current Price</span>
                    <input
                      type="number"
                      step="0.01"
                      className="calc-num"
                      value={dcf.currentPrice}
                      onChange={e => setDcf(s => ({ ...s, currentPrice: Number(e.target.value) }))}
                    />
                  </label>
                </div>

                <div className="calc-sliders">
                  <label className="slider-row">
                    <div className="slider-head">
                      <span>5-Yr FCF Growth</span>
                      <strong>{dcf.growthRatePct.toFixed(1)}%</strong>
                    </div>
                    <input
                      type="range"
                      min={-5}
                      max={35}
                      step={0.5}
                      value={dcf.growthRatePct}
                      onChange={e => setDcf(s => ({ ...s, growthRatePct: Number(e.target.value) }))}
                    />
                  </label>
                  <label className="slider-row">
                    <div className="slider-head">
                      <span>Terminal Growth</span>
                      <strong>{dcf.terminalGrowthPct.toFixed(1)}%</strong>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={5}
                      step={0.25}
                      value={dcf.terminalGrowthPct}
                      onChange={e => setDcf(s => ({ ...s, terminalGrowthPct: Number(e.target.value) }))}
                    />
                  </label>
                  <label className="slider-row">
                    <div className="slider-head">
                      <span>Discount Rate (WACC)</span>
                      <strong>{dcf.discountRatePct.toFixed(1)}%</strong>
                    </div>
                    <input
                      type="range"
                      min={5}
                      max={18}
                      step={0.5}
                      value={dcf.discountRatePct}
                      onChange={e => setDcf(s => ({ ...s, discountRatePct: Number(e.target.value) }))}
                    />
                  </label>
                  <label className="slider-row">
                    <div className="slider-head">
                      <span>Margin of Safety</span>
                      <strong>{dcf.marginOfSafetyPct.toFixed(0)}%</strong>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={50}
                      step={5}
                      value={dcf.marginOfSafetyPct}
                      onChange={e => setDcf(s => ({ ...s, marginOfSafetyPct: Number(e.target.value) }))}
                    />
                  </label>
                </div>
              </div>

              <div className="calc-panel">
                {!dcfRes.valid ? (
                  <div className="inline-err" role="alert">{dcfRes.error}</div>
                ) : (
                  <>
                    <div className="kpi-strip">
                      <div className="kpi-card">
                        <span className="kpi-label">Intrinsic Value / Share</span>
                        <span className="kpi-value">{formatCurrency(dcfRes.intrinsicPerShare, currency)}</span>
                      </div>
                      <div className="kpi-card">
                        <span className="kpi-label">Buy Price ({dcf.marginOfSafetyPct}% MoS)</span>
                        <span className="kpi-value">{formatCurrency(dcfRes.buyPrice, currency)}</span>
                      </div>
                      <div className="kpi-card">
                        <span className="kpi-label">Implied Upside</span>
                        <span className={`kpi-value ${(dcfRes.upsidePct ?? 0) >= 0 ? 'up' : 'down'}`}>
                          {formatSignedPercent(dcfRes.upsidePct)}
                        </span>
                      </div>
                    </div>

                    <div className="kpi-meta-grid">
                      <div><span>PV of 5-Yr FCF</span><strong>{formatCompactNumber(dcfRes.pvCashFlows)}</strong></div>
                      <div><span>PV of Terminal Value</span><strong>{formatCompactNumber(dcfRes.pvTerminalValue)}</strong></div>
                      <div><span>Enterprise Value</span><strong>{formatCompactNumber(dcfRes.enterpriseValue)}</strong></div>
                      <div><span>Equity Value</span><strong>{formatCompactNumber(dcfRes.equityValue)}</strong></div>
                    </div>

                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Year</th>
                          <th className="num">Projected FCF</th>
                          <th className="num">Discounted PV</th>
                        </tr>
                      </thead>
                      <tbody>
                        {dcfRes.projectedRows.map(r => (
                          <tr key={r.year}>
                            <td>Year {r.year}</td>
                            <td className="num">{formatCompactNumber(r.fcf)}</td>
                            <td className="num">{formatCompactNumber(r.discountedFcf)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
              </div>
            </div>

            {sensitivity && (
              <div className="panel-card">
                <div className="calc-section-label">
                  Sensitivity Matrix — Intrinsic Value / Share (WACC vs. Terminal Growth)
                </div>
                <div className="table-scroll">
                  <table className="data-table sens-table">
                    <thead>
                      <tr>
                        <th>WACC \ TG</th>
                        {sensitivity.tgSteps.map(tg => (
                          <th key={tg} className="num">{tg.toFixed(2)}%</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {sensitivity.waccSteps.map((w, rIdx) => (
                        <tr key={w}>
                          <td><strong>{w.toFixed(2)}%</strong></td>
                          {sensitivity.cells[rIdx].map((val, cIdx) => {
                            const isBase = rIdx === 2 && cIdx === 2
                            const above = val !== null && dcf.currentPrice > 0 && val >= dcf.currentPrice
                            const cls = val === null ? '' : above ? 'up' : 'down'
                            return (
                              <td key={cIdx} className={`num ${cls}${isBase ? ' sens-base' : ''}`}>
                                {val === null ? '—' : formatCurrency(val, currency)}
                              </td>
                            )
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </>
        )}

        {tab === 'wacc' && (
          <div className="calc-grid">
            <div className="calc-panel">
              <div className="calc-sliders">
                <label className="slider-row">
                  <div className="slider-head"><span>Risk-Free Rate</span><strong>{wacc.riskFreeRatePct.toFixed(2)}%</strong></div>
                  <input
                    type="range"
                    min={2}
                    max={7}
                    step={0.25}
                    value={wacc.riskFreeRatePct}
                    onChange={e => setWacc(s => ({ ...s, riskFreeRatePct: Number(e.target.value) }))}
                  />
                </label>
                <label className="slider-row">
                  <div className="slider-head"><span>Beta</span><strong>{wacc.beta.toFixed(2)}</strong></div>
                  <input
                    type="range"
                    min={0.2}
                    max={3.0}
                    step={0.05}
                    value={wacc.beta}
                    onChange={e => setWacc(s => ({ ...s, beta: Number(e.target.value) }))}
                  />
                </label>
                <label className="slider-row">
                  <div className="slider-head"><span>Equity Risk Premium</span><strong>{wacc.equityRiskPremiumPct.toFixed(2)}%</strong></div>
                  <input
                    type="range"
                    min={3}
                    max={8}
                    step={0.25}
                    value={wacc.equityRiskPremiumPct}
                    onChange={e => setWacc(s => ({ ...s, equityRiskPremiumPct: Number(e.target.value) }))}
                  />
                </label>
                <label className="slider-row">
                  <div className="slider-head"><span>Pre-Tax Cost of Debt</span><strong>{wacc.preTaxCostOfDebtPct.toFixed(2)}%</strong></div>
                  <input
                    type="range"
                    min={2}
                    max={12}
                    step={0.25}
                    value={wacc.preTaxCostOfDebtPct}
                    onChange={e => setWacc(s => ({ ...s, preTaxCostOfDebtPct: Number(e.target.value) }))}
                  />
                </label>
                <label className="slider-row">
                  <div className="slider-head"><span>Effective Tax Rate</span><strong>{wacc.taxRatePct.toFixed(0)}%</strong></div>
                  <input
                    type="range"
                    min={0}
                    max={35}
                    step={1}
                    value={wacc.taxRatePct}
                    onChange={e => setWacc(s => ({ ...s, taxRatePct: Number(e.target.value) }))}
                  />
                </label>
              </div>
            </div>

            <div className="calc-panel">
              <div className="kpi-strip">
                <div className="kpi-card">
                  <span className="kpi-label">Computed WACC</span>
                  <span className="kpi-value">{waccRes.waccPct.toFixed(2)}%</span>
                </div>
                <div className="kpi-card">
                  <span className="kpi-label">Cost of Equity (CAPM)</span>
                  <span className="kpi-value">{waccRes.costOfEquityPct.toFixed(2)}%</span>
                </div>
                <div className="kpi-card">
                  <span className="kpi-label">After-Tax Debt Cost</span>
                  <span className="kpi-value">{waccRes.afterTaxCostOfDebtPct.toFixed(2)}%</span>
                </div>
              </div>
              <div className="kpi-meta-grid">
                <div><span>Equity Weight</span><strong>{waccRes.equityWeightPct.toFixed(1)}%</strong></div>
                <div><span>Debt Weight</span><strong>{waccRes.debtWeightPct.toFixed(1)}%</strong></div>
                <div><span>Market Cap</span><strong>{formatCompactNumber(wacc.marketCap)}</strong></div>
                <div><span>Total Debt</span><strong>{formatCompactNumber(wacc.totalDebt)}</strong></div>
              </div>
              <button
                type="button"
                className="rbtn rbtn-accent"
                onClick={() => {
                  setDcf(s => ({ ...s, discountRatePct: Number(waccRes.waccPct.toFixed(2)) }))
                  setTab('dcf')
                }}
              >
                Apply WACC ({waccRes.waccPct.toFixed(2)}%) to DCF
              </button>
            </div>
          </div>
        )}

        {tab === 'multiples' && (
          <div className="calc-grid">
            <div className="calc-panel">
              <div className="calc-inputs">
                <label className="calc-field">
                  <span>Trailing EPS</span>
                  <input
                    type="number"
                    step="0.01"
                    className="calc-num"
                    value={mult.eps}
                    onChange={e => setMult(s => ({ ...s, eps: Number(e.target.value) }))}
                  />
                </label>
                <label className="calc-field">
                  <span>EBITDA ($M)</span>
                  <input
                    type="number"
                    className="calc-num"
                    value={Math.round(mult.ebitda / 1e6)}
                    onChange={e => setMult(s => ({ ...s, ebitda: Number(e.target.value) * 1e6 }))}
                  />
                </label>
                <label className="calc-field">
                  <span>Revenue ($M)</span>
                  <input
                    type="number"
                    className="calc-num"
                    value={Math.round(mult.revenue / 1e6)}
                    onChange={e => setMult(s => ({ ...s, revenue: Number(e.target.value) * 1e6 }))}
                  />
                </label>
                <label className="calc-field">
                  <span>Current Price</span>
                  <input
                    type="number"
                    step="0.01"
                    className="calc-num"
                    value={mult.currentPrice}
                    onChange={e => setMult(s => ({ ...s, currentPrice: Number(e.target.value) }))}
                  />
                </label>
              </div>
              <div className="calc-sliders">
                <label className="slider-row">
                  <div className="slider-head"><span>Peer Benchmark P/E</span><strong>{mult.peerPe.toFixed(1)}×</strong></div>
                  <input
                    type="range"
                    min={5}
                    max={60}
                    step={0.5}
                    value={mult.peerPe}
                    onChange={e => setMult(s => ({ ...s, peerPe: Number(e.target.value) }))}
                  />
                </label>
                <label className="slider-row">
                  <div className="slider-head"><span>Peer Benchmark EV/EBITDA</span><strong>{mult.peerEvEbitda.toFixed(1)}×</strong></div>
                  <input
                    type="range"
                    min={4}
                    max={45}
                    step={0.5}
                    value={mult.peerEvEbitda}
                    onChange={e => setMult(s => ({ ...s, peerEvEbitda: Number(e.target.value) }))}
                  />
                </label>
                <label className="slider-row">
                  <div className="slider-head"><span>Peer Benchmark P/S</span><strong>{mult.peerPs.toFixed(1)}×</strong></div>
                  <input
                    type="range"
                    min={0.5}
                    max={25}
                    step={0.5}
                    value={mult.peerPs}
                    onChange={e => setMult(s => ({ ...s, peerPs: Number(e.target.value) }))}
                  />
                </label>
              </div>
            </div>

            <div className="calc-panel">
              <div className="kpi-strip">
                <div className="kpi-card">
                  <span className="kpi-label">Low Implied</span>
                  <span className="kpi-value">{formatCurrency(multRes.lowPrice, currency)}</span>
                </div>
                <div className="kpi-card">
                  <span className="kpi-label">Average Fair Value</span>
                  <span className="kpi-value">{formatCurrency(multRes.avgPrice, currency)}</span>
                </div>
                <div className="kpi-card">
                  <span className="kpi-label">High Implied</span>
                  <span className="kpi-value">{formatCurrency(multRes.highPrice, currency)}</span>
                </div>
                <div className="kpi-card">
                  <span className="kpi-label">Avg Upside</span>
                  <span className={`kpi-value ${(multRes.avgUpsidePct ?? 0) >= 0 ? 'up' : 'down'}`}>
                    {formatSignedPercent(multRes.avgUpsidePct)}
                  </span>
                </div>
              </div>
              <div className="kv-list">
                <div><span>Implied via P/E ({mult.peerPe.toFixed(1)}×)</span><strong>{formatCurrency(multRes.peFairPrice, currency)}</strong></div>
                <div><span>Implied via EV/EBITDA ({mult.peerEvEbitda.toFixed(1)}×)</span><strong>{formatCurrency(multRes.evEbitdaFairPrice, currency)}</strong></div>
                <div><span>Implied via P/S ({mult.peerPs.toFixed(1)}×)</span><strong>{formatCurrency(multRes.psFairPrice, currency)}</strong></div>
              </div>
            </div>
          </div>
        )}

        {tab === 'cagr' && (
          <div className="calc-grid">
            <div className="calc-panel">
              <div className="seg-tabs" style={{ marginBottom: 16 }}>
                <button
                  type="button"
                  className={`seg-tab${cagrMode === 'solve-cagr' ? ' active' : ''}`}
                  onClick={() => setCagrMode('solve-cagr')}
                >
                  Solve CAGR
                </button>
                <button
                  type="button"
                  className={`seg-tab${cagrMode === 'project-future' ? ' active' : ''}`}
                  onClick={() => setCagrMode('project-future')}
                >
                  Project Future Value
                </button>
              </div>
              <div className="calc-inputs">
                <label className="calc-field">
                  <span>Initial Investment ($)</span>
                  <input
                    type="number"
                    className="calc-num"
                    value={cagrInitial}
                    onChange={e => setCagrInitial(Number(e.target.value))}
                  />
                </label>
                {cagrMode === 'solve-cagr' ? (
                  <label className="calc-field">
                    <span>Ending Value ($)</span>
                    <input
                      type="number"
                      className="calc-num"
                      value={cagrTarget}
                      onChange={e => setCagrTarget(Number(e.target.value))}
                    />
                  </label>
                ) : (
                  <>
                    <label className="calc-field">
                      <span>Expected Annual Return (%)</span>
                      <input
                        type="number"
                        step="0.5"
                        className="calc-num"
                        value={cagrRate}
                        onChange={e => setCagrRate(Number(e.target.value))}
                      />
                    </label>
                    <label className="calc-field">
                      <span>Annual Contribution ($)</span>
                      <input
                        type="number"
                        className="calc-num"
                        value={cagrAnnualAdd}
                        onChange={e => setCagrAnnualAdd(Number(e.target.value))}
                      />
                    </label>
                  </>
                )}
                <label className="calc-field">
                  <span>Years</span>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    className="calc-num"
                    value={cagrYears}
                    onChange={e => setCagrYears(Number(e.target.value))}
                  />
                </label>
              </div>
            </div>

            <div className="calc-panel">
              <div className="kpi-strip">
                <div className="kpi-card">
                  <span className="kpi-label">CAGR</span>
                  <span className={`kpi-value ${(cagrRes.cagrPct ?? 0) >= 0 ? 'up' : 'down'}`}>
                    {formatSignedPercent(cagrRes.cagrPct)}
                  </span>
                </div>
                <div className="kpi-card">
                  <span className="kpi-label">Ending Balance</span>
                  <span className="kpi-value">{formatCurrency(cagrRes.finalValue)}</span>
                </div>
                <div className="kpi-card">
                  <span className="kpi-label">Total Return</span>
                  <span className={`kpi-value ${(cagrRes.totalReturnPct ?? 0) >= 0 ? 'up' : 'down'}`}>
                    {formatSignedPercent(cagrRes.totalReturnPct)}
                  </span>
                </div>
              </div>
              <div className="kpi-meta-grid">
                <div><span>Total Contributed</span><strong>{formatCurrency(cagrRes.totalContributed)}</strong></div>
                <div><span>Total Gain</span><strong>{formatCurrency(cagrRes.totalGain)}</strong></div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
