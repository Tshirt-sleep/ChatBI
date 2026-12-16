import { useMemo } from 'react'
import { chartDisplayLabel } from './chartLabels'

export type ColumnChartDatum = { label: string; value: number; id?: string | number }

const formatTick = (value: number, unit: string) => {
  const formatted = Math.abs(value) >= 10000
    ? `${(value / 10000).toLocaleString('zh-CN', { maximumFractionDigits: 1 })}万`
    : value.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
  return unit === 'CNY' ? `¥${formatted}` : unit === 'percent' ? `${formatted}%` : formatted
}

export function ColumnChart({ data, unit = 'CNY', label, selected, onSelect }: {
  data: ColumnChartDatum[]
  unit?: string
  label: string
  selected?: string
  onSelect?: (value: string) => void
}) {
  const width = 960
  const height = 360
  const left = 92
  const right = 24
  const top = 20
  const bottom = 88
  const plotWidth = width - left - right
  const plotHeight = height - top - bottom
  const values = data.map((item) => Number.isFinite(item.value) ? item.value : 0)
  const min = Math.min(0, ...values)
  const max = Math.max(0, ...values)
  const span = max - min || 1
  const tickStep = span / 4
  const zeroY = top + (max / span) * plotHeight
  const slotWidth = plotWidth / Math.max(data.length, 1)
  const barWidth = Math.min(34, Math.max(2, slotWidth * 0.42))
  const labelEvery = Math.max(1, Math.ceil(data.length / 12))
  const ticks = useMemo(() => Array.from({ length: 5 }, (_, index) => max - tickStep * index), [max, tickStep])

  return <div className="standard-column-chart">
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${label}柱状图`}>
      <defs><linearGradient id="chatbi-column-purple" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="#a58bd9" /><stop offset="100%" stopColor="#7658c9" /></linearGradient></defs>
      {ticks.map((tick, index) => {
        const y = top + index * plotHeight / 4
        return <g key={index}>
          <line x1={left} x2={width - right} y1={y} y2={y} className={Math.abs(tick) < span * 0.000001 ? 'column-grid zero' : 'column-grid'} />
          <text x={left - 12} y={y + 4} textAnchor="end" className="column-y-label">{formatTick(tick, unit)}</text>
        </g>
      })}
      {data.map((item, index) => {
        const value = values[index]
        const yValue = top + ((max - value) / span) * plotHeight
        const y = Math.min(zeroY, yValue)
        const barHeight = Math.max(1, Math.abs(zeroY - yValue))
        const x = left + index * slotWidth + (slotWidth - barWidth) / 2
        const visibleLabel = index % labelEvery === 0 || index === data.length - 1
        return <g key={item.id ?? `${item.label}-${index}`}>
          <rect x={x} y={y} width={barWidth} height={barHeight} rx="3" className={`column-bar${selected === item.label ? ' selected' : ''}${onSelect ? ' is-clickable' : ''}`} role={onSelect ? 'button' : undefined} tabIndex={onSelect ? 0 : undefined} aria-label={`${item.label}: ${formatTick(value, unit)}`} onClick={onSelect ? () => onSelect(item.label) : undefined} onKeyDown={onSelect ? (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect(item.label) } } : undefined}><title>{item.label}：{formatTick(value, unit)}</title></rect>
          {visibleLabel && <text x={left + index * slotWidth + slotWidth / 2} y={height - bottom + 20} textAnchor="end" transform={`rotate(-32 ${left + index * slotWidth + slotWidth / 2} ${height - bottom + 20})`} className="column-x-label"><title>{chartDisplayLabel(item.label)}</title>{chartDisplayLabel(item.label).length > 16 ? `${chartDisplayLabel(item.label).slice(0, 15)}…` : chartDisplayLabel(item.label)}</text>}
        </g>
      })}
      <line x1={left} x2={width - right} y1={zeroY} y2={zeroY} className="column-axis" />
    </svg>
  </div>
}
