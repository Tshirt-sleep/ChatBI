import { useState } from 'react'
import { chartDisplayLabel } from './chartLabels'

export type PieChartDatum = { label: string; value: number; color: string; id?: string | number }

const formatValue = (value: number, unit: string) => unit === 'CNY'
  ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
  : unit === 'percent' ? `${value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}%` : value.toLocaleString('zh-CN')

export function PieChart({ data, unit = 'CNY', label, selected, onSelect }: {
  data: PieChartDatum[]
  unit?: string
  label: string
  selected?: string
  onSelect?: (value: string) => void
}) {
  const [hovered, setHovered] = useState<number | null>(null)
  const total = data.reduce((sum, item) => sum + Math.max(0, item.value), 0)
  const cx = 150, cy = 150, radius = 126
  let currentAngle = -Math.PI / 2

  return <div className="interactive-pie-wrap">
    <svg className="interactive-pie" viewBox="0 0 300 300" role="img" aria-label={`${label}分类占比图`}>
      {total > 0 ? data.map((item, index) => {
        const portion = Math.max(0, item.value) / total
        const nextAngle = currentAngle + portion * Math.PI * 2
        const x1 = cx + radius * Math.cos(currentAngle), y1 = cy + radius * Math.sin(currentAngle)
        const x2 = cx + radius * Math.cos(nextAngle), y2 = cy + radius * Math.sin(nextAngle)
        const path = portion >= 0.999999
          ? `M ${cx} ${cy - radius} A ${radius} ${radius} 0 1 1 ${cx - 0.01} ${cy - radius} Z`
          : `M ${cx} ${cy} L ${x1} ${y1} A ${radius} ${radius} 0 ${portion > .5 ? 1 : 0} 1 ${x2} ${y2} Z`
        currentAngle = nextAngle
        const isSelected = selected === item.label
        return <path key={item.id ?? `${item.label}-${index}`} d={path} fill={item.color} className={`interactive-pie-slice${hovered === index ? ' hovered' : ''}${isSelected ? ' selected' : ''}`} tabIndex={0} role={onSelect ? 'button' : 'img'} aria-label={`${chartDisplayLabel(item.label)}，${formatValue(item.value, unit)}，占比 ${(portion * 100).toFixed(1)}%`} onMouseEnter={() => setHovered(index)} onMouseLeave={() => setHovered(null)} onFocus={() => setHovered(index)} onBlur={() => setHovered(null)} onClick={onSelect ? () => onSelect(item.label) : undefined} onKeyDown={onSelect ? (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect(item.label) } } : undefined}><title>{chartDisplayLabel(item.label)}：{formatValue(item.value, unit)}（{(portion * 100).toFixed(1)}%）</title></path>
      }) : <text x={cx} y={cy} textAnchor="middle" className="interactive-pie-empty">暂无可展示数据</text>}
    </svg>
    <div className="interactive-pie-tooltip" aria-live="polite">
      {hovered != null && data[hovered] && <><strong>{chartDisplayLabel(data[hovered].label)}</strong><span>{formatValue(data[hovered].value, unit)}</span><small>占比 {total ? `${(Math.max(0, data[hovered].value) / total * 100).toFixed(1)}%` : '0%'}</small></>}
    </div>
  </div>
}
