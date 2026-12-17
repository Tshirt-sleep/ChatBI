import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRight, CircleAlert, Database, LoaderCircle, Pencil, RefreshCw, Save, Table2, X } from 'lucide-react'
import { api, DemoBusinessSource, ManagedPostgresSource, SemanticOverrideConfig, SemanticOverrideItem, SemanticOverrideResponse } from './api'
import { MetricsPage } from './MetricsPage'
import { ManagedPostgresPanel } from './ManagedPostgresPanel'

type Props = { userMode: 'user' | 'demo' }

function dateLabel(value: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '—' : date.toLocaleString('zh-CN')
}

export function DataSourcesPage({ userMode }: Props) {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedTab = searchParams.get('tab')
  const activeSection: 'overview' | 'schema' | 'metrics' = requestedTab === 'schema' || requestedTab === 'metrics' ? requestedTab : 'overview'
  const [source, setSource] = useState<DemoBusinessSource | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [semanticConfig, setSemanticConfig] = useState<SemanticOverrideConfig>({ metrics: {}, dimensions: {}, tables: {}, fields: {} })
  const [editingSchema, setEditingSchema] = useState(false)
  const [savingSchema, setSavingSchema] = useState(false)
  const [semanticMessage, setSemanticMessage] = useState('')
  const [managedSources, setManagedSources] = useState<ManagedPostgresSource[]>([])
  const [semanticData, setSemanticData] = useState<SemanticOverrideResponse | null>(null)
  const selectedSemanticSource = searchParams.get('source') || 'ecommerce-sql-demo-v1'

  const load = async (force = false) => {
    setLoading(true)
    setError('')
    try { setSource(await api.demoBusinessSource(force)) }
    catch (caught) {
      setError(caught instanceof Error ? caught.message : '暂时无法读取演示库状态。')
      setSource(null)
    } finally { setLoading(false) }
  }

  useEffect(() => { void load() }, [])
  useEffect(() => { if (userMode === 'user') void api.managedPostgresSources().then((value) => setManagedSources(value.sources.filter((item) => item.mapping_confirmed))).catch(() => setManagedSources([])) }, [userMode])
  useEffect(() => { if (activeSection === 'schema' || activeSection === 'metrics') void api.semanticOverrides(selectedSemanticSource).then((value) => { setSemanticData(value); setSemanticConfig(value.config); setSemanticMessage('') }).catch((error) => { setSemanticData(null); setSemanticMessage(error instanceof Error ? error.message : '语义配置暂时无法读取。') }) }, [activeSection, selectedSemanticSource])
  const selectSemanticSource = (id: string) => setSearchParams((previous) => { const next = new URLSearchParams(previous); next.set('source', id); return next })
  const semanticItem = (section: 'tables' | 'fields', key: string) => Object.assign({ label_zh: '', label_en: '', description_zh: '', description_en: '' }, semanticConfig[section][key] || {})
  const updateSemantic = (section: 'tables' | 'fields', key: string, field: keyof SemanticOverrideItem, value: string) => setSemanticConfig((current) => ({ ...current, [section]: { ...current[section], [key]: { ...semanticItem(section, key), [field]: value } } }))
  const saveSchema = async () => { setSavingSchema(true); setSemanticMessage(''); try { const result = await api.saveSemanticOverrides(selectedSemanticSource, semanticConfig); setSemanticMessage(result.message); setEditingSchema(false) } catch (caught) { setSemanticMessage(caught instanceof Error ? caught.message : '保存失败。') } finally { setSavingSchema(false) } }

  return <div className="datasources-page">
    <div className="page-heading-row">
      <div><span className="eyebrow">DATA & BUSINESS SEMANTICS</span><h1>数据与语义</h1><p>管理 PostgreSQL 数据源，查看连接状态、授权表结构和已确认的指标口径。</p></div>
      {activeSection === 'overview' && <button className="button button-soft" type="button" onClick={() => void load(true)} disabled={loading}><RefreshCw size={14} />刷新状态</button>}
    </div>

    <nav className="data-semantic-tabs" aria-label="数据与语义分区" role="tablist">
      <button type="button" role="tab" aria-selected={activeSection === 'overview'} className={activeSection === 'overview' ? 'active' : ''} onClick={() => setSearchParams({})}><Database size={16} />数据源概览</button>
      <button type="button" role="tab" aria-selected={activeSection === 'schema'} className={activeSection === 'schema' ? 'active' : ''} onClick={() => setSearchParams({ tab: 'schema' })}><Table2 size={16} />表与字段</button>
      <button type="button" role="tab" aria-selected={activeSection === 'metrics'} className={activeSection === 'metrics' ? 'active' : ''} onClick={() => setSearchParams({ tab: 'metrics' })}><Database size={16} />指标与维度</button>
    </nav>

    {error && <div className="form-alert error-alert datasource-alert" role="alert"><CircleAlert size={16} />{error}</div>}
    {(activeSection === 'metrics' || activeSection === 'schema') && userMode === 'user' && <div className="semantic-source-picker"><label>维护数据源<select value={selectedSemanticSource} onChange={(event) => selectSemanticSource(event.target.value)}><option value="ecommerce-sql-demo-v1">电商 SQL 演示库（共享只读数据）</option>{managedSources.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.schema}</option>)}</select></label><small>语义配置仅保存到当前账户；数据库真实结构和业务数据不受影响。</small></div>}
    {activeSection === 'metrics' && <MetricsPage source={source} loading={selectedSemanticSource === 'ecommerce-sql-demo-v1' && loading} sourceId={selectedSemanticSource} sourceReady={selectedSemanticSource === 'ecommerce-sql-demo-v1' ? source?.status === 'connected' : managedSources.some((item) => item.id === selectedSemanticSource && item.query_enabled)} />}

    {activeSection !== 'metrics' && <section className="business-demo-source card-surface" data-tour="database-source" aria-labelledby="business-demo-source-title">
      <div className="business-demo-source-heading">
        <span className="dataset-current-icon"><Database size={18} /></span>
        <div className="business-demo-source-title"><span className="eyebrow">READ-ONLY POSTGRESQL SOURCE</span><h2>电商 SQL 演示库</h2><p>独立业务数据库 · 模拟数据 · 只读。不会与个人 PostgreSQL 数据源混合。</p></div>
        {loading ? <span className="business-source-status is-loading"><LoaderCircle className="spin-icon" size={13} />检查中</span> : <span className={`business-source-status is-${source?.status || 'unavailable'}`}>{source?.status === 'connected' ? '已连接 · 只读' : source?.status === 'not_configured' ? '未配置' : source?.status === 'schema_not_initialized' ? '待初始化' : source?.status === 'permission_error' ? '权限待修复' : source?.status === 'configuration_error' ? '配置错误' : '暂不可用'}</span>}
        <button className="button button-soft" type="button" onClick={() => void load(true)} disabled={loading}><RefreshCw size={14} />刷新状态</button>
      </div>
      <div className="business-demo-source-message" role="status">{loading ? '正在检查独立 PostgreSQL 演示库…' : source?.message || '无法取得数据库状态。'}</div>
      {source?.status === 'connected' && <div className="business-demo-source-meta"><span>数据库：{source.database_name}</span><span>Schema：{source.schema}</span><span>版本：{source.dataset_version}</span><span>数据日期：{source.data_start} 至 {source.data_end}</span><span>更新时间：{source.data_updated_at ? dateLabel(source.data_updated_at) : '—'}</span></div>}
      {source?.status === 'connected' && <div className="business-demo-source-toolbar"><span>{source.tables.length} 张表 / 视图 · 数据为模拟数据</span><div>{activeSection === 'overview' && <button className="button button-primary" type="button" onClick={() => navigate('/ask')}>开始数据库问数 <ArrowRight size={14} /></button>}{activeSection === 'overview' && <button className="button button-soft" type="button" onClick={() => setSearchParams({ tab: 'schema' })}>查看表结构与字段 <ArrowRight size={14} /></button>}</div></div>}
      {activeSection === 'schema' && <div className="schema-semantic-toolbar"><p>数据库表名、字段名、类型和约束只读；可维护的中英文展示名和业务说明仅对当前账户生效。</p>{!editingSchema ? <button className="button button-soft" type="button" onClick={() => setEditingSchema(true)}><Pencil size={14} />编辑语义说明</button> : <><button className="button button-soft" type="button" onClick={() => { setEditingSchema(false); void api.semanticOverrides(selectedSemanticSource).then((v) => setSemanticConfig(v.config)) }}><X size={14} />取消</button><button className="button button-primary" type="button" onClick={() => void saveSchema()} disabled={savingSchema}><Save size={14} />{savingSchema ? '保存中…' : '保存更改'}</button></>}</div>}
      {activeSection === 'schema' && semanticMessage && <div className="business-demo-source-message" role="status">{semanticMessage}</div>}
      {activeSection === 'schema' && semanticData && <div className="business-demo-table-list">{semanticData.objects.map((table) => { const tableKey = table.name; const tableSemantic = semanticItem('tables', tableKey); return <details className="business-demo-table" key={table.name}><summary><span><strong>{tableSemantic.label_zh || table.name}</strong><small>{table.name} · {table.kind === 'view' ? '视图' : '数据表'} · {table.columns.length} 个字段{source?.row_counts?.[table.name] != null ? ` · ${source.row_counts[table.name].toLocaleString('zh-CN')} 行` : ''}{tableSemantic.label_en ? ` · ${tableSemantic.label_en}` : ''}</small></span><span className="business-table-grain">{tableSemantic.description_zh || table.comment || '表结构元信息'}</span></summary>{editingSchema && <div className="schema-edit-grid"><label>中文显示名<input value={tableSemantic.label_zh} onChange={(e) => updateSemantic('tables', tableKey, 'label_zh', e.target.value)} /></label><label>English display name<input value={tableSemantic.label_en} onChange={(e) => updateSemantic('tables', tableKey, 'label_en', e.target.value)} /></label><label>中文业务说明 / 粒度<input value={tableSemantic.description_zh} onChange={(e) => updateSemantic('tables', tableKey, 'description_zh', e.target.value)} /></label><label>English description<input value={tableSemantic.description_en} onChange={(e) => updateSemantic('tables', tableKey, 'description_en', e.target.value)} /></label></div>}<div className="business-table-scroll"><table><thead><tr><th>字段（物理名）</th><th>业务名称 / 说明</th><th>类型</th><th>约束</th><th>数据库说明</th></tr></thead><tbody>{table.columns.map((field) => { const fieldKey = `${table.name}.${field.name}`; const fieldSemantic = semanticItem('fields', fieldKey); return <tr key={field.name}><td><code>{field.name}</code></td><td>{editingSchema ? <div className="schema-field-editor"><input aria-label={`${field.name} 中文显示名`} placeholder="中文显示名" value={fieldSemantic.label_zh} onChange={(e) => updateSemantic('fields', fieldKey, 'label_zh', e.target.value)} /><input aria-label={`${field.name} English display name`} placeholder="English display name" value={fieldSemantic.label_en} onChange={(e) => updateSemantic('fields', fieldKey, 'label_en', e.target.value)} /><input aria-label={`${field.name} 中文说明`} placeholder="中文说明" value={fieldSemantic.description_zh} onChange={(e) => updateSemantic('fields', fieldKey, 'description_zh', e.target.value)} /><input aria-label={`${field.name} English description`} placeholder="English description" value={fieldSemantic.description_en} onChange={(e) => updateSemantic('fields', fieldKey, 'description_en', e.target.value)} /></div> : <>{fieldSemantic.label_zh || '—'}{fieldSemantic.label_en ? ` / ${fieldSemantic.label_en}` : ''}{fieldSemantic.description_zh ? <small className="schema-field-description">{fieldSemantic.description_zh}</small> : null}</>}</td><td>{field.data_type}</td><td>{field.primary_key ? '主键' : ''}{!field.nullable ? `${field.primary_key ? ' · ' : ''}非空` : ''}{(field.foreign_keys || []).map((fk) => ` · 外键→${fk.table}.${fk.column}`).join('') || (field.nullable && !field.primary_key ? '可空' : '')}</td><td>{field.comment || '—'}</td></tr>})}</tbody></table></div>{(table.foreign_keys || []).length > 0 && <div className="business-table-relations"><strong>外键关系：</strong>{table.foreign_keys!.map((fk, index) => <span key={`${table.name}-${index}`}>{fk.columns.join(', ')} → {fk.references}({fk.referenced_columns.join(', ')})</span>)}</div>}{(table.indexes || []).length > 0 && <div className="business-table-relations"><strong>索引：</strong>{table.indexes!.map((idx) => `${idx.name} (${idx.columns.join(', ')})`).join('；')}</div>}</details>})}</div>}
    </section>}

    <ManagedPostgresPanel demoMode={userMode === 'demo'} managementEnabled={userMode === 'user' && activeSection === 'overview'} />
  </div>
}
