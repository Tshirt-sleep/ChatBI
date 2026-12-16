import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRight, CircleAlert, Database, LoaderCircle, RefreshCw, Table2 } from 'lucide-react'
import { api, DemoBusinessSource } from './api'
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
    {activeSection === 'metrics' && <MetricsPage source={source} loading={loading} />}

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
      {activeSection === 'schema' && source?.status === 'connected' && <div className="business-demo-table-list">{source.tables.map((table) => <details className="business-demo-table" key={table.name}><summary><span><strong>{table.name}</strong><small>{table.kind === 'view' ? '视图' : '数据表'} · {table.columns.length} 个字段{source.row_counts?.[table.name] != null ? ` · ${source.row_counts[table.name].toLocaleString('zh-CN')} 行` : ''}</small></span><span className="business-table-grain">{table.comment || '表结构元信息'}</span></summary><div className="business-table-scroll"><table><thead><tr><th>字段</th><th>类型</th><th>约束</th><th>说明</th></tr></thead><tbody>{table.columns.map((field) => <tr key={field.name}><td><code>{field.name}</code></td><td>{field.data_type}</td><td>{field.primary_key ? '主键' : ''}{!field.nullable ? `${field.primary_key ? ' · ' : ''}非空` : ''}{field.foreign_keys.map((fk) => ` · 外键→${fk.table}.${fk.column}`).join('') || (field.nullable && !field.primary_key ? '可空' : '')}</td><td>{field.comment || '—'}</td></tr>)}</tbody></table></div>{table.foreign_keys.length > 0 && <div className="business-table-relations"><strong>外键关系：</strong>{table.foreign_keys.map((fk, index) => <span key={`${table.name}-${index}`}>{fk.columns.join(', ')} → {fk.references}({fk.referenced_columns.join(', ')})</span>)}</div>}{table.indexes.length > 0 && <div className="business-table-relations"><strong>索引：</strong>{table.indexes.map((idx) => `${idx.name} (${idx.columns.join(', ')})`).join('；')}</div>}</details>)}</div>}
    </section>}

    <ManagedPostgresPanel managementEnabled={userMode === 'user' && activeSection === 'overview'} />
  </div>
}
