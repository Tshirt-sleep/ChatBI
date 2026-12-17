import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { ArrowDown, ArrowRight, Check, CircleAlert, Clock3, Database, FileChartColumn, FileText, Heart, LoaderCircle, MessageCircle, Plus, Send, Sparkles, Table2 } from 'lucide-react'
import { api, AskProgressEvent, AskResponse, ConversationInfo, ManagedPostgresSource, QueryResult, QueryTurnInfo } from './api'
import { ColumnChart } from './ColumnChart'
import { PieChart } from './PieChart'
import { chartDisplayLabel } from './chartLabels'
import { SourcePicker } from './SourcePicker'
import './AskProgress.css'

const demoSuggestions = ['最近 30 天净销售额比之前 30 天变化多少？', '哪个大区的净销售额最高？', '退款金额主要来自哪些商品品类？', '按销售渠道看利润贡献，并展开明细']
const metricNames: Record<string, string> = { sales_amount: '销售额', net_sales_amount: '净销售额', refund_amount: '退款金额', profit: '贡献利润', order_count: '有效订单数', average_order_value: '客单价' }
const dimensionNames: Record<string, string> = { date: '日期', region: '区域', channel: '销售渠道', category: '商品品类', product: '商品', store: '门店', store_type: '门店类型', customer_type: '客户类型' }
const progressLabels: Record<string, string> = {
  request_received: '问题已发送，正在准备查询',
  load_context: '读取会话、权限与数据源信息',
  plan_question: '理解问题并识别指标和维度',
  validate_plan: '校验查询计划与业务口径',
  clarify: '整理需要确认的问题',
  refuse: '检查问题是否在当前数据能力范围内',
  compile_baseline_sql: '生成服务端安全查询基准',
  generate_candidate_sql: '生成候选 SQL',
  validate_candidate_sql: '检查 SQL 结构和访问权限',
  execute_candidate_sql: '执行只读查询',
  execute_reference_sql: '执行基准查询',
  verify_candidate_results: '核对候选结果与基准结果',
  assemble_results: '整理指标、分组数据和图表',
  explain_result: '根据已核对结果生成说明',
  persist_turn: '保存本轮问数结果',
}

function progressStatusLabel(status: AskProgressEvent['status']) {
  return ({ running: '进行中', completed: '完成', retrying: '将重试', fallback: '安全回退', failed: '未完成' })[status]
}

function progressSummary(events: AskProgressEvent[]) {
  const latest = events.at(-1)
  if (!latest || latest.node === 'request_received' || latest.status === 'completed' && latest.node === 'load_context') return '正在准备查询'
  if (latest.status === 'retrying') return '正在调整查询方式，再尝试一次'
  if (latest.status === 'fallback') return '正在切换到安全查询方式继续'
  if (latest.status === 'failed') return '正在处理查询中遇到的问题'
  if (latest.status === 'completed') return '正在继续处理查询'
  if (['load_context'].includes(latest.node)) return '正在连接并读取所选数据源'
  if (['plan_question', 'validate_plan'].includes(latest.node)) return '正在理解问题并确认指标口径'
  if (['compile_baseline_sql', 'generate_candidate_sql', 'validate_candidate_sql'].includes(latest.node)) return '正在准备并检查查询'
  if (['execute_candidate_sql', 'execute_reference_sql'].includes(latest.node)) return '正在查询数据库'
  if (latest.node === 'verify_candidate_results') return '正在核对查询结果'
  if (latest.node === 'assemble_results') return '正在整理结果与图表'
  if (latest.node === 'explain_result') return '正在根据查询结果生成说明'
  if (latest.node === 'persist_turn') return '正在保存本轮分析'
  return '正在处理你的问题'
}

function suggestionsForSource(sourceId: string, sources: ManagedPostgresSource[]) {
  if (sourceId === 'ecommerce-sql-demo-v1') return demoSuggestions
  const source = sources.find((item) => item.id === sourceId)
  if (!source) return []
  const metrics = source.metrics.map((item) => item.id).filter((id) => metricNames[id])
  const dimensions = source.dimensions.map((item) => item.id).filter((id) => dimensionNames[id])
  const metricId = ['net_sales_amount', 'sales_amount', 'order_count', 'profit', 'refund_amount'].find((id) => metrics.includes(id)) || metrics[0]
  if (!metricId) return []
  const metric = metricNames[metricId]
  const prompts: string[] = []
  if (dimensions.includes('date')) prompts.push(`最近 30 天${metric}有什么变化？`)
  const groupDimensions = dimensions.filter((id) => id !== 'date')
  if (groupDimensions[0]) prompts.push(`哪个${dimensionNames[groupDimensions[0]]}的${metric}最高？`)
  if (groupDimensions[1]) prompts.push(`按${dimensionNames[groupDimensions[1]]}拆分${metric}，看看各组表现。`)
  if (metrics.includes('refund_amount') && groupDimensions.length && metricId !== 'refund_amount') prompts.push(`按${dimensionNames[groupDimensions[0]]}分析退款金额。`)
  return prompts.slice(0, 4)
}

export function AskPage({ aiConfigured, userMode }: { aiConfigured: boolean; userMode: 'user' | 'demo' }) {
  const location = useLocation()
  const navigate = useNavigate()
  const [conversations, setConversations] = useState<ConversationInfo[]>([])
  const [activeConversation, setActiveConversation] = useState<ConversationInfo | null>(null)
  const [turns, setTurns] = useState<QueryTurnInfo[]>([])
  const [question, setQuestion] = useState('')
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null)
  const [progressEvents, setProgressEvents] = useState<AskProgressEvent[]>([])
  const [clarificationReplyTo, setClarificationReplyTo] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [showHistory, setShowHistory] = useState(true)
  const [managedSources, setManagedSources] = useState<ManagedPostgresSource[]>([])
  const [selectedSourceId, setSelectedSourceId] = useState('ecommerce-sql-demo-v1')
  const scrollRef = useRef<HTMLDivElement>(null)
  const openedRouteConversation = useRef<string | null>(null)

  const reloadConversations = async () => {
    try { setConversations((await api.conversations()).conversations) }
    catch (caught) { setError(caught instanceof Error ? caught.message : '暂时无法读取历史对话。') }
  }

  useEffect(() => {
    setActiveConversation(null)
    setTurns([])
    setNotice('已进入 PostgreSQL 问数。请选择已完成语义确认并通过只读验收的数据源。')
    void reloadConversations()
  // Each database conversation is bound to its selected PostgreSQL source.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userMode])

  useEffect(() => { void api.managedPostgresSources().then((value) => setManagedSources(value.sources.filter((item) => item.status === 'ready'))).catch(() => setManagedSources([])) }, [userMode])

  useEffect(() => {
    const state = location.state as { question?: string; dataSourceId?: string } | null
    const initialQuestion = state?.question
    if (initialQuestion) setQuestion(initialQuestion)
    if (state?.dataSourceId && !activeConversation) setSelectedSourceId(state.dataSourceId)
  }, [location.state])

  useEffect(() => {
    const state = location.state as { conversationId?: string; datasetId?: string | null } | null
    if (!state?.conversationId || openedRouteConversation.current === state.conversationId) return
    const item = conversations.find((conversation) => conversation.id === state.conversationId)
    if (item) { openedRouteConversation.current = state.conversationId; void openConversation(item) }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.state, conversations])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [turns, busy])

  const startNew = () => {
    setActiveConversation(null)
    setTurns([])
    setQuestion('')
    setClarificationReplyTo(null)
    setError('')
    setNotice(`已新建对话。提问将查询${selectedSourceId === 'ecommerce-sql-demo-v1' ? '电商 SQL 演示库' : managedSources.find((item) => item.id === selectedSourceId)?.name || '所选 PostgreSQL 数据源'}。`)
  }

  const openConversation = async (item: ConversationInfo) => {
    setError('')
    setBusy(true)
    try {
      const detail = await api.conversation(item.id)
      setActiveConversation(detail)
      setTurns(detail.turns || [])
      setSelectedSourceId(detail.data_source_id || detail.turns?.[0]?.context?.data_source_id as string || 'ecommerce-sql-demo-v1')
      setClarificationReplyTo(null)
      setNotice('')
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '无法打开此对话。')
    } finally { setBusy(false) }
  }

  const sendQuestion = async (event?: FormEvent, suggestion?: string) => {
    event?.preventDefault()
    const text = (suggestion ?? question).trim()
    if (!text || busy || isLegacySnapshot) return
    setError('')
    setNotice('')
    setBusy(true)
    setQuestion('')
    setPendingQuestion(text)
    setProgressEvents([{ node: 'request_received', status: 'running' }])
    try {
      // Demo source connectivity and permissions are validated by the backend
      // as part of the ask workflow. Avoid a second full metadata inspection
      // here before the actual question request.
      if (selectedSourceId !== 'ecommerce-sql-demo-v1' && !managedSources.some((item) => item.id === selectedSourceId && item.status === 'ready')) throw new Error(managedSources.find((item) => item.id === selectedSourceId)?.message || '所选 PostgreSQL 数据源尚未完成字段与指标确认。')
      const response: AskResponse = await api.ask(text, activeConversation?.id, clarificationReplyTo || undefined, selectedSourceId, (event) => {
        setProgressEvents((current) => {
          const index = current.map((item) => item.node).lastIndexOf(event.node)
          if (index < 0) return [...current, event]
          const next = [...current]
          next[index] = event
          return next
        })
      })
      setPendingQuestion(null)
      setActiveConversation(response.conversation)
      setTurns((previous) => [...previous, response.turn])
      setClarificationReplyTo(null)
      setConversations((previous) => [response.conversation, ...previous.filter((item) => item.id !== response.conversation.id)].slice(0, 30))
      if (response.interpretation_warning) setNotice(response.interpretation_warning)
      else setNotice('分析已自动保存。')
    } catch (caught) {
      setPendingQuestion(null)
      setQuestion(text)
      setError(caught instanceof Error ? caught.message : '提问未完成，请重试。')
    } finally { setBusy(false) }
  }

  const latestTurn = turns.at(-1)
  const isCurrentSqlConversation = turns.some((turn) => {
    const result = turn.result as QueryResult
    return Boolean(turn.context.data_source_id === 'ecommerce-sql-demo-v1' || turn.context.source_type === 'managed_postgresql' || result?.dataset?.mode === 'managed_postgresql' || result?.dataset?.id === 'ecommerce-sql-demo-v1')
  })
  const isLegacySnapshot = Boolean(activeConversation && turns.length && !isCurrentSqlConversation)
  const pendingClarification = latestTurn?.status === 'clarify' && (latestTurn.context.workflow as { clarification?: { status?: string } } | undefined)?.clarification?.status === 'pending'
  const suggestions = suggestionsForSource(selectedSourceId, managedSources)
  const selectedSourceName = selectedSourceId === 'ecommerce-sql-demo-v1' ? '电商 SQL 演示库' : managedSources.find((item) => item.id === selectedSourceId)?.name || '所选 PostgreSQL 数据源'
  const cancelClarification = async () => {
    if (!latestTurn) return
    try { await api.cancelClarification(latestTurn.id); setTurns((items) => items.map((turn) => turn.id === latestTurn.id ? { ...turn, context: { ...turn.context, workflow: { ...(turn.context.workflow as Record<string, unknown>), clarification: { status: 'cancelled' } } } } : turn)); setClarificationReplyTo(null); setNotice('已取消这条澄清。') }
    catch (caught) { setError(caught instanceof Error ? caught.message : '取消澄清失败，请重试。') }
  }

  const onComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void sendQuestion()
    }
  }

  const toggleFavorite = async (turnId: string, favorite: boolean) => {
    try { await api.favorite(turnId, !favorite); setTurns((items) => items.map((turn) => turn.id === turnId ? { ...turn, is_favorite: !favorite } : turn)); setNotice(!favorite ? '已加入收藏，可在分析记录与报表中查看。' : '已取消收藏。') }
    catch (caught) { setError(caught instanceof Error ? caught.message : '收藏状态更新失败，请重试。') }
  }
  const makeReport = async (turn: QueryTurnInfo) => {
    try { const report = await api.createReport(turn.id); setNotice('报表已生成，可在预览中检查后导出。'); navigate(`/library?tab=reports&report=${report.id}`) }
    catch (caught) { setError(caught instanceof Error ? caught.message : '报表生成失败，请重试。') }
  }

  return <div className="ask-page">
    <div className="page-heading-row ask-heading"><div><span className="eyebrow">DATABASE TEXT TO SQL</span><h1>智能问数</h1><p>自然语言经计划校验后生成只读 SQL；结果来自所选 PostgreSQL 实际查询。</p></div><div className="ask-heading-badges"><SourcePicker className="ask-source-picker" value={selectedSourceId} options={[{ id: 'ecommerce-sql-demo-v1', name: '电商 SQL 演示库', detail: '模拟 · 只读' }, ...managedSources.map((item) => ({ id: item.id, name: item.name, detail: 'PostgreSQL · 只读' }))]} onChange={setSelectedSourceId} ariaLabel="选择问数数据源" disabled={Boolean(activeConversation && turns.length)} /><button className="button button-soft" onClick={startNew}><Plus size={15} />新建对话</button></div></div>
    {!aiConfigured && <div className="ask-config-note"><CircleAlert size={16} /><span><strong>模型尚未配置</strong> · 请在服务端 `.env` 中填写 DEEPSEEK_API_KEY 和 DEEPSEEK_MODEL。可以先浏览页面；提问时系统会保存问题并明确反馈，不会生成假结果。</span></div>}
    {error && <div className="form-alert error-alert ask-alert" role="alert"><CircleAlert size={15} />{error}<button onClick={() => setError('')} aria-label="关闭提示">×</button></div>}
    {notice && <div className="ask-notice" role="status"><Check size={14} />{notice}<button onClick={() => setNotice('')} aria-label="关闭提示">×</button></div>}
    {isLegacySnapshot && <div className="legacy-snapshot-note" role="status"><CircleAlert size={15} /><span>这是旧 CSV/XLSX 数据集生成的历史分析快照。它不会读取当前 SQL 数据库，也不能继续追问；点击“新建对话”即可基于电商 SQL 演示库提问。</span><button className="button button-soft" onClick={startNew}>新建数据库问数</button></div>}
    <div className={`ask-workspace ${showHistory ? '' : 'history-collapsed'}`}>
      {showHistory && <aside className="ask-history card-surface"><div className="ask-history-head"><strong>最近对话</strong><button className="icon-button" onClick={reloadConversations} aria-label="刷新历史"><ArrowDown size={14} /></button></div><button className="ask-new-thread" onClick={startNew}><Plus size={14} />开始新对话</button><div className="ask-history-list">{conversations.length ? conversations.map((item) => <button key={item.id} className={`ask-history-item ${activeConversation?.id === item.id ? 'active' : ''}`} onClick={() => void openConversation(item)}><MessageCircle size={14} /><span><strong>{item.title}</strong><small>{item.dataset_name} · {item.turn_count} 轮</small></span></button>) : <div className="ask-history-empty">提问后，对话会自动保存在这里。</div>}</div></aside>}
      <section className="ask-main card-surface" data-tour="ask-main">
        <div className="ask-main-toolbar"><div className="ask-main-context"><span className="ask-live-dot" />{activeConversation ? activeConversation.dataset_name : selectedSourceId === 'ecommerce-sql-demo-v1' ? '电商 SQL 演示库' : managedSources.find((item) => item.id === selectedSourceId)?.name || 'PostgreSQL 数据源'}<small>{isLegacySnapshot ? '历史文件快照 · 只读' : selectedSourceId === 'ecommerce-sql-demo-v1' ? '模拟数据 · 只读' : '个人数据源 · 只读'}</small></div><button className="ask-history-toggle" onClick={() => setShowHistory((value) => !value)}>{showHistory ? '隐藏历史' : '显示历史'}</button></div>
        <div className="ask-thread" ref={scrollRef}>
          {!turns.length && !pendingQuestion && <div className="ask-welcome"><span className="ask-welcome-icon"><Sparkles size={20} /></span><h2>你想了解什么经营问题？</h2><p>我会根据当前数据源“{selectedSourceName}”已确认的指标与维度，生成只读查询建议。</p><div className="ask-suggestion-grid">{suggestions.length ? suggestions.map((item) => <button key={item} onClick={() => setQuestion(item)}>{item}<ArrowRight size={13} /></button>) : <span className="ask-suggestion-empty">当前数据源暂无已确认的推荐指标，请先到“数据与语义”完成字段口径确认。</span>}</div></div>}
          {turns.map((turn) => <TurnView key={turn.id} turn={turn} readOnlySnapshot={isLegacySnapshot} onFollowUp={(value) => void sendQuestion(undefined, value)} onFavorite={() => void toggleFavorite(turn.id, turn.is_favorite)} onReport={() => void makeReport(turn)} />)}
          {pendingQuestion && <div className="ask-turn ask-pending-turn" aria-live="polite"><div className="ask-user-message"><span className="ask-user-avatar">我</span><div><small>你的问题</small><p>{pendingQuestion}</p></div></div></div>}
          {busy && <div className="ask-assistant-message ask-progress-message" role="status" aria-live="polite"><span className="ask-ai-icon"><Sparkles size={14} /></span><div className="ask-answer-body"><p className="ask-progress-current">{progressSummary(progressEvents)}</p><div className="ask-progress-meta"><LoaderCircle size={12} className="spin-icon" /><span>正在处理</span><span aria-hidden="true">·</span><span>已完成 {progressEvents.filter((item) => item.status === 'completed').length} 个步骤</span></div><details className="ask-progress-details"><summary>查看处理详情</summary><ol>{progressEvents.map((item, index) => <li className={`ask-progress-item is-${item.status}`} key={`${item.node}-${index}`}><span className="ask-progress-dot">{item.status === 'completed' ? <Check size={11} /> : item.status === 'running' ? <LoaderCircle size={11} className="spin-icon" /> : item.status === 'failed' ? <CircleAlert size={11} /> : index + 1}</span><span>{progressLabels[item.node] || item.node}</span><small>{progressStatusLabel(item.status)}{item.duration_ms != null ? ` · ${item.duration_ms} ms` : ''}</small></li>)}</ol></details></div></div>}
        </div>
        {pendingClarification && <div className="ask-clarification-controls"><span>当前有一条待确认的问题。你可以补充回答，或取消后直接作为新问题发送。</span><button type="button" className={clarificationReplyTo === latestTurn?.id ? 'active' : ''} onClick={() => setClarificationReplyTo(latestTurn?.id || null)}>回答这条澄清</button><button type="button" onClick={() => void cancelClarification()}>取消澄清</button><button type="button" onClick={() => setClarificationReplyTo(null)}>作为新问题</button></div>}
        <form className="ask-composer" onSubmit={(event) => void sendQuestion(event)}><textarea value={question} onChange={(event) => setQuestion(event.target.value)} onKeyDown={onComposerKeyDown} placeholder={isLegacySnapshot ? '历史文件分析为只读快照，请新建对话查询当前数据库…' : clarificationReplyTo ? '请回答上方澄清问题…' : '例如：最近 30 天净销售额比之前 30 天变化多少？'} rows={2} maxLength={2000} aria-label="输入经营分析问题" disabled={isLegacySnapshot} /><div className="ask-composer-foot"><span><Clock3 size={12} />{isLegacySnapshot ? '当前历史快照不能继续查询' : clarificationReplyTo ? '本条回复将绑定到待确认轮次' : `当前数据源：${selectedSourceId === 'ecommerce-sql-demo-v1' ? '电商 SQL 演示库' : managedSources.find((item) => item.id === selectedSourceId)?.name || 'PostgreSQL'}；默认最近 30 天，可指定全部时间或自定义日期`}</span><button className="button button-primary" type="submit" disabled={busy || isLegacySnapshot || !question.trim()}>{busy ? <LoaderCircle size={15} className="spin-icon" /> : <Send size={15} />}发送</button></div></form>
      </section>
    </div>
  </div>
}

function TurnView({ turn, onFollowUp, onFavorite, onReport, readOnlySnapshot = false }: { turn: QueryTurnInfo; onFollowUp: (question: string) => void; onFavorite: () => void; onReport: () => void; readOnlySnapshot?: boolean }) {
  const result = turn.result as QueryResult
  const answer = turn.answer
  const isQuery = turn.status === 'query' && Boolean(result?.metrics)
  return <article className="ask-turn">
    <div className="ask-user-message"><span className="ask-user-avatar">我</span><div><small>你的问题</small><p>{turn.question}</p></div></div>
    <div className="ask-assistant-message"><span className="ask-ai-icon"><Sparkles size={14} /></span><div className="ask-answer-body"><div className="ask-answer-label">ChatBI 分析 <span>· {readOnlySnapshot ? '历史快照结果' : turn.status === 'error' ? '未完成' : turn.status === 'clarify' ? '需要确认' : turn.status === 'unsupported' ? '当前数据不支持' : '真实数据结果'}</span></div><p className="ask-conclusion">{answer?.conclusion || '没有生成解释文本。'}</p>
      {answer?.key_changes?.length > 0 && <AnswerList title="关键变化" items={answer.key_changes} />}
      {answer?.drivers?.length > 0 && <AnswerList title="贡献因素" items={answer.drivers} />}
      {answer?.trend_evidence?.length > 0 && <AnswerList title="趋势证据" items={answer.trend_evidence} />}
      {answer?.limitations?.length > 0 && <AnswerList title="数据限制" items={answer.limitations} />}
      {isQuery && <ResultView result={result} />}
      {isQuery && <div className="ask-turn-actions"><button className={turn.is_favorite ? 'favorited' : ''} onClick={onFavorite}><Heart size={13} fill={turn.is_favorite ? 'currentColor' : 'none'} />{turn.is_favorite ? '已收藏' : '收藏分析'}</button><button onClick={onReport}><FileChartColumn size={13} />整理为报表</button></div>}
      {!readOnlySnapshot && answer?.follow_up_questions?.length > 0 && <div className="ask-followups"><small>你可以继续追问</small>{answer.follow_up_questions.map((item) => <button key={item} onClick={() => onFollowUp(item)}>{item}<ArrowRight size={12} /></button>)}</div>}
      <div className="ask-saved-label"><Check size={12} />已自动保存 · {new Date(turn.created_at).toLocaleString('zh-CN')}</div>
    </div></div>
  </article>
}

function AnswerList({ title, items }: { title: string; items: string[] }) {
  return <div className="ask-answer-section"><strong>{title}</strong><ul>{items.map((item, index) => <li key={`${title}-${index}`}>{item}</li>)}</ul></div>
}

function ResultView({ result }: { result: QueryResult }) {
  const [showDetails, setShowDetails] = useState(false)
  const [chartMode, setChartMode] = useState<'line' | 'column' | 'pie' | 'table'>(result.chart?.type === 'line' ? 'line' : 'column')
  const firstMetric = Object.keys(result.metrics)[0]
  const start = result.period.start || '全部日期'
  const end = result.period.end || '至今'
  const money = (value: number | null, unit: string) => value == null ? '—' : unit === 'CNY' ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : unit === 'percent' ? `${value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}%` : value.toLocaleString('zh-CN')
  return <div className="ask-result-block">
    <div className="ask-result-meta"><span><Database size={12} />{result.dataset.name}</span><span><Clock3 size={12} />{start} 至 {end}</span><span><FileText size={12} />匹配 {result.sample_scope.matching_rows.toLocaleString('zh-CN')} 行</span></div>
    <div className="ask-metric-cards">{Object.entries(result.metrics).map(([key, metric]) => { const comparison = result.comparison?.[key]; return <article className="ask-metric-result" key={key}><small>{metric.label}</small><strong>{money(metric.value, metric.unit)}</strong>{comparison && <span className={comparison.delta != null && comparison.delta < 0 ? 'down' : 'up'}>对比 {money(comparison.previous, metric.unit)} · {comparison.delta == null ? '—' : `${comparison.delta > 0 ? '+' : ''}${money(comparison.delta, metric.unit)} (${comparison.change_pct == null ? '—' : `${comparison.change_pct > 0 ? '+' : ''}${comparison.change_pct}%`})`}</span>}<em>{metric.formula || '服务端已确认指标口径'}</em></article> })}</div>
    {result.previous_period && <div className="ask-period-note">对比期间：{result.previous_period.start || '—'} 至 {result.previous_period.end || '—'}；对比方式：{result.previous_period.comparison === 'previous_period' ? '上一周期' : '去年同期'}。</div>}
    {result.chart && result.chart.data.length > 0 && <div className="ask-chart-card"><div className="ask-chart-heading"><div><strong>查询结果图表</strong><small>图表由服务端计算结果生成，切换仅改变展示形式</small></div><div className="ask-chart-controls" role="group" aria-label="切换查询结果图表">{(result.chart.type === 'line' ? ['line','column','table'] : result.chart.data.length <= 8 ? ['column','pie','table'] : ['column','table']).map((mode) => <button type="button" key={mode} className={chartMode === mode ? 'active' : ''} aria-pressed={chartMode === mode} onClick={() => setChartMode(mode as typeof chartMode)}>{({ line: '折线', column: '柱状', pie: '扇形', table: '表格' } as Record<string,string>)[mode]}</button>)}</div></div><ResultChart result={result} mode={chartMode} /></div>}
    {result.groups.length > 0 && <div className="ask-group-table"><div className="ask-table-title"><Table2 size={14} /><strong>分组结果与贡献拆分</strong></div><div className="ask-overflow-table"><table><thead><tr>{Object.keys(result.groups[0].dimensions).map((dimension) => <th key={dimension}>{dimension}</th>)}{Object.keys(result.metrics).map((key) => <th key={key}>{result.metrics[key].label}</th>)}{result.previous_period && <th>变化</th>}</tr></thead><tbody>{result.groups.map((group, index) => <tr key={index}>{Object.values(group.dimensions).map((value, i) => <td key={i}>{value}</td>)}{Object.keys(result.metrics).map((key) => <td key={key}>{money(group.metrics[key] ?? null, result.metrics[key].unit)}</td>)}{result.previous_period && <td>{group.changes[firstMetric]?.delta == null ? '—' : money(group.changes[firstMetric].delta, result.metrics[firstMetric].unit)}</td>}</tr>)}</tbody></table></div></div>}
    {result.details && <section className="ask-detail-section"><button className="ask-detail-toggle" onClick={() => setShowDetails((value) => !value)}><Table2 size={14} />{showDetails ? '收起' : '查看'}数据明细（显示 {result.details.returned_rows} / {result.details.matching_rows} 行）<ArrowDown size={13} className={showDetails ? 'rotated' : ''} /></button>{showDetails && <div className="ask-overflow-table"><table><thead><tr>{result.details.columns.map((column) => <th key={column}>{column}</th>)}</tr></thead><tbody>{result.details.rows.map((row, index) => <tr key={index}>{result.details?.columns.map((column) => <td key={column}>{row[column] || '—'}</td>)}</tr>)}</tbody></table></div>}</section>}
    {result.limitations.length > 0 && <div className="ask-result-limitations"><CircleAlert size={13} />{result.limitations.join(' ')}</div>}
    {result.query_trace && <details className="ask-sql-trace"><summary>查看本次实际执行 SQL 与参数</summary><div><small>{result.query_trace.sql_generated_by_model ? 'DeepSeek 生成并通过校验' : '使用服务端安全 SQL 编译器（模型 SQL 未通过等价性核对）'}</small><strong>汇总 SQL</strong><pre>{result.query_trace.summary_sql}</pre>{result.query_trace.group_sql !== result.query_trace.summary_sql && <><strong>分组 SQL</strong><pre>{result.query_trace.group_sql}</pre></>}<strong>绑定参数</strong><pre>{JSON.stringify(result.query_trace.parameters, null, 2)}</pre></div></details>}
  </div>
}

function ResultChart({ result, mode }: { result: QueryResult; mode: 'line' | 'column' | 'pie' | 'table' }) {
  const chart = result.chart!
  const series = chart.series[0]
  const data = chart.data.slice(0, 366)
  const values = data.map((point) => Number(point[series.metric_id] || 0))
  const max = Math.max(...values, 1)
  const min = Math.min(...values, 0)
  const unit = result.metrics[series.metric_id]?.unit || 'CNY'
  const fmt = (value: number) => unit === 'CNY' ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : value.toLocaleString('zh-CN')
  if (mode === 'table') return <div className="ask-overflow-table"><table><thead><tr><th>{chart.type === 'line' ? '日期' : '分类'}</th><th>{series.label}</th></tr></thead><tbody>{data.map((point, index) => <tr key={`${point.label}-${index}`}><td>{String(point.label)}</td><td>{fmt(values[index])}</td></tr>)}</tbody></table></div>
  if (mode === 'pie') {
    const total = values.reduce((sum, value) => sum + value, 0)
    const colors = ['#7658c9','#a58bd9','#5f9e88','#e3a65e','#6a91c9','#d77f88','#68aaa8','#aa87ac']
    return <div className="ask-pie-result"><PieChart data={data.map((point, index) => ({ id: index, label: String(point.label), value: values[index], color: colors[index % colors.length] }))} unit={unit} label={series.label} /><div>{data.map((point,index)=><span key={index}><i style={{background:colors[index%colors.length]}} />{chartDisplayLabel(String(point.label))}<strong>{total ? `${(values[index]/total*100).toFixed(1)}%` : '0%'}</strong><small>{fmt(values[index])}</small></span>)}</div></div>
  }
  if (mode === 'line') {
    const width = 680, height = 220, pad = 22
    const points = values.map((value, index) => `${pad + (data.length <= 1 ? 0 : index * (width - pad * 2) / (data.length - 1))},${height - pad - ((value - min) / (max - min || 1)) * (height - pad * 2)}`).join(' ')
    return <div className="ask-line-chart"><svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${series.label}趋势图`}><path d={`M ${pad} ${height - pad} H ${width - pad}`} className="chart-axis" /><polyline points={points} className="chart-line" />{values.map((value, index) => { const x = pad + (data.length <= 1 ? 0 : index * (width - pad * 2) / (data.length - 1)); const y = height - pad - ((value - min) / (max - min || 1)) * (height - pad * 2); return <circle key={index} cx={x} cy={y} r="3.5" className="chart-point"><title>{String(data[index].label)}：{value.toLocaleString('zh-CN')}</title></circle> })}</svg><div className="ask-chart-labels">{data.filter((_, index) => index === 0 || index === data.length - 1 || index % Math.ceil(data.length / 5) === 0).map((point, index) => <span key={`${point.label}-${index}`}>{point.label}</span>)}</div></div>
  }
  return <ColumnChart data={data.map((point, index) => ({ id: index, label: String(point.label), value: Number(point[series.metric_id] || 0) }))} unit={unit} label={series.label} />
}

