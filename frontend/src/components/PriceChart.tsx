import { useId, useState } from 'react'
import { formatCurrency, formatSignedPercent, type ChartPoint, type ComparePoint } from '../marketApi'

const COMPARE_COLORS = ['#e8333a', '#00c97a', '#3b82f6', '#eab308']

export function PriceChart({
  points,
  currency = 'USD',
  height = 240,
}: {
  points: ChartPoint[]
  currency?: string
  height?: number
}) {
  const gradId = useId()
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  if (points.length < 2) {
    return <div className="chart-empty">No price history available for this range.</div>
  }

  const W = 720
  const H = height
  const padL = 8
  const padR = 64
  const padT = 16
  const padB = 24
  const plotW = W - padL - padR
  const plotH = H - padT - padB

  const closes = points.map(p => p.close)
  const min = Math.min(...closes)
  const max = Math.max(...closes)
  const span = max - min || 1

  const xOf = (i: number) => padL + (i / (points.length - 1)) * plotW
  const yOf = (v: number) => padT + ((max - v) / span) * plotH

  const linePath = points
    .map((p, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i).toFixed(2)} ${yOf(p.close).toFixed(2)}`)
    .join(' ')
  const areaPath = `${linePath} L ${xOf(points.length - 1).toFixed(2)} ${(padT + plotH).toFixed(2)} L ${padL} ${(padT + plotH).toFixed(2)} Z`

  const up = points[points.length - 1].close >= points[0].close
  const stroke = up ? 'var(--up)' : 'var(--down)'
  const activeIdx = hoverIdx !== null && hoverIdx < points.length ? hoverIdx : points.length - 1
  const active = points[activeIdx]
  const periodPct = ((active.close - points[0].close) / (points[0].close || 1)) * 100

  function handleMove(e: React.MouseEvent<SVGSVGElement>) {
    const rect = e.currentTarget.getBoundingClientRect()
    const relX = ((e.clientX - rect.left) / rect.width) * W
    const frac = Math.max(0, Math.min(1, (relX - padL) / plotW))
    setHoverIdx(Math.round(frac * (points.length - 1)))
  }

  return (
    <div className="chart-wrap">
      <div className="chart-readout">
        <span className="chart-readout-price">{formatCurrency(active.close, currency)}</span>
        <span className={periodPct >= 0 ? 'up' : 'down'}>{formatSignedPercent(periodPct)}</span>
        <span className="chart-readout-date">{active.date}</span>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="chart-svg"
        onMouseMove={handleMove}
        onMouseLeave={() => setHoverIdx(null)}
        role="img"
        aria-label="Stock price chart"
      >
        <defs>
          <linearGradient id={gradId} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor={stroke} stopOpacity="0.22" />
            <stop offset="100%" stopColor={stroke} stopOpacity="0" />
          </linearGradient>
        </defs>

        {[0, 0.5, 1].map(t => {
          const y = padT + t * plotH
          const val = max - t * span
          return (
            <g key={t}>
              <line x1={padL} x2={padL + plotW} y1={y} y2={y} className="chart-grid" />
              <text x={padL + plotW + 6} y={y + 3} className="chart-axis-text">
                {val.toFixed(2)}
              </text>
            </g>
          )
        })}

        <path d={areaPath} fill={`url(#${gradId})`} />
        <path d={linePath} fill="none" stroke={stroke} strokeWidth="1.75" strokeLinejoin="round" />

        {hoverIdx !== null && (
          <g>
            <line
              x1={xOf(activeIdx)}
              x2={xOf(activeIdx)}
              y1={padT}
              y2={padT + plotH}
              className="chart-crosshair"
            />
            <circle cx={xOf(activeIdx)} cy={yOf(active.close)} r="3.5" fill={stroke} />
          </g>
        )}

        <text x={padL} y={H - 5} className="chart-axis-text">{points[0].date}</text>
        <text x={padL + plotW} y={H - 5} textAnchor="end" className="chart-axis-text">
          {points[points.length - 1].date}
        </text>
      </svg>
    </div>
  )
}

export function CompareChart({
  tickers,
  series,
  height = 260,
}: {
  tickers: string[]
  series: Record<string, ComparePoint[]>
  height?: number
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const nonEmpty = tickers.filter(t => (series[t]?.length ?? 0) >= 2)

  if (nonEmpty.length === 0) {
    return <div className="chart-empty">No overlapping chart history for these tickers.</div>
  }

  const refSeries = series[nonEmpty[0]]
  const len = Math.min(...nonEmpty.map(t => series[t].length))
  const W = 720
  const H = height
  const padL = 8
  const padR = 54
  const padT = 16
  const padB = 24
  const plotW = W - padL - padR
  const plotH = H - padT - padB

  const allPcts = nonEmpty.flatMap(t => series[t].slice(-len).map(p => p.pct))
  const min = Math.min(0, ...allPcts)
  const max = Math.max(0, ...allPcts)
  const span = max - min || 1

  const xOf = (i: number) => padL + (i / (len - 1)) * plotW
  const yOf = (v: number) => padT + ((max - v) / span) * plotH
  const activeIdx = hoverIdx !== null && hoverIdx < len ? hoverIdx : len - 1

  function handleMove(e: React.MouseEvent<SVGSVGElement>) {
    const rect = e.currentTarget.getBoundingClientRect()
    const relX = ((e.clientX - rect.left) / rect.width) * W
    const frac = Math.max(0, Math.min(1, (relX - padL) / plotW))
    setHoverIdx(Math.round(frac * (len - 1)))
  }

  const zeroY = yOf(0)

  return (
    <div className="chart-wrap">
      <div className="compare-legend">
        {nonEmpty.map((sym, idx) => {
          const pts = series[sym].slice(-len)
          const pt = pts[activeIdx]
          return (
            <div key={sym} className="compare-legend-item">
              <span className="compare-swatch" style={{ background: COMPARE_COLORS[idx % COMPARE_COLORS.length] }} />
              <span className="compare-legend-sym">{sym}</span>
              <span className={pt.pct >= 0 ? 'up' : 'down'}>{formatSignedPercent(pt.pct)}</span>
            </div>
          )
        })}
        <span className="chart-readout-date">{refSeries.slice(-len)[activeIdx]?.date}</span>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="chart-svg"
        onMouseMove={handleMove}
        onMouseLeave={() => setHoverIdx(null)}
        role="img"
        aria-label="Normalized performance comparison chart"
      >
        {[min, (min + max) / 2, max].map((v, i) => (
          <g key={i}>
            <line x1={padL} x2={padL + plotW} y1={yOf(v)} y2={yOf(v)} className="chart-grid" />
            <text x={padL + plotW + 6} y={yOf(v) + 3} className="chart-axis-text">
              {v >= 0 ? `+${v.toFixed(0)}%` : `${v.toFixed(0)}%`}
            </text>
          </g>
        ))}

        <line
          x1={padL}
          x2={padL + plotW}
          y1={zeroY}
          y2={zeroY}
          className="chart-zero-line"
        />

        {nonEmpty.map((sym, idx) => {
          const pts = series[sym].slice(-len)
          const d = pts
            .map((p, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i).toFixed(2)} ${yOf(p.pct).toFixed(2)}`)
            .join(' ')
          const color = COMPARE_COLORS[idx % COMPARE_COLORS.length]
          return (
            <g key={sym}>
              <path d={d} fill="none" stroke={color} strokeWidth="1.8" strokeLinejoin="round" />
              <circle cx={xOf(activeIdx)} cy={yOf(pts[activeIdx].pct)} r="3.2" fill={color} />
            </g>
          )
        })}

        {hoverIdx !== null && (
          <line
            x1={xOf(activeIdx)}
            x2={xOf(activeIdx)}
            y1={padT}
            y2={padT + plotH}
            className="chart-crosshair"
          />
        )}

        <text x={padL} y={H - 5} className="chart-axis-text">{refSeries.slice(-len)[0]?.date}</text>
        <text x={padL + plotW} y={H - 5} textAnchor="end" className="chart-axis-text">
          {refSeries.slice(-len)[len - 1]?.date}
        </text>
      </svg>
    </div>
  )
}
