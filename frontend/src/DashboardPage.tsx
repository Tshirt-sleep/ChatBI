import { FormEvent, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowDownRight, BarChart3, CircleAlert, Clock3, Database, Filter, MapPinned, RotateCcw, TrendingDown, TrendingUp, X } from 'lucide-react'
import { api, DashboardResult, ManagedPostgresSource, QueryResult } from './api'
import { AmapRegionMap } from './AmapRegionMap'
import { ColumnChart } from './ColumnChart'
import { PieChart } from './PieChart'
import { chartDisplayLabel } from './chartLabels'
import { SourcePicker } from './SourcePicker'

const dimensionOrder = ['region', 'channel', 'category', 'store', 'store_type', 'customer_type']
const formatValue = (value: number | null, unit: string) => value == null ? '暂不可用' : unit === 'CNY' ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : unit === 'percent' ? `${value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}%` : value.toLocaleString('zh-CN')
type ChartMode = 'line' | 'column' | 'pie' | 'table' | 'map'
const palette = ['#7658c9', '#a58bd9', '#5f9e88', '#e3a65e', '#6a91c9', '#d77f88', '#68aaa8', '#aa87ac']

export function DashboardPage() {
  const navigate = useNavigate()
  const [range, setRange] = useState<'last_n_days' | 'all' | 'custom'>('last_n_days')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [appliedFilters, setAppliedFilters] = useState<Record<string, string>>({})
  const initialPayload = { range: 'last_n_days' as const, filters: {} }
  const [data, setData] = useState<DashboardResult | null>(() => api.cachedDashboard('ecommerce-sql-demo-v1', initialPayload) ?? null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [chartModes, setChartModes] = useState<Record<string, ChartMode>>({})
  const [trendMetric, setTrendMetric] = useState('net_sales_amount')
  const [breakdownMetrics, setBreakdownMetrics] = useState<Record<string, string>>({})
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const [financialDimensions, setFinancialDimensions] = useState({ refund: 'category', profit: 'channel' })
  const [managedSources, setManagedSources] = useState<ManagedPostgresSource[]>([])
  const [sourceId, setSourceId] = useState('ecommerce-sql-demo-v1')

  const load = async (event?: FormEvent, filterSelection = filters, selectedRange = range, selectedStart = start, selectedEnd = end, force = false) => {
    event?.preventDefault()
    setBusy(true); setError('')
    try {
      // Database dashboard dimensions are fixed by the SQL source, not the legacy file mapping.
      const validFilters = Object.fromEntries(Object.entries(filterSelection).filter(([key, value]) => value && data?.filter_options[key]))
      setData(await api.dashboard(sourceId, { range: selectedRange, ...(selectedRange === 'custom' ? { start: selectedStart, end: selectedEnd } : {}), filters: validFilters, data_source_id: sourceId }, force))
      setAppliedFilters(validFilters)
      setLastUpdated(new Date())
    }
    catch (caught) { setError(caught instanceof Error ? caught.message : '仪表盘暂时无法加载，请重试。') }
    finally { setBusy(false) }
  }
  useEffect(() => { void api.managedPostgresSources().then((value) => setManagedSources(value.sources.filter((item) => item.status === 'ready'))).catch(() => setManagedSources([])) }, [])
  useEffect(() => {
    const payload = { range: 'last_n_days' as const, filters: {} }
    const cached = api.cachedDashboard(sourceId, { ...payload, data_source_id: sourceId }) ?? null
    setData(cached)
    setFilters({}); setRange('last_n_days'); setStart(''); setEnd('')
    void load(undefined, {}, 'last_n_days', '', '')
  }, [sourceId])

  const dimensionLabel = (key: string) => data?.filter_options[key]?.label || key
  const activeFilters = useMemo(() => Object.entries(appliedFilters).filter(([, value]) => value), [appliedFilters])
  const periodLabel = data ? (data.period.start && data.period.end ? `${data.period.start} 至 ${data.period.end}` : '全部时间') : '最近 30 天'
  const filterLabel = activeFilters.length ? `；筛选条件：${activeFilters.map(([key, value]) => `${dimensionLabel(key)}为${value}`).join('、')}` : ''
  const goAsk = (question: string) => navigate('/ask', { state: { question, dataSourceId: sourceId } })
  const askForMetric = (metricId: string) => {
    const label = data?.available_metrics.find((item) => item.key === metricId)?.label || metricId
    goAsk(`请查询${periodLabel}的${label}${filterLabel}。`)
  }
  const askForBreakdown = (dimension: string, metricId: string) => {
    const metric = data?.available_metrics.find((item) => item.key === metricId)?.label || metricId
    goAsk(`请按${dimensionLabel(dimension)}统计${periodLabel}的${metric}，并按${metric}从高到低排序${filterLabel}。`)
  }
  const exportCsv = () => {
    if (!data) return
    const rows: string[][] = [['类型', '日期/分组', '指标', '数值', '单位'], ['数据源', data.dataset.name, '', '', data.dataset.mode === 'business_demo_postgresql' ? '模拟数据' : 'PostgreSQL 数据源'], ['筛选条件', activeFilters.map(([key, value]) => `${dimensionLabel(key)}=${value}`).join('；') || '无', '', '', '']]
    for (const item of data.available_metrics) {
      const metric = data.metrics[item.key]
      if (metric) rows.push(['概览', `${data.period.start || ''} 至 ${data.period.end || ''}`, item.label, formatValue(metric.value, metric.unit), metric.unit === 'CNY' ? '人民币' : metric.unit])
    }
    const trend = data.trend
    if (trend) for (const point of trend.chart?.data || []) for (const series of trend.chart?.series || []) {
      const metric = trend.metrics[series.metric_id]
      rows.push(['趋势', String(point.label), metric?.label || series.label, formatValue(Number(point[series.metric_id] || 0), metric?.unit || 'CNY'), metric?.unit === 'CNY' ? '人民币' : metric?.unit || ''])
    }
    for (const [dimension, result] of Object.entries(data.breakdowns)) for (const group of result.groups) {
      const label = String(Object.values(group.dimensions)[0] ?? '未分类')
      for (const series of result.chart?.series || []) {
        const metric = result.metrics[series.metric_id]
        rows.push([dimensionLabel(dimension), label, metric?.label || series.label, formatValue(group.metrics[series.metric_id] ?? null, metric?.unit || 'CNY'), metric?.unit === 'CNY' ? '人民币' : metric?.unit || ''])
      }
    }
    const safe = (value: string) => /^[=+@\-\t\r]/.test(value) ? `'${value}` : value
    const csv = '\uFEFF' + rows.map((row) => row.map((value) => `"${safe(value).replaceAll('"', '""')}"`).join(',')).join('\r\n')
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `经营仪表盘-${new Date().toISOString().slice(0, 10)}.csv`; document.body.appendChild(anchor); anchor.click(); anchor.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <div className="dashboard-page">
    <div className="page-heading-row"><div><span className="eyebrow">BUSINESS OVERVIEW</span><h1>经营仪表盘</h1><p>从经营概览到趋势与区域结构；数据来自当前选择的 PostgreSQL 数据源。</p></div><div className="dashboard-heading-actions"><SourcePicker value={sourceId} options={[{ id: 'ecommerce-sql-demo-v1', name: '电商 SQL 演示库' }, ...managedSources.map((item) => ({ id: item.id, name: item.name }))]} onChange={setSourceId} ariaLabel="选择仪表盘数据源" /><button className="button button-soft" onClick={exportCsv} disabled={!data}><Database size={14} />导出 CSV</button><button className="button button-soft" onClick={() => void load(undefined, filters, range, start, end, true)} disabled={busy}><RotateCcw size={14} className={busy ? 'spin-icon' : ''} />{busy ? '刷新中…' : '刷新数据'}</button></div></div>
    <form className="dashboard-filters card-surface" onSubmit={(event) => void load(event)}>
      <div className="dashboard-filter-title"><Filter size={15} /><strong>筛选经营数据</strong><span>{data?.dataset.name || 'PostgreSQL'} · 只读</span></div>
      <div className="dashboard-filter-control"><label>统计周期</label><select value={range} onChange={(event) => setRange(event.target.value as typeof range)}><option value="last_n_days">最近 30 天</option><option value="all">全部时间</option><option value="custom">自定义区间</option></select></div>
      {range === 'custom' && <><div className="dashboard-filter-control"><label htmlFor="dashboard-start">开始日期</label><input id="dashboard-start" type="date" value={start} onChange={(event) => setStart(event.target.value)} required /></div><div className="dashboard-filter-control"><label htmlFor="dashboard-end">结束日期</label><input id="dashboard-end" type="date" value={end} onChange={(event) => setEnd(event.target.value)} required /></div></>}
      {dimensionOrder.filter((key) => data?.filter_options[key]).map((key) => <div className="dashboard-filter-control" key={key}><label>{dimensionLabel(key)}</label><select value={filters[key] || ''} onChange={(event) => setFilters((prior) => ({ ...prior, [key]: event.target.value }))}><option value="">全部</option>{data?.filter_options[key].values.map((value) => <option key={value} value={value}>{value}</option>)}</select></div>)}
      <div className="dashboard-filter-actions"><button className="button button-primary dashboard-apply" type="submit" disabled={busy}>{busy ? '计算中…' : '应用筛选'}</button>{(activeFilters.length > 0 || range !== 'last_n_days') && <button className="button button-soft" type="button" disabled={busy} onClick={() => { setFilters({}); setRange('last_n_days'); setStart(''); setEnd(''); void load(undefined, {}, 'last_n_days', '', '') }}><X size={13} />清除筛选</button>}</div>
    </form>
    {error && <div className="form-alert error-alert"><CircleAlert size={15} />{error}<button className="button button-soft" onClick={() => void load()}>重试</button></div>}
    {data?.limitations.map((item) => <div className="dashboard-limit-note" key={item}><CircleAlert size={14} />{item}</div>)}
    {data && <div className="dashboard-context"><span><Database size={13} />{data.dataset.mode === 'business_demo_postgresql' ? '模拟数据' : 'PostgreSQL 数据源'} · {data.dataset.name}</span><span><Clock3 size={13} />{data.period.start || '全部时间'} 至 {data.period.end || '全部时间'}</span>{lastUpdated && <span><RotateCcw size={12} />刷新于 {lastUpdated.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}</span>}{activeFilters.map(([key, value]) => <span key={key}>{dimensionLabel(key)}：{value}</span>)}</div>}
    {!data && !busy && !error && <div className="card-surface dashboard-empty">正在读取所选数据源的经营数据…</div>}
    {data && <>
      <div className="dashboard-section-intro"><div><strong>经营概览</strong><span>当前统计范围内的核心指标，点击卡片可带口径进入智能问数。</span></div></div><div className="dashboard-metric-grid">{data.available_metrics.map((item) => {
        const metric = data.metrics[item.key]
        const comparison = data.comparison?.[item.key]
        return <button type="button" className="dashboard-metric card-surface" key={item.key} onClick={() => askForMetric(item.key)} aria-label={`追问${item.label}`}><div className="dashboard-metric-head"><span>{item.label}</span><BarChart3 size={15} /></div><strong>{formatValue(metric?.value ?? null, metric?.unit || 'CNY')}</strong>{comparison ? <small className={comparison.delta != null && comparison.delta < 0 ? 'trend-negative' : 'trend-positive'}>{comparison.delta == null ? '无可比较的上一周期' : <>{comparison.delta < 0 ? <TrendingDown size={13} /> : <TrendingUp size={13} />}{comparison.change_pct == null ? formatValue(comparison.delta, metric?.unit || 'CNY') : `${comparison.change_pct > 0 ? '+' : ''}${comparison.change_pct}%`}</>}</small> : <small>当前筛选周期</small>}<em>{metric?.formula || item.formula}</em><span className="dashboard-card-ask">深入问数 <ArrowDownRight size={12} /></span></button>
      })}</div>
      {data.unavailable_metrics.length > 0 && <details className="dashboard-unavailable card-surface"><summary>有 {data.unavailable_metrics.length} 项指标暂不可用</summary><ul>{data.unavailable_metrics.map((item) => <li key={item.key}><strong>{item.label}</strong>：{item.reason || '缺少已确认的字段映射'}</li>)}</ul></details>}
      {data.trend && <section className="dashboard-panel card-surface"><div className="dashboard-panel-head"><div><h2>销售与经营趋势</h2><p>按日展示所选周期；金额和订单量分开展示，不共用坐标轴。</p></div><div className="dashboard-panel-controls"><label className="dashboard-inline-select">指标<select value={trendMetric} onChange={(event) => { const next = event.target.value; setTrendMetric(next); setChartModes((prior) => ({ ...prior, trend: next === 'order_count' ? 'column' : 'line' })) }}>{data.trend.chart?.series.map((item) => <option key={item.metric_id} value={item.metric_id}>{item.label}</option>)}</select></label><ChartModePicker value={chartModes.trend || trendDefault(data.trend)} options={['line','column','table']} onChange={(mode) => setChartModes((prior) => ({ ...prior, trend: mode }))} /><button className="button button-soft dashboard-ask-action" onClick={() => goAsk(`请分析${periodLabel}的${data.trend?.metrics[trendMetric]?.label || '净销售额'}每日变化趋势${filterLabel}。`)}>去智能问数 <ArrowDownRight size={13} /></button></div></div><TrendChart result={data.trend} mode={chartModes.trend || trendDefault(data.trend)} metricId={trendMetric} /></section>}
      {Object.entries(data.breakdowns).map(([key, result]) => { const mode = chartModes[key] || 'column'; const canPie = result.groups.length > 0 && result.groups.length <= 6; const metricId = breakdownMetrics[key] || result.chart?.series[0]?.metric_id || Object.keys(result.metrics)[0]; const modes: ChartMode[] = key === 'region' ? ['column',...(canPie ? ['pie' as const] : []),'map','table'] : ['column',...(canPie ? ['pie' as const] : []),'table']; return <section className="dashboard-panel card-surface" key={key}><div className="dashboard-panel-head"><div><h2>{dimensionLabel(key)}经营结构</h2><p>{key === 'region' ? '区域是数据库中的七大区分类；地图为方位示意，点击区域可作为全局筛选。' : '选择分组可下钻筛选整个仪表盘；切换展示方式不会改变统计口径。'}</p></div><div className="dashboard-panel-controls"><label className="dashboard-inline-select">指标<select value={metricId} onChange={(event) => setBreakdownMetrics((prior) => ({ ...prior, [key]: event.target.value }))}>{result.chart?.series.map((item) => <option key={item.metric_id} value={item.metric_id}>{item.label}</option>)}</select></label><ChartModePicker value={mode} options={modes} onChange={(next) => setChartModes((prior) => ({ ...prior, [key]: next }))} /><button className="button button-soft dashboard-ask-action" onClick={() => askForBreakdown(key, metricId)}>深入分析 <ArrowDownRight size={13} /></button></div><span>{result.groups.length} 个分组</span></div><BreakdownChart result={result} mode={mode} filterKey={key} selected={filters[key] || ''} metricId={metricId} onSelect={(value) => setFilters((prior) => ({ ...prior, [key]: prior[key] === value ? '' : value }))} /><div className="dashboard-drill-hint">点击分组后选择“应用筛选”，其他指标和图表会一并更新。</div></section>})}
      {(data.metrics.refund_amount || data.metrics.profit) && <div className="dashboard-section-intro"><div><strong>退款与贡献利润</strong><span>只展示此数据源已确认的财务口径；贡献利润不等同于企业会计利润。</span></div></div>}
      {(['refund','profit'] as const).map((kind) => { const metricId = kind === 'refund' ? 'refund_amount' : 'profit'; if (!data.metrics[metricId]) return null; const dimension = data.breakdowns[financialDimensions[kind]] ? financialDimensions[kind] : Object.keys(data.breakdowns)[0]; const result = data.breakdowns[dimension]; const modeKey = `financial_${kind}`; const mode = chartModes[modeKey] || 'column'; if (!result) return <section className="dashboard-panel card-surface" key={kind}><h2>{kind === 'refund' ? '退款分析' : '贡献利润结构'}</h2><div className="dashboard-empty-state">当前数据源没有已确认可用于此指标的分组维度。</div></section>; return <section className="dashboard-panel card-surface" key={kind}><div className="dashboard-panel-head"><div><h2>{kind === 'refund' ? '退款金额拆分' : '贡献利润拆分'}</h2><p>{data.metrics[metricId].formula}</p></div><div className="dashboard-panel-controls"><label className="dashboard-inline-select">按维度<select value={dimension} onChange={(event) => setFinancialDimensions((prior) => ({ ...prior, [kind]: event.target.value }))}>{Object.keys(data.breakdowns).map((key) => <option key={key} value={key}>{dimensionLabel(key)}</option>)}</select></label><ChartModePicker value={mode} options={['column','table']} onChange={(next) => setChartModes((prior) => ({ ...prior, [modeKey]: next }))} /><button className="button button-soft dashboard-ask-action" onClick={() => askForBreakdown(dimension, metricId)}>去智能问数 <ArrowDownRight size={13} /></button></div></div><BreakdownChart result={result} mode={mode} filterKey={dimension} selected={filters[dimension] || ''} metricId={metricId} onSelect={(value) => setFilters((prior) => ({ ...prior, [dimension]: prior[dimension] === value ? '' : value }))} /><div className="dashboard-drill-hint">点击分组后应用筛选，可联动查看对应经营指标。</div></section>})}
      {!data.trend && <section className="dashboard-panel card-surface"><h2>趋势暂不可用</h2><p>当前 SQL 数据源没有可用的日期趋势字段，因此按全量数据展示，不提供趋势比较。</p></section>}
    </>}
  </div>
}

function ChartModePicker({ value, options, onChange }: { value: ChartMode; options: ChartMode[]; onChange: (mode: ChartMode) => void }) {
  const labels: Record<ChartMode, string> = { line: '折线', column: '柱状', pie: '扇形', table: '表格', map: '地图' }
  return <div className="dashboard-chart-modes" role="group" aria-label="图表类型">{options.map((option) => <button key={option} type="button" aria-pressed={value === option} className={value === option ? 'active' : ''} onClick={() => onChange(option)}>{option === 'map' && <MapPinned size={12} />}{labels[option]}</button>)}</div>
}

function TrendChart({ result, mode, metricId }: { result: QueryResult; mode: ChartMode; metricId: string }) {
  const points = result.chart?.data || []
  const keys = result.chart?.series.map((item) => item.metric_id) || []
  if (!points.length || !keys.length) return <div className="dashboard-empty-state">当前范围没有可绘制的趋势数据。</div>
  const key = keys.includes(metricId) ? metricId : keys[0]
  const values = points.map((point) => Number(point[key] || 0))
  const unit = result.metrics[key]?.unit || 'CNY'
  if (mode === 'table') return <div className="dashboard-chart-table-wrap"><table className="dashboard-chart-table"><thead><tr><th>日期</th><th>{result.metrics[key]?.label || key}</th></tr></thead><tbody>{points.map((point, index) => <tr key={`${point.label}-${index}`}><td>{String(point.label)}</td><td>{formatValue(values[index], unit)}</td></tr>)}</tbody></table></div>
  const max = Math.max(...values, 1), min = Math.min(...values, 0)
  const width = 900, height = 250, pad = 26
  const coords = values.map((value, index) => `${pad + index * (width - pad * 2) / Math.max(points.length - 1, 1)},${height - pad - (value - min) / Math.max(max - min, 1) * (height - pad * 2)}`)
  if (mode === 'column') return <ColumnChart data={points.map((point, index) => ({ id: index, label: String(point.label), value: Number(point[key] || 0) }))} unit={unit} label={result.metrics[key]?.label || key} />
  return <div className="dashboard-trend"><svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${result.metrics[key]?.label || key}趋势`}><path className="dashboard-chart-axis" d={`M ${pad} ${height - pad} H ${width - pad}`} /><polyline points={coords.join(' ')} /><g>{coords.map((coord, index) => { const [cx, cy] = coord.split(','); return <circle key={index} cx={cx} cy={cy} r="3"><title>{String(points[index].label)}：{formatValue(values[index], unit)}</title></circle> })}</g></svg><div>{points.filter((_, index) => index === 0 || index === points.length - 1 || index % Math.ceil(points.length / 6) === 0).map((point, index) => <span key={`${point.label}-${index}`}>{point.label}</span>)}</div></div>
}

function trendDefault(result: QueryResult): ChartMode {
  const key = result.chart?.series[0]?.metric_id
  return key === 'order_count' || result.metrics[key || '']?.unit === 'count' ? 'column' : 'line'
}

function BreakdownChart({ result, mode, filterKey, selected, metricId, onSelect }: { result: QueryResult; mode: ChartMode; filterKey: string; selected: string; metricId: string; onSelect: (value: string) => void }) {
  const metricKey = result.chart?.series.some((item) => item.metric_id === metricId) ? metricId : result.chart?.series[0]?.metric_id || Object.keys(result.metrics)[0]
  const metric = result.metrics[metricKey]
  const rows = result.groups.map((group, index) => ({ label: String(Object.values(group.dimensions)[0] ?? '未分类'), value: Number(group.metrics[metricKey] ?? 0), index }))
  const max = Math.max(...rows.map((row) => row.value), 1), total = rows.reduce((sum, row) => sum + row.value, 0)
  if (!rows.length) return <div className="dashboard-empty-state">当前筛选范围内没有{metric?.label || '指标'}分组数据，请调整时间或筛选条件。</div>
  if (mode === 'map' && filterKey === 'region') return <AmapRegionMap rows={rows} max={max} metric={metric} selected={selected} onSelect={onSelect} />
  if (mode === 'table') return <div className="dashboard-chart-table-wrap"><table className="dashboard-chart-table"><thead><tr><th>{filterKey}</th><th>{metric?.label || metricKey}</th><th>占比</th></tr></thead><tbody>{rows.map((row) => <tr key={row.index}><td><button type="button" className="dashboard-table-drill" onClick={() => onSelect(row.label)}>{row.label}</button></td><td>{formatValue(row.value, metric?.unit || 'CNY')}</td><td>{total ? `${(row.value / total * 100).toFixed(1)}%` : '—'}</td></tr>)}</tbody></table></div>
  if (mode === 'pie') {
    return <div className="dashboard-pie-layout"><PieChart data={rows.map((row) => ({ id: row.index, label: row.label, value: row.value, color: palette[row.index % palette.length] }))} unit={metric?.unit || 'CNY'} label={metric?.label || metricKey} selected={selected} onSelect={onSelect} /><div className="dashboard-pie-legend">{rows.map((row) => <button key={row.index} type="button" className={selected === row.label ? 'selected' : ''} onClick={() => onSelect(row.label)}><i style={{ background: palette[row.index % palette.length] }} /><span>{chartDisplayLabel(row.label)}</span><strong>{total ? `${(row.value / total * 100).toFixed(1)}%` : '0%'}</strong><small>{formatValue(row.value, metric?.unit || 'CNY')}</small></button>)}</div></div>
  }
  return <ColumnChart data={rows.map((row) => ({ id: row.index, label: row.label, value: row.value }))} unit={metric?.unit || 'CNY'} label={metric?.label || metricKey} selected={selected} onSelect={onSelect} />
}


