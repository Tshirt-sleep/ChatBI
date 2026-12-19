import { useEffect, useMemo, useState } from 'react'
import { Check, CircleAlert, Database, LoaderCircle, Pencil, Plus, Save, X } from 'lucide-react'
import { api, CustomMetric, DemoBusinessSource, ManagedPostgresSource, MetricView, SemanticEntry, SemanticModel } from './api'

type Metric = { id: string; label: string; aliases: string[]; definition: string; formula: string; dependencies: string; available: boolean; reason?: string; custom?: boolean }
type Dimension = { id: string; label: string; aliases: string[]; field?: string; operations?: string; definition: string }

const metrics: Metric[] = [
  { id: 'sales_amount', label: '销售额', aliases: ['成交总额', '销售总额', '销售总金额', 'GMV'], definition: '有效订单商品成交金额合计，退款前口径。', formula: 'SUM(sales_amount)；商品粒度使用 SUM(line_amount)', dependencies: 'v_valid_order_financials.sales_amount / v_valid_item_financials.line_amount', available: true },
  { id: 'net_sales_amount', label: '净销售额', aliases: ['净销额', '净成交额', '实收', '实付', '到账金额', '回款金额'], definition: '有效订单商品成交金额扣除已确认成功退款金额。', formula: 'SUM(net_sales_amount)', dependencies: 'v_valid_order_financials.net_sales_amount / v_valid_item_financials.net_sales_amount', available: true },
  { id: 'order_count', label: '有效订单数', aliases: ['有效订单量', '订单量', '成交单量', '成交笔数', '有效单量'], definition: '按唯一订单编号去重；退款订单仍属于有效订单，排除待付款、取消和关闭订单。', formula: 'COUNT(DISTINCT order_id)', dependencies: 'v_valid_order_financials.order_id', available: true },
  { id: 'average_order_value', label: '客单价', aliases: ['AOV', '平均订单金额', '平均每单金额', '每单金额', '单均金额'], definition: '当前查询范围的净销售额除以有效订单数。', formula: 'SUM(net_sales_amount) / NULLIF(COUNT(DISTINCT order_id), 0)', dependencies: '净销售额 + 唯一订单编号', available: true },
  { id: 'profit', label: '贡献利润', aliases: ['利润', '盈利', '利润额'], definition: '演示库模拟账本口径，不代表企业会计利润。', formula: 'SUM(contribution_profit) = 净销售额 − 商品成本 − 平台费用 − 履约成本 − 营销成本', dependencies: 'v_valid_order_financials.contribution_profit / v_valid_item_financials.contribution_profit', available: true },
  { id: 'refund_amount', label: '退款金额', aliases: ['退款额', '退货退款', '售后退款'], definition: '仅汇总已确认成功的退款金额。', formula: '订单粒度 SUM(refund_amount)；商品粒度 SUM(confirmed_refund_amount)', dependencies: 'v_valid_order_financials.refund_amount / v_valid_item_financials.confirmed_refund_amount', available: true },
  { id: 'visitor_count', label: '访客数 / 访问量', aliases: ['UV', '独立访客', '访客量', '访问人数'], definition: '当前演示库没有访客或流量数据。', formula: '未提供', dependencies: '缺少流量表及可靠统计粒度', available: false, reason: '演示库无访客/流量表' },
  { id: 'conversion_rate', label: '转化率', aliases: ['成交转化率', '购买转化率'], definition: '需要订单数与访客数处于可关联的同一统计范围。', formula: '未提供', dependencies: '缺少可与订单可靠关联的访客分母', available: false, reason: '演示库不支持可靠转化率' },
]

const dimensions: Dimension[] = [
  { id: 'date', label: '日期', aliases: ['交易日期', '成交时间', '支付时间', '下单时间'], definition: '用于时间筛选、趋势和周期对比的业务日期。', field: 'order_date', operations: '时间筛选、趋势、周期对比、分组' },
  { id: 'region', label: '区域', aliases: ['大区', '地区', '区域名称'], definition: '数据集中已确认的区域字段。', field: 'sales_region', operations: '筛选、分组、下钻' },
  { id: 'channel', label: '销售渠道', aliases: ['渠道', '销售平台', '订单来源'], definition: '数据集中已确认的销售渠道字段。', field: 'sales_channel', operations: '筛选、分组、下钻' },
  { id: 'category', label: '商品品类', aliases: ['类目', '商品类别', '产品类别'], definition: '商品所属品类；仅按商品明细粒度使用。', field: 'category', operations: '筛选、分组、下钻（商品明细粒度）' },
  { id: 'product', label: '商品名称', aliases: ['SKU', '货号', '商品标题', '产品名称'], definition: '商品名称；仅按商品明细粒度使用。', field: 'product_name', operations: '筛选、分组、明细核对（商品明细粒度）' },
]

const unavailableDimensions = [
  ['province', '省份'], ['city', '城市'], ['product_code', '商品编码'], ['store', '门店 / 店铺'], ['store_type', '门店类型'], ['customer_type', '客户类型'], ['order_status', '订单状态筛选'],
]
const SOURCE_ID = 'ecommerce-sql-demo-v1'
const splitTerms = (value: string) => value.split(/[，,、\n]/).map((item) => item.trim()).filter(Boolean)
const defaultEntry = (item: { label: string; definition: string; aliases: string[] }): SemanticEntry => ({ label: item.label, english_name: '', definition: item.definition, english_definition: '', aliases: item.aliases, ambiguity_terms: [] })
const metricFormula = (item: CustomMetric) => item.operation === 'ratio' ? `${item.numerator_operation.toUpperCase()}(${item.numerator_field}) / NULLIF(${item.denominator_operation.toUpperCase()}(${item.denominator_field}), 0)` : `${item.operation.toUpperCase()}(${item.field})`
const firstColumn = (view?: MetricView) => Object.keys(view?.columns || {})[0] || ''
const firstNumericColumn = (view?: MetricView) => Object.entries(view?.columns || {}).find(([, type]) => /int|numeric|decimal|real|double|float|money/i.test(type))?.[0] || firstColumn(view)

export function MetricsPage({ source, loading = false }: { source: DemoBusinessSource | null; loading?: boolean }) {
  const connected = source?.status === 'connected'
  const initial = useMemo<SemanticModel['config']>(() => ({
    metrics: Object.fromEntries(metrics.map((item) => [item.id, defaultEntry(item)])),
    dimensions: Object.fromEntries(dimensions.map((item) => [item.id, defaultEntry(item)])),
    custom_metrics: [],
  }), [])
  const [config, setConfig] = useState(initial)
  const [savedConfig, setSavedConfig] = useState(initial)
  const [managedSources, setManagedSources] = useState<ManagedPostgresSource[]>([])
  const [managedSourcesLoading, setManagedSourcesLoading] = useState(true)
  const [managedSourcesError, setManagedSourcesError] = useState('')
  const [selectedSourceId, setSelectedSourceId] = useState(SOURCE_ID)
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [availableViews, setAvailableViews] = useState<Record<string, MetricView>>({})
  const [availableViewsError, setAvailableViewsError] = useState('')
  const [loadingSemanticModel, setLoadingSemanticModel] = useState(true)
  const [draftMetric, setDraftMetric] = useState<Partial<CustomMetric> | null>(null)
  const [validatingMetric, setValidatingMetric] = useState(false)

  useEffect(() => {
    let active = true
    api.managedPostgresSources().then((result) => { if (active) setManagedSources(result.sources || []) })
      .catch((caught) => { if (active) { setManagedSources([]); setManagedSourcesError(caught instanceof Error ? caught.message : '个人数据源列表加载失败。') } })
      .finally(() => { if (active) setManagedSourcesLoading(false) })
    return () => { active = false }
  }, [])

  const selectedManagedSource = managedSources.find((item) => item.id === selectedSourceId)
  const sourceMetrics: Metric[] = selectedManagedSource ? selectedManagedSource.metrics.map((mapped) => {
    const base = metrics.find((item) => item.id === mapped.id)
    return { id: mapped.id, label: base?.label || mapped.id, aliases: base?.aliases || [], definition: mapped.definition || base?.definition || '已确认字段映射的业务指标。', formula: '按照当前数据源已确认口径计算；表达式由服务端固定。', dependencies: mapped.column || '已确认字段映射', available: true }
  }) : metrics
  const shownMetrics: Metric[] = [...sourceMetrics, ...(config.custom_metrics || []).map((item) => ({ id: item.id, label: item.label, aliases: item.aliases, definition: item.definition, formula: metricFormula(item), dependencies: `${item.source_view} · ${item.field || `${item.numerator_field} / ${item.denominator_field}`} · ${item.grain === 'item' ? '商品明细粒度' : '订单粒度'}`, available: true, custom: true }))]
  const shownDimensions = selectedManagedSource ? selectedManagedSource.dimensions.map((mapped) => {
    const base = dimensions.find((item) => item.id === mapped.id)
    return { id: mapped.id, label: base?.label || mapped.id, aliases: base?.aliases || [], definition: base?.definition || '已确认字段映射的分析维度。', field: mapped.column || '已确认字段映射', operations: '筛选与分组' }
  }) : dimensions

  useEffect(() => {
    let active = true
    // The semantic `metrics` map contains only registered built-ins. Custom
    // definitions live in `custom_metrics` and must never be duplicated here.
    const sourceMetrics = selectedManagedSource ? selectedManagedSource.metrics.map((mapped) => {
      const base = metrics.find((item) => item.id === mapped.id)
      return { id: mapped.id, label: base?.label || mapped.id, aliases: base?.aliases || [], definition: mapped.definition || base?.definition || '已确认字段映射的业务指标。' }
    }) : metrics
      const sourceDimensions = selectedManagedSource ? shownDimensions : dimensions
    const defaults: SemanticModel['config'] = {
      metrics: Object.fromEntries(sourceMetrics.map((item) => [item.id, defaultEntry(item)])),
      dimensions: Object.fromEntries(sourceDimensions.map((item) => [item.id, defaultEntry(item)])),
      custom_metrics: [],
    }
    setAvailableViews({}); setAvailableViewsError(''); setLoadingSemanticModel(true)
    api.semanticModel(selectedSourceId).then((model) => {
      if (!active) return
      const nextConfig = {
        metrics: { ...defaults.metrics, ...Object.fromEntries(Object.entries(model.config.metrics || {}).filter(([id]) => id in defaults.metrics)) },
        dimensions: { ...defaults.dimensions, ...Object.fromEntries(Object.entries(model.config.dimensions || {}).filter(([id]) => id in defaults.dimensions)) },
        custom_metrics: model.config.custom_metrics || [],
      }
      setAvailableViews(model.available_views || {})
      setAvailableViewsError(model.available_views_error || '')
      setConfig(nextConfig); setSavedConfig(nextConfig)
    }).catch((caught) => { if (active) setError(caught instanceof Error ? caught.message : '读取语义配置失败。') }).finally(() => { if (active) setLoadingSemanticModel(false) })
    return () => { active = false }
  }, [selectedSourceId, managedSources])

  const update = (kind: 'metrics' | 'dimensions', id: string, key: keyof SemanticEntry, value: string | string[]) => {
    setConfig((current) => ({ ...current, [kind]: { ...current[kind], [id]: { ...current[kind][id], [key]: value } } }))
  }
  const save = async () => {
    setSaving(true); setError(''); setNotice('')
    try {
      const baseMetrics = selectedManagedSource ? selectedManagedSource.metrics.map((mapped) => {
        const base = metrics.find((item) => item.id === mapped.id)
        return { id: mapped.id, label: base?.label || mapped.id, aliases: base?.aliases || [], definition: mapped.definition || base?.definition || '已确认字段映射的业务指标。' }
      }) : metrics
      const baseDimensions = selectedManagedSource ? shownDimensions : dimensions
      const allowedMetricIds = new Set(baseMetrics.map((item) => item.id))
      const allowedDimensionIds = new Set(baseDimensions.map((item) => item.id))
      const payload: SemanticModel['config'] = {
        metrics: Object.fromEntries(Object.entries(config.metrics).filter(([id]) => allowedMetricIds.has(id))),
        dimensions: Object.fromEntries(Object.entries(config.dimensions).filter(([id]) => allowedDimensionIds.has(id))),
        custom_metrics: config.custom_metrics || [],
      }
      const model = await api.saveSemanticModel(selectedSourceId, payload)
      const nextConfig: SemanticModel['config'] = { metrics: { ...Object.fromEntries(baseMetrics.map((item) => [item.id, defaultEntry(item)])), ...model.config.metrics }, dimensions: { ...Object.fromEntries(baseDimensions.map((item) => [item.id, defaultEntry(item)])), ...model.config.dimensions }, custom_metrics: model.config.custom_metrics || [] }
      setConfig(nextConfig); setSavedConfig(nextConfig)
      setEditing(false); setNotice('语义配置和已验证的新指标已保存。新建问数对话后生效。')
    } catch (caught) { setError(caught instanceof Error ? caught.message : '保存语义配置失败。') }
    finally { setSaving(false) }
  }

  const beginCustomMetric = () => {
    const [viewName, view] = Object.entries(availableViews)[0] || []
    if (!viewName || !view) { setError(availableViewsError || '当前数据源没有可用的已授权语义视图或字段，暂时不能创建指标。请刷新数据源结构并重新确认授权视图映射。'); return }
    setError(''); setNotice('')
    const numericField = firstNumericColumn(view)
    setDraftMetric({ label: '', english_name: '', definition: '', english_definition: '', source_view: viewName, grain: view.grain, operation: 'sum', field: numericField, numerator_field: numericField, numerator_operation: 'sum', denominator_field: firstColumn(view), denominator_operation: 'count_distinct', aggregation_rule: 'additive', unit: 'CNY', scope: '', filters: [], aliases: [], ambiguity_terms: [] })
  }
  const updateDraft = (key: keyof CustomMetric, value: unknown) => setDraftMetric((current) => current ? { ...current, [key]: value } : current)
  const validateDraftMetric = async () => {
    if (!draftMetric) return
    if (!Object.keys(availableViews[draftMetric.source_view || '']?.columns || {}).length) { setError(availableViewsError || '授权视图没有可用字段。请刷新数据源结构并重新确认授权视图后再试。'); return }
    setValidatingMetric(true); setError(''); setNotice('')
    try {
      const result = await api.validateCustomMetric(selectedSourceId, draftMetric)
      const next = [...(config.custom_metrics || []).filter((item) => item.id !== result.metric.id), result.metric]
      const nextConfig = { ...config, custom_metrics: next }
      setConfig(nextConfig); setDraftMetric(null)
      setNotice(`“${result.metric.label}”已通过服务端字段、公式和只读执行验证。点击“保存语义”后才会加入当前账户问数目录。`)
    } catch (caught) { setError(caught instanceof Error ? caught.message : '指标验证失败，请检查字段和公式。') }
    finally { setValidatingMetric(false) }
  }
  const updateCustomMetric = (id: string, key: keyof CustomMetric, value: unknown) => setConfig((current) => ({
    ...current,
    custom_metrics: (current.custom_metrics || []).map((item) => item.id === id ? { ...item, [key]: value } : item),
  }))
  const customEditor = (item: CustomMetric) => <div className="semantic-edit-form">
    <label>中文名称<input value={item.label} maxLength={120} onChange={(event) => updateCustomMetric(item.id, 'label', event.target.value)} /></label>
    <label>English name<input value={item.english_name} maxLength={120} onChange={(event) => updateCustomMetric(item.id, 'english_name', event.target.value)} /></label>
    <label className="semantic-edit-wide">业务定义<textarea value={item.definition} maxLength={1000} rows={2} onChange={(event) => updateCustomMetric(item.id, 'definition', event.target.value)} /></label>
    <label className="semantic-edit-wide">English definition<textarea value={item.english_definition} maxLength={1000} rows={2} onChange={(event) => updateCustomMetric(item.id, 'english_definition', event.target.value)} /></label>
    <label className="semantic-edit-wide">常用说法（逗号分隔）<input value={item.aliases.join('，')} onChange={(event) => updateCustomMetric(item.id, 'aliases', splitTerms(event.target.value))} /></label>
    <label className="semantic-edit-wide">歧义词（逗号分隔）<input value={item.ambiguity_terms.join('，')} onChange={(event) => updateCustomMetric(item.id, 'ambiguity_terms', splitTerms(event.target.value))} /></label>
    <label>单位<select value={item.unit} onChange={(event) => updateCustomMetric(item.id, 'unit', event.target.value)}><option value="CNY">人民币金额</option><option value="count">数量</option><option value="percent">百分比</option><option value="days">天</option><option value="items">件</option><option value="other">其他</option></select></label>
    <label>可聚合规则<select value={item.aggregation_rule} onChange={(event) => updateCustomMetric(item.id, 'aggregation_rule', event.target.value)}><option value="additive">可加总</option><option value="semi_additive">部分维度可加总</option><option value="non_additive">不可直接加总</option></select></label>
    <label className="semantic-edit-wide">适用范围<textarea value={item.scope} maxLength={500} rows={2} onChange={(event) => updateCustomMetric(item.id, 'scope', event.target.value)} /></label>
    <div className="semantic-edit-wide"><small>计算方式、字段与过滤条件在当前版本创建后锁定；如需更改，请删除后重新创建并验证。</small><button type="button" className="button button-soft" onClick={() => setConfig((current) => ({ ...current, custom_metrics: current.custom_metrics.filter((candidate) => candidate.id !== item.id) }))}><X size={13} />删除此指标</button></div>
  </div>

  const editor = (kind: 'metrics' | 'dimensions', id: string) => {
    const entry = config[kind][id]
    return <div className="semantic-edit-form">
      <label>中文名称<input value={entry.label} maxLength={120} onChange={(event) => update(kind, id, 'label', event.target.value)} /></label>
      <label>English name<input value={entry.english_name} maxLength={120} onChange={(event) => update(kind, id, 'english_name', event.target.value)} placeholder="Optional" /></label>
      <label className="semantic-edit-wide">业务定义<textarea value={entry.definition} maxLength={1000} rows={2} onChange={(event) => update(kind, id, 'definition', event.target.value)} /></label>
      <label className="semantic-edit-wide">English definition<textarea value={entry.english_definition} maxLength={1000} rows={2} onChange={(event) => update(kind, id, 'english_definition', event.target.value)} placeholder="Optional" /></label>
      <label className="semantic-edit-wide">常用说法（用逗号分隔）<textarea value={entry.aliases.join('，')} rows={2} onChange={(event) => update(kind, id, 'aliases', splitTerms(event.target.value))} /></label>
      <label className="semantic-edit-wide">歧义词（用逗号分隔）<textarea value={entry.ambiguity_terms.join('，')} rows={1} onChange={(event) => update(kind, id, 'ambiguity_terms', splitTerms(event.target.value))} placeholder="与其他语义的常用说法冲突时，系统会要求澄清" /></label>
    </div>
  }

  return <div className="metrics-page metrics-page-embedded">
    <div className="metrics-intro card-surface"><span className="metrics-intro-icon"><Database size={18} /></span><div className="metrics-intro-heading"><strong>{selectedManagedSource?.name || '电商 SQL 演示库'}指标语义目录</strong><span className="semantic-profile-source">账户 / 演示会话配置 · 计算口径受保护</span><label className="semantic-source-picker"><span>当前数据源</span><select aria-label="切换指标语义数据源" value={selectedSourceId} onChange={(event) => { setSelectedSourceId(event.target.value); setEditing(false); setDraftMetric(null); setError(''); setNotice('') }}><option value={SOURCE_ID}>电商 SQL 演示库</option>{managedSources.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.status === 'ready' ? '可问数' : item.mapping_confirmed ? '已配置' : '待配置'}</option>)}</select></label>{managedSourcesLoading && <small className="semantic-source-loading">正在读取个人数据源…</small>}</div><p>你可以维护现有语义，也可以通过授权视图中的字段和受限计算方式新增指标。新增指标需通过服务端验证后才可问数。</p><div className="semantic-edit-actions">{editing ? <><button className="button button-soft" type="button" onClick={() => { setConfig(savedConfig); setEditing(false); setDraftMetric(null); setError(''); setNotice('') }} disabled={saving}><X size={14} />取消</button><button className="button button-soft" type="button" onClick={beginCustomMetric} disabled={saving || loadingSemanticModel}><Plus size={14} />{loadingSemanticModel ? '读取字段…' : '新增指标'}</button><button className="button button-primary" type="button" onClick={() => void save()} disabled={saving}><Save size={14} />{saving ? '保存中…' : '保存语义'}</button></> : <button className="button button-primary" type="button" onClick={() => { setEditing(true); setNotice(''); setError('') }}><Pencil size={14} />编辑业务语义</button>}</div></div>
    {managedSourcesError && <div className="metrics-caveat semantic-edit-error" role="alert"><CircleAlert size={14} />{managedSourcesError}。请到“数据源概览”刷新个人 PostgreSQL 状态后重试。</div>}
    {draftMetric && <section className="semantic-edit-form custom-metric-builder card-surface" aria-label="新增自定义指标"><h3>新增并验证指标</h3>
      <label>指标名称<input value={draftMetric.label || ''} maxLength={120} onChange={(event) => updateDraft('label', event.target.value)} /></label>
      <label>English name<input value={draftMetric.english_name || ''} maxLength={120} onChange={(event) => updateDraft('english_name', event.target.value)} placeholder="Optional" /></label>
      <label className="semantic-edit-wide">业务定义<textarea value={draftMetric.definition || ''} maxLength={1000} rows={2} onChange={(event) => updateDraft('definition', event.target.value)} /></label>
      <label className="semantic-edit-wide">English definition<textarea value={draftMetric.english_definition || ''} maxLength={1000} rows={2} onChange={(event) => updateDraft('english_definition', event.target.value)} placeholder="Optional" /></label>
      <label>数据源<select value={selectedSourceId} disabled><option value={selectedSourceId}>{selectedManagedSource?.name || '电商 SQL 演示库'}</option></select></label>
      <label>授权视图<select value={draftMetric.source_view || ''} onChange={(event) => { const view = availableViews[event.target.value]; if (!view) return; const numericField = firstNumericColumn(view); updateDraft('source_view', event.target.value); updateDraft('grain', view.grain); updateDraft('field', numericField); updateDraft('numerator_field', numericField); updateDraft('denominator_field', firstColumn(view)) }}>{Object.entries(availableViews).map(([name]) => <option key={name} value={name}>{name}</option>)}</select></label>
      <label>数据粒度<select value={draftMetric.grain || 'order'} disabled><option value="order">订单粒度（视图已确认）</option><option value="item">商品明细粒度（视图已确认）</option></select></label>
      <label>计算方式<select value={draftMetric.operation || 'sum'} onChange={(event) => updateDraft('operation', event.target.value)}><option value="sum">求和 SUM</option><option value="avg">平均 AVG</option><option value="count">计数 COUNT</option><option value="count_distinct">去重计数 COUNT DISTINCT</option><option value="min">最小值 MIN</option><option value="max">最大值 MAX</option><option value="ratio">比率（分子 ÷ 分母）</option></select></label>
      {draftMetric.operation === 'ratio' ? <><label>分子聚合<select value={draftMetric.numerator_operation || 'sum'} onChange={(event) => updateDraft('numerator_operation', event.target.value)}>{['sum','avg','count','count_distinct','min','max'].map((op) => <option key={op} value={op}>{op.toUpperCase()}</option>)}</select></label><label>分子字段<select value={draftMetric.numerator_field || ''} onChange={(event) => updateDraft('numerator_field', event.target.value)}>{Object.entries(availableViews[draftMetric.source_view || '']?.columns || {}).map(([field, type]) => <option key={field} value={field}>{field} · {type}</option>)}{!Object.keys(availableViews[draftMetric.source_view || '']?.columns || {}).length && <option value="">未加载到字段</option>}</select></label><label>分母聚合<select value={draftMetric.denominator_operation || 'count_distinct'} onChange={(event) => updateDraft('denominator_operation', event.target.value)}>{['sum','avg','count','count_distinct','min','max'].map((op) => <option key={op} value={op}>{op.toUpperCase()}</option>)}</select></label><label>分母字段<select value={draftMetric.denominator_field || ''} onChange={(event) => updateDraft('denominator_field', event.target.value)}>{Object.entries(availableViews[draftMetric.source_view || '']?.columns || {}).map(([field, type]) => <option key={field} value={field}>{field} · {type}</option>)}{!Object.keys(availableViews[draftMetric.source_view || '']?.columns || {}).length && <option value="">未加载到字段</option>}</select></label></> : <label>计算字段<select value={draftMetric.field || ''} onChange={(event) => updateDraft('field', event.target.value)}>{Object.entries(availableViews[draftMetric.source_view || '']?.columns || {}).map(([field, type]) => <option key={field} value={field}>{field} · {type}</option>)}{!Object.keys(availableViews[draftMetric.source_view || '']?.columns || {}).length && <option value="">未加载到字段</option>}</select>{!Object.keys(availableViews[draftMetric.source_view || '']?.columns || {}).length && <small className="custom-metric-field-help">{availableViewsError || '授权视图字段尚未加载。请刷新数据源，再重新确认授权视图映射。'}</small>}</label>}
      <label>单位<select value={draftMetric.unit || 'CNY'} onChange={(event) => updateDraft('unit', event.target.value)}><option value="CNY">人民币金额</option><option value="count">数量</option><option value="percent">百分比</option><option value="days">天</option><option value="items">件</option><option value="other">其他</option></select></label>
      <label>可聚合规则<select value={draftMetric.aggregation_rule || 'additive'} onChange={(event) => updateDraft('aggregation_rule', event.target.value)}><option value="additive">可加总</option><option value="semi_additive">部分维度可加总</option><option value="non_additive">不可直接加总</option></select></label>
      <label className="semantic-edit-wide">适用范围<textarea value={draftMetric.scope || ''} maxLength={500} rows={2} onChange={(event) => updateDraft('scope', event.target.value)} placeholder="说明该指标适用于哪些订单、状态或业务范围" /></label>
      <label className="semantic-edit-wide">常用说法（逗号分隔）<input value={(draftMetric.aliases || []).join('，')} onChange={(event) => updateDraft('aliases', splitTerms(event.target.value))} /></label>
      <label className="semantic-edit-wide">歧义词（逗号分隔）<input value={(draftMetric.ambiguity_terms || []).join('，')} onChange={(event) => updateDraft('ambiguity_terms', splitTerms(event.target.value))} placeholder="有多个指标都可能对应时填写；问数时会先列出选项" /></label>
      <div className="semantic-edit-wide custom-metric-filter"><strong>指标过滤条件</strong>{(draftMetric.filters || []).map((filter, index) => <div key={index}><select value={filter.field} onChange={(event) => { const next = [...(draftMetric.filters || [])]; next[index] = { ...filter, field: event.target.value }; updateDraft('filters', next) }}>{Object.keys(availableViews[draftMetric.source_view || '']?.columns || {}).map((field) => <option key={field}>{field}</option>)}</select><select value={filter.operator} onChange={(event) => { const next = [...(draftMetric.filters || [])]; next[index] = { ...filter, operator: event.target.value as 'eq' | 'in' }; updateDraft('filters', next) }}><option value="eq">等于</option><option value="in">属于列表（逗号分隔）</option></select><input value={Array.isArray(filter.value) ? filter.value.join(',') : String(filter.value)} placeholder="过滤值" onChange={(event) => { const next = [...(draftMetric.filters || [])]; const value = filter.operator === 'in' ? splitTerms(event.target.value) : event.target.value; next[index] = { ...filter, value }; updateDraft('filters', next) }} /><button type="button" className="button button-soft" onClick={() => updateDraft('filters', (draftMetric.filters || []).filter((_, itemIndex) => itemIndex !== index))}><X size={13} />移除</button></div>)}<button type="button" className="button button-soft" onClick={() => updateDraft('filters', [...(draftMetric.filters || []), { field: firstColumn(availableViews[draftMetric.source_view || '']), operator: 'eq', value: '' }])}><Plus size={13} />添加过滤条件</button></div>
      <div className="semantic-edit-wide semantic-edit-actions"><button type="button" className="button button-soft" onClick={() => setDraftMetric(null)} disabled={validatingMetric}>取消</button><button type="button" className="button button-primary" onClick={() => void validateDraftMetric()} disabled={validatingMetric}>{validatingMetric ? <LoaderCircle size={14} className="spin-icon" /> : <Check size={14} />}{validatingMetric ? '验证中…' : '验证指标'}</button></div>
    </section>}
    {notice && <div className="metrics-caveat semantic-edit-success" role="status"><Check size={14} />{notice}</div>}
    {error && <div className="metrics-caveat semantic-edit-error" role="alert"><CircleAlert size={14} />{error}</div>}
    {loading && <div className="metrics-caveat"><CircleAlert size={14} />正在确认当前演示数据库连接状态；下方目录展示固定的数据源语义配置。</div>}
    {!loading && !connected && <div className="metrics-caveat"><CircleAlert size={14} />数据库当前未连接，以下展示的是配置的语义能力目录；指标查询暂不可用。{source?.message ? ` ${source.message}` : ''}</div>}
    <section className="metrics-section"><div className="metrics-section-heading"><div><h2>经营指标</h2><p>只展示已登记口径；不可用概念会明确说明，不会用相近指标代替。</p></div><span>{shownMetrics.filter((item) => item.available).length} / {shownMetrics.length} 项支持</span></div><div className="metrics-catalog">{shownMetrics.map((item) => { const custom = config.custom_metrics?.find((candidate) => candidate.id === item.id); const entry = config.metrics[item.id] || custom || defaultEntry(item); return <article className="metric-definition-card card-surface" key={item.id}><div className="metric-definition-top"><div><span className="metric-definition-group">{item.id}{entry.english_name ? ` · ${entry.english_name}` : ''}{item.custom ? ' · 自定义' : ''}</span><h3>{entry.label}</h3></div><span className={`metric-status ${item.available ? 'available' : 'unavailable'}`}>{item.available ? <><Check size={12} />{item.custom ? '已验证' : '支持'}</> : <><X size={12} />暂不支持</>}</span></div><p>{entry.definition}</p>{entry.english_definition && <p className="semantic-english-definition">{entry.english_definition}</p>}<div className="metric-alias-row"><small>常用说法</small><span>{entry.aliases.join('、') || '—'}</span></div>{entry.ambiguity_terms.length > 0 && <div className="metric-alias-row"><small>歧义词</small><span>{entry.ambiguity_terms.join('、')}</span></div>}{editing && (custom ? customEditor(custom) : editor('metrics', item.id))}<div className="metric-definition-formula"><small>计算口径</small><strong>{item.formula}</strong></div><div className="metric-dependencies"><small>依赖字段 / 语义</small><span>{item.dependencies}</span></div>{custom && <div className="metric-definition-note">适用范围：{custom.scope} · {custom.aggregation_rule === 'additive' ? '可加总' : custom.aggregation_rule === 'semi_additive' ? '部分维度可加总' : '不可直接加总'}{custom.filters.length ? ` · ${custom.filters.length} 个固定过滤条件` : ''}</div>}{item.reason && <div className="metric-definition-note">{item.reason}</div>}</article> })}</div></section>
    <section className="metrics-section"><div className="metrics-section-heading"><div><h2>分析维度</h2><p>字段名对应授权语义视图；商品维度按商品明细粒度统计。</p></div><span>{shownDimensions.length} 项支持</span></div><div className="dimension-catalog card-surface">{shownDimensions.map((item) => { const entry = config.dimensions[item.id] || defaultEntry(item); return <article key={item.id}><span className="dimension-mark available"><Check size={13} /></span><div className="dimension-semantic-content"><strong>{entry.label} · {item.id}{entry.english_name ? ` · ${entry.english_name}` : ''}</strong><p>{entry.definition}</p>{entry.english_definition && <p className="semantic-english-definition">{entry.english_definition}</p>}<small>字段：{item.field} · {item.operations} · 常用说法：{entry.aliases.join('、') || '—'}{entry.ambiguity_terms.length ? ` · 歧义词：${entry.ambiguity_terms.join('、')}` : ''}</small>{editing && editor('dimensions', item.id)}</div><em className="available">支持</em></article> })}</div></section>
    <section className="metrics-section"><div className="metrics-section-heading"><div><h2>当前数据源不支持的维度</h2><p>这些概念不在演示库可执行维度白名单内，不会被模型映射成相近字段。</p></div><span>{unavailableDimensions.length} 项</span></div><div className="dimension-catalog card-surface">{unavailableDimensions.map(([id, label]) => <article key={id}><span className="dimension-mark"><X size={13} /></span><div><strong>{label} · {id}</strong><small>当前演示库查询 profile 未开放此维度。</small></div><em>暂不支持</em></article>)}</div></section>
    <section className="metrics-rules card-surface"><div className="metrics-section-heading"><div><h2>容易混淆的问法</h2><p>相同常用说法同时对应多个指标或维度时，规划器会先要求澄清。</p></div></div><div className="metrics-rule-grid"><article><strong>销售额 / 净销售额</strong><p>销售额为退款前；净销售额扣除确认成功退款，二者不会互换。</p></article><article><strong>订单数 / 商品件数</strong><p>订单数按唯一订单编号去重；当前没有独立商品销量/件数指标。</p></article><article><strong>“成交额”“业绩”</strong><p>可能对应多个业务口径，需要用户明确选择销售额、净销售额或利润。</p></article></div></section>
  </div>
}
