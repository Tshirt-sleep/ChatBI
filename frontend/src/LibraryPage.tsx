import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRight, BookOpenText, FileChartColumn, FileDown, Heart, MessageCircle, Printer, Search, Trash2, X } from 'lucide-react'
import { api, ConversationInfo, FavoriteInfo, QueryResult, ReportInfo } from './api'

type Tab = 'analyses' | 'favorites' | 'reports'
const money = (value: number | null | undefined, unit = 'CNY') => value == null ? '—' : unit === 'CNY' ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : value.toLocaleString('zh-CN')

export function LibraryPage() {
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const [tab, setTab] = useState<Tab>((params.get('tab') as Tab) || 'analyses')
  const [search, setSearch] = useState('')
  const [conversations, setConversations] = useState<ConversationInfo[]>([])
  const [favorites, setFavorites] = useState<FavoriteInfo[]>([])
  const [reports, setReports] = useState<ReportInfo[]>([])
  const [selectedReport, setSelectedReport] = useState<ReportInfo | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const load = async () => {
    setBusy(true); setError('')
    try {
      const [conversationData, favoriteData, reportData] = await Promise.all([api.searchConversations(search), api.favorites(search), api.reports(search)])
      setConversations(conversationData.conversations); setFavorites(favoriteData.favorites); setReports(reportData.reports)
      const wantedReport = params.get('report')
      if (wantedReport) {
        const hit = reportData.reports.find((item) => item.id === wantedReport)
        if (hit) setSelectedReport(hit)
      }
    } catch (caught) { setError(caught instanceof Error ? caught.message : '内容列表暂时无法加载。') }
    finally { setBusy(false) }
  }
  useEffect(() => { void load() }, [search])
  useEffect(() => {
    const reportId = params.get('report')
    if (reportId) void api.report(reportId).then(setSelectedReport).catch((caught) => setError(caught instanceof Error ? caught.message : '报表预览加载失败。'))
  }, [params])
  const chooseTab = (value: Tab) => { setTab(value); setParams(value === 'analyses' ? {} : { tab: value }) }
  const openConversation = (item: ConversationInfo) => navigate('/ask', { state: { conversationId: item.id, datasetId: item.dataset_id } })
  const removeFavorite = async (id: string) => { try { await api.favorite(id, false); await load() } catch (caught) { setError(caught instanceof Error ? caught.message : '取消收藏失败。') } }
  const removeConversation = async (id: string) => { if (!window.confirm('删除这段分析对话？删除后无法恢复。')) return; try { await api.deleteConversation(id); await load() } catch (caught) { setError(caught instanceof Error ? caught.message : '删除失败。') } }
  const removeReport = async (item: ReportInfo) => { if (!window.confirm(`删除报表“${item.title}”？`)) return; try { await api.deleteReport(item.id); if (selectedReport?.id === item.id) setSelectedReport(null); await load() } catch (caught) { setError(caught instanceof Error ? caught.message : '删除报表失败。') } }

  return <div className="library-page" data-tour="library-content">
    <div className="page-heading-row"><div><span className="eyebrow">SAVED ANALYSIS</span><h1>分析记录与报表</h1><p>对话会自动保存；可搜索、重新打开、收藏分析并整理为报表。</p></div></div>
    <div className="library-toolbar card-surface"><div className="library-tabs"><button className={tab === 'analyses' ? 'active' : ''} onClick={() => chooseTab('analyses')}><MessageCircle size={14} />分析记录</button><button className={tab === 'favorites' ? 'active' : ''} onClick={() => chooseTab('favorites')}><Heart size={14} />收藏</button><button className={tab === 'reports' ? 'active' : ''} onClick={() => chooseTab('reports')}><FileChartColumn size={14} />报表</button></div><label className="library-search"><Search size={14} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索问题、对话或报表" /></label></div>
    {error && <div className="form-alert error-alert">{error}<button className="button button-soft" onClick={() => void load()}>重试</button></div>}
    {busy && <div className="card-surface library-empty">正在加载你的内容…</div>}
    {!busy && tab === 'analyses' && <div className="library-list">{conversations.length ? conversations.map((item) => <article className="library-item card-surface" key={item.id}><span className="library-item-icon"><MessageCircle size={17} /></span><div className="library-item-main"><h2>{item.title}</h2><p>{item.last_question || '尚无提问'} · {item.dataset_name}</p><small>{item.turn_count} 轮分析 · 更新于 {new Date(item.updated_at).toLocaleString('zh-CN')}{item.has_favorites ? ' · 含收藏' : ''}</small></div><button className="button button-soft" onClick={() => openConversation(item)}>重新打开 <ArrowRight size={14} /></button><button className="icon-button danger-icon" aria-label="删除对话" onClick={() => void removeConversation(item.id)}><Trash2 size={15} /></button></article>) : <Empty text="还没有匹配的分析记录。提出问题后，对话会自动保存在这里。" />}</div>}
    {!busy && tab === 'favorites' && <div className="library-list">{favorites.length ? favorites.map((item) => <article className="library-item card-surface" key={item.turn_id}><span className="library-item-icon favorite-icon"><Heart size={17} fill="currentColor" /></span><div className="library-item-main"><h2>{item.question}</h2><p>{item.dataset_name} · {item.status === 'query' ? '已完成分析' : '分析记录'}</p><small>{new Date(item.created_at).toLocaleString('zh-CN')}</small></div><button className="button button-soft" onClick={() => navigate('/ask', { state: { conversationId: item.conversation_id, datasetId: item.dataset_id } })}>查看对话 <ArrowRight size={14} /></button><button className="icon-button" aria-label="取消收藏" onClick={() => void removeFavorite(item.turn_id)}><X size={15} /></button></article>) : <Empty text="收藏的分析会显示在这里。可以在问数结果中点击收藏。" />}</div>}
    {!busy && tab === 'reports' && <div className={`reports-layout${!reports.length && !selectedReport ? ' reports-layout-empty' : ''}`}><div className="library-list">{reports.length ? reports.map((item) => <article className={`library-item card-surface ${selectedReport?.id === item.id ? 'selected' : ''}`} key={item.id}><span className="library-item-icon"><FileChartColumn size={17} /></span><div className="library-item-main"><h2>{item.title}</h2><p>{item.dataset_name} · {item.content.question}</p><small>生成于 {new Date(item.created_at).toLocaleString('zh-CN')}</small></div><button className="button button-soft" onClick={() => { setSelectedReport(item); setParams({ tab: 'reports', report: item.id }) }}>预览</button><button className="icon-button danger-icon" aria-label="删除报表" onClick={() => void removeReport(item)}><Trash2 size={15} /></button></article>) : <Empty text="还没有报表。完成一次问数后，可在分析结果中生成报表。" />}</div>{selectedReport && <ReportPreview report={selectedReport} onClose={() => { setSelectedReport(null); setParams({ tab: 'reports' }) }} />}</div>}
    <div className="library-retention card-surface"><span className="library-retention-icon"><BookOpenText size={17} /></span><div className="library-retention-copy"><strong>历史记录与数据来源</strong><p>新问数使用所选 PostgreSQL 数据源。旧版本文件分析只保留已保存的历史快照，可查看或导出；原文件问数和文件管理入口已移除，快照不能重新查询。</p></div></div>
  </div>
}

function ReportPreview({ report, onClose }: { report: ReportInfo; onClose: () => void }) {
  const result = report.content.result
  const exportFile = async (format: 'xlsx' | 'svg') => { try { await api.downloadReport(report.id, format) } catch (error) { window.alert(error instanceof Error ? error.message : '导出失败，请重试。') } }
  return <section className="report-preview card-surface report-print-view"><div className="report-preview-actions no-print"><button className="icon-button" onClick={onClose} aria-label="关闭预览"><X size={16} /></button><button className="button button-soft" onClick={() => void exportFile('xlsx')}><FileDown size={14} />Excel</button><button className="button button-soft" onClick={() => void exportFile('svg')}>导出图片</button><button className="button button-primary" onClick={() => window.print()}><Printer size={14} />打印 / 另存为 PDF</button></div><header className="report-title-block"><span className="eyebrow">CHATBI BUSINESS REPORT</span><h2>{report.title}</h2><p>{report.content.question}</p></header><div className="report-meta"><span>数据集：{report.dataset_name}</span><span>周期：{result.period.start || '全部时间'} 至 {result.period.end || '全部时间'}</span><span>匹配记录：{result.sample_scope.matching_rows.toLocaleString('zh-CN')}</span></div><section><h3>结论摘要</h3><p>{report.content.answer?.conclusion || '服务端已完成指标计算。'}</p></section><section><h3>关键指标</h3><div className="report-metrics">{Object.entries(result.metrics).map(([key, item]) => <article key={key}><small>{item.label}</small><strong>{money(item.value, item.unit)}</strong><em>{item.formula}</em></article>)}</div></section>{result.chart && <section><h3>分析图表</h3><ReportChart result={result} /></section>}{result.groups.length > 0 && <section><h3>分组结果与贡献拆分</h3><div className="ask-overflow-table"><table><thead><tr>{Object.keys(result.groups[0].dimensions).map((key) => <th key={key}>{key}</th>)}{Object.keys(result.metrics).map((key) => <th key={key}>{result.metrics[key].label}</th>)}</tr></thead><tbody>{result.groups.map((group, index) => <tr key={index}>{Object.values(group.dimensions).map((value, i) => <td key={i}>{value}</td>)}{Object.keys(result.metrics).map((key) => <td key={key}>{money(group.metrics[key], result.metrics[key].unit)}</td>)}</tr>)}</tbody></table></div></section>}<section><h3>数据口径与限制</h3><ul>{Object.values(result.metrics).map((item) => <li key={item.label}>{item.label}：{item.formula}</li>)}{result.limitations.map((item, index) => <li key={`l-${index}`}>{item}</li>)}</ul></section></section>
}

function ReportChart({ result }: { result: QueryResult }) {
  const chart = result.chart
  if (!chart?.data.length || !chart.series.length) return <p>当前没有足够的分组结果生成图表。</p>
  const key = chart.series[0].metric_id
  const max = Math.max(...chart.data.map((item) => Number(item[key] || 0)), 1)
  return <div className="report-chart">{chart.data.slice(0, 20).map((item, index) => { const value = Number(item[key] || 0); return <div key={`${item.label}-${index}`}><span>{item.label}</span><i><b style={{ width: `${Math.max(1, value / max * 100)}%` }} /></i><strong>{money(value, result.metrics[key]?.unit)}</strong></div> })}</div>
}

function Empty({ text }: { text: string }) { return <div className="library-empty card-surface"><span><FileChartColumn size={19} /></span><p>{text}</p></div> }
