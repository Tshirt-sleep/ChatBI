import { FormEvent, useEffect, useMemo, useState } from 'react'
import { Check, CircleAlert, Database, LoaderCircle, RefreshCw, ShieldCheck, Trash2 } from 'lucide-react'
import { api, ManagedPostgresSource } from './api'

const METRICS = [
  ['sales_amount', '销售额'], ['net_sales_amount', '净销售额'], ['refund_amount', '退款金额'], ['profit', '贡献利润'],
  ['order_count', '有效订单数'], ['average_order_value', '客单价'],
] as const
const DIMS = [['date', '日期'], ['region', '区域'], ['channel', '销售渠道'], ['category', '商品品类'], ['product', '商品名称']] as const
type ConnectionForm = { name: string; host: string; port: number; database: string; username: string; password: string; schema: string }
const emptyForm: ConnectionForm = { name: '我的 PostgreSQL 数据源', host: '', port: 5432, database: '', username: '', password: '', schema: 'public' }
const emptySource: ManagedPostgresSource = { id: '', name: '', status: 'not_configured', is_owner: true, schema: null, relation: null, mapping_confirmed: false, query_enabled: false, metrics: [], dimensions: [], tables: [], message: '尚未添加 PostgreSQL 数据源。' }

export function ManagedPostgresPanel({ managementEnabled = true }: { managementEnabled?: boolean }) {
  const [sources, setSources] = useState<ManagedPostgresSource[]>([])
  const [sourceLimit, setSourceLimit] = useState(3)
  const [selectedSourceId, setSelectedSourceId] = useState('')
  const [form, setForm] = useState<ConnectionForm>(emptyForm)
  const [relation, setRelation] = useState('')
  const [orderId, setOrderId] = useState('')
  const [grain, setGrain] = useState<'order' | 'item'>('order')
  const [businessSemanticsConfirmed, setBusinessSemanticsConfirmed] = useState(false)
  const [metricColumns, setMetricColumns] = useState<Record<string, string>>({})
  const [dimensionColumns, setDimensionColumns] = useState<Record<string, string>>({})
  const [metrics, setMetrics] = useState<string[]>([])
  const [dimensions, setDimensions] = useState<string[]>([])
  const [readonlyVerified, setReadonlyVerified] = useState(false)
  const [resultsVerified, setResultsVerified] = useState(false)
  const [isolationVerified, setIsolationVerified] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loadingSources, setLoadingSources] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const source = sources.find((item) => item.id === selectedSourceId) || emptySource
  const columns = useMemo(() => source.tables.find((item) => item.name === relation)?.columns ?? [], [relation, source.tables])

  const refresh = async (preferredId?: string, force = false) => {
    setLoadingSources(true)
    try {
      const value = await api.managedPostgresSources(force)
      const nextId = preferredId || (value.sources.some((item) => item.id === selectedSourceId) ? selectedSourceId : value.sources[0]?.id) || ''
      setSources(value.sources || []); setSourceLimit(value.limit || 3); setSelectedSourceId(nextId)
      const selected = value.sources.find((item) => item.id === nextId)
      if (!selected) { setRelation(''); setOrderId(''); setMetrics([]); setDimensions([]); return }
      setRelation(selected.relation || '')
      setOrderId(selected.order_id_column || '')
      setGrain(selected.grain || 'order')
      setBusinessSemanticsConfirmed(Boolean(selected.business_view_semantics_confirmed))
      setMetricColumns(Object.fromEntries((selected.metrics || []).filter((item) => item.column).map((item) => [item.id, item.column!])))
      setDimensionColumns(Object.fromEntries((selected.dimensions || []).filter((item) => item.column).map((item) => [item.id, item.column!])))
      setMetrics(selected.mapping_confirmed ? (selected.metrics || []).map((item) => item.id) : [])
      setDimensions(selected.mapping_confirmed ? (selected.dimensions || []).map((item) => item.id) : [])
    } catch (caught) { setError(caught instanceof Error ? caught.message : '无法读取个人数据源。') }
    finally { setLoadingSources(false) }
  }
  useEffect(() => { void refresh() }, [])

  const connect = async (event: FormEvent) => {
    event.preventDefault(); setBusy(true); setError(''); setMessage('')
    try {
      await api.testManagedPostgres(form)
      const saved = await api.saveManagedPostgres(form)
      setForm((current) => ({ ...current, password: '' }))
      setMessage('连接测试通过，凭据已加密保存在服务端。下一步选择语义视图并确认指标口径。')
      await refresh(saved.id, true)
    } catch (caught) { setError(caught instanceof Error ? caught.message : '连接失败，请检查地址、网络和只读权限。') }
    finally { setBusy(false) }
  }
  const confirm = async () => {
    if (!selectedSourceId) return
    setBusy(true); setError(''); setMessage('')
    try {
      const result = await api.saveManagedSemantics(selectedSourceId, { relation, grain, business_view_semantics_confirmed: businessSemanticsConfirmed, order_id_column: orderId, metric_columns: metricColumns, dimension_columns: dimensionColumns, confirm_metric_ids: metrics, confirm_dimension_ids: dimensions })
      setMessage(result.message); await refresh(undefined, true)
    } catch (caught) { setError(caught instanceof Error ? caught.message : '语义映射保存失败。') }
    finally { setBusy(false) }
  }
  const enableQueries = async () => {
    if (!selectedSourceId) return
    setBusy(true); setError(''); setMessage('')
    try {
      const result = await api.enableManagedPostgres(selectedSourceId, { readonly_permissions_verified: true, query_results_verified: true, source_isolation_verified: true })
      setMessage(result.message); await refresh(undefined, true)
    } catch (caught) { setError(caught instanceof Error ? caught.message : '开放问数失败，请检查数据源。') }
    finally { setBusy(false) }
  }
  const removeSource = async () => {
    if (!selectedSourceId || !window.confirm(`确定删除“${source.name}”的连接凭据和字段映射吗？历史分析快照会保留。`)) return
    setBusy(true); setError(''); setMessage('')
    try { await api.deleteManagedPostgres(selectedSourceId); setMessage('数据源已删除，历史分析快照仍保留。'); await refresh('', true) }
    catch (caught) { setError(caught instanceof Error ? caught.message : '删除数据源失败。') }
    finally { setBusy(false) }
  }

  return <section className="card-surface managed-source-panel" aria-labelledby="managed-source-title">
    <div className="business-demo-source-heading managed-source-heading"><span className="managed-source-icon"><ShieldCheck size={20} /></span><div className="managed-source-title"><span className="eyebrow">POSTGRESQL 数据源</span><h2 id="managed-source-title">我的 PostgreSQL 数据源</h2><p>每个账户最多添加 {sourceLimit} 个；每个连接仅对所属账户开放。</p></div>{loadingSources ? <span className="business-source-status is-loading"><LoaderCircle className="spin-icon" size={13} />读取中</span> : <span className={`business-source-status is-${source.status}`}>{source.status === 'ready' ? '可问数' : source.status === 'validation_required' ? '待验收' : source.status === 'mapping_required' ? '待确认口径' : sources.length ? '连接异常' : '未配置'}</span>}<button className="button button-soft" type="button" onClick={() => void refresh(undefined, true)} disabled={loadingSources}><RefreshCw size={14} />刷新</button></div>
    {sources.length > 0 && <div className="managed-source-toolbar"><label><span>当前数据源</span><select className="managed-source-selector" value={selectedSourceId} onChange={(event) => { setSelectedSourceId(event.target.value); setError(''); setMessage(''); setReadonlyVerified(false); setResultsVerified(false); setIsolationVerified(false); void refresh(event.target.value) }}>{sources.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.status === 'ready' ? '可问数' : item.status === 'validation_required' ? '待验收' : '待配置'}</option>)}</select></label><button className="button button-soft" type="button" disabled={busy} onClick={() => void removeSource()}><Trash2 size={14} />删除此连接</button></div>}
    {loadingSources ? <div className="business-demo-source-message">正在读取已保存的数据源状态与授权视图…</div> : source.message && <div className="business-demo-source-message">{source.message}</div>}
    {source.mapping_confirmed && <div className="managed-confirmed-catalog"><strong>当前已确认的语义目录</strong><div><span>粒度：{source.grain === 'item' ? '商品明细级' : '订单级'}</span><span>订单标识：{source.order_id_column || '—'}</span></div><ul>{source.metrics.map((item) => <li key={item.id}><strong>{item.id}</strong>{item.column ? ` · ${item.column}` : ''} · {item.definition}</li>)}{source.dimensions.map((item) => <li key={item.id}><strong>{item.id}</strong>{item.column ? ` · ${item.column}` : ''} · 已确认维度</li>)}</ul></div>}
    {source.tables.length > 0 && <div className="managed-schema-list"><strong>Schema 元数据{source.schema ? ` · ${source.schema}` : ''}</strong>{source.tables.map((table) => <details key={table.name}><summary>{table.name} · {table.kind === 'view' ? '视图' : '数据表'} · {table.columns.length} 个字段</summary><div>{table.columns.map((column) => <span key={column.name}><code>{column.name}</code> · {column.data_type}{column.nullable ? ' · 可空' : ' · 非空'}</span>)}</div></details>)}</div>}
    {managementEnabled && !loadingSources && sources.length < sourceLimit && <form className="managed-connection-form" onSubmit={(event) => void connect(event)}>
      <h3>添加 PostgreSQL 连接</h3><p className="managed-source-note">使用你有权访问的数据库只读账号。密码只通过本次请求发往服务端并加密保存，不会回传。生产环境只允许公网可达且启用 TLS 的数据库；演示身份不能添加连接。</p>
      <label>数据源名称<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required /></label>
      <label>主机<input value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} placeholder="PostgreSQL 主机名" required /></label>
      <label>端口<input type="number" min={5432} max={5432} value={5432} readOnly required /><small>首版仅连接 PostgreSQL 默认端口 5432。</small></label>
      <label>数据库<input value={form.database} onChange={(e) => setForm({ ...form, database: e.target.value })} required /></label>
      <label>只读用户名<input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} autoComplete="username" required /></label>
      <label>密码<input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} autoComplete="new-password" required /></label>
      <label>Schema<input value={form.schema} onChange={(e) => setForm({ ...form, schema: e.target.value })} required /></label>
      <button className="button button-primary" disabled={busy || !managementEnabled}>{busy ? <LoaderCircle size={15} className="spin-icon" /> : <Database size={15} />}测试并保存连接</button>
    </form>}
    {source.id && managementEnabled && sources.length < sourceLimit + 1 && <div className="managed-semantics-form">
      <h3>确认字段和指标口径</h3><p className="managed-source-note">只开放当前账户连接中经你确认的单个只读视图、字段与经营口径。</p>
      <label>语义视图<select value={relation} onChange={(e) => setRelation(e.target.value)}><option value="">选择 schema 内的视图</option>{source.tables.filter((item) => item.kind === 'view').map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label>
      {relation && <>
        <label>订单编号字段<select value={orderId} onChange={(e) => setOrderId(e.target.value)}><option value="">选择订单唯一标识</option>{columns.map((col) => <option key={col.name} value={col.name}>{col.name} · {col.data_type}</option>)}</select></label>
        <label>视图粒度<select value={grain} onChange={(e) => setGrain(e.target.value as 'order' | 'item')}><option value="order">每行一个订单（订单级）</option><option value="item">每行一个商品明细（明细级）</option></select></label>
        <label className="managed-semantics-attestation"><input type="checkbox" checked={businessSemanticsConfirmed} onChange={(e) => setBusinessSemanticsConfirmed(e.target.checked)} />我已核实视图按所选粒度处理取消/关闭订单与退款，金额可安全加总，订单号可用于去重。</label>
        <div className="managed-mapping-grid"><div><h4>指标字段</h4>{METRICS.map(([id, label]) => <div className="managed-map-row" key={id}><label><input type="checkbox" checked={metrics.includes(id)} onChange={(e) => setMetrics((prior) => e.target.checked ? [...prior, id] : prior.filter((v) => v !== id))} />确认“{label}”</label>{id !== 'order_count' && id !== 'average_order_value' && <select aria-label={`${label}字段`} value={metricColumns[id] || ''} onChange={(e) => setMetricColumns({ ...metricColumns, [id]: e.target.value })}><option value="">选择数值字段</option>{columns.map((col) => <option key={col.name} value={col.name}>{col.name} · {col.data_type}</option>)}</select>}</div>)}</div><div><h4>分析维度字段</h4>{DIMS.map(([id, label]) => <div className="managed-map-row" key={id}><label><input type="checkbox" checked={dimensions.includes(id)} onChange={(e) => setDimensions((prior) => e.target.checked ? [...prior, id] : prior.filter((v) => v !== id))} />确认“{label}”</label><select aria-label={`${label}字段`} value={dimensionColumns[id] || ''} onChange={(e) => setDimensionColumns({ ...dimensionColumns, [id]: e.target.value })}><option value="">选择字段</option>{columns.map((col) => <option key={col.name} value={col.name}>{col.name} · {col.data_type}</option>)}</select></div>)}</div></div>
        <button className="button button-primary" type="button" disabled={busy || !businessSemanticsConfirmed || !orderId || !metrics.length || !dimensions.length} onClick={() => void confirm()}>{busy ? <LoaderCircle size={15} className="spin-icon" /> : <Check size={15} />}保存字段与指标确认</button>
      </>}
    </div>}
    {source.status === 'validation_required' && <div className="managed-validation-gate"><strong>开放前请完成真实数据库验收</strong><p>验证只读账号不能写入、代表性结果与独立 SQL 一致，并确认数据源仅当前账户可见。真实库未验收前请保持关闭。</p><label><input type="checkbox" checked={readonlyVerified} onChange={(event) => setReadonlyVerified(event.target.checked)} />已验证该账号不能写入或执行 DDL</label><label><input type="checkbox" checked={resultsVerified} onChange={(event) => setResultsVerified(event.target.checked)} />已用独立 SQL 核对代表性查询结果</label><label><input type="checkbox" checked={isolationVerified} onChange={(event) => setIsolationVerified(event.target.checked)} />已验证其他账户无法访问此数据源</label><button className="button button-primary" type="button" disabled={busy || !readonlyVerified || !resultsVerified || !isolationVerified} onClick={() => void enableQueries()}>{busy ? '检查中…' : '验收完成，开放问数'}</button></div>}
    {error && <div className="form-alert error-alert"><CircleAlert size={15} />{error}</div>}{message && <div className="form-alert success-alert"><Check size={15} />{message}</div>}
  </section>
}
