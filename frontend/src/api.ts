export type PublicConfig = {
  registration_mode: 'open' | 'invite_only' | 'closed'
  demo_available: boolean
  ai_configured: boolean
  auth_protection: {
    login_ip_limit: number
    login_window_seconds: number
    register_ip_limit: number
    register_window_seconds: number
    login_failure_limit: number
    login_lockout_seconds: number
  }
  stage: string
}

export type DemoBusinessField = {
  name: string
  data_type: string
  nullable: boolean
  primary_key: boolean
  foreign_keys: Array<{ schema: string; table: string; column: string }>
  comment: string | null
}

export type DemoBusinessTable = {
  name: string
  kind: 'table' | 'view'
  comment: string | null
  columns: DemoBusinessField[]
  primary_key: string[]
  unique_constraints: string[][]
  foreign_keys: Array<{ columns: string[]; references: string; referenced_columns: string[] }>
  indexes: Array<{ name: string | null; columns: string[]; unique: boolean }>
}

export type DemoBusinessSource = {
  name: string
  source_type: 'business_demo_postgresql'
  demo: true
  simulated: true
  read_only: true
  status: 'not_configured' | 'configuration_error' | 'unavailable' | 'schema_not_initialized' | 'permission_error' | 'connected'
  message: string
  schema: string
  database_name?: string
  dataset_version?: string
  random_seed?: number
  data_start?: string
  data_end?: string
  data_updated_at?: string
  row_counts?: Record<string, number>
  metric_definitions?: Record<string, string>
  tables: DemoBusinessTable[]
}

export type ManagedPostgresSource = {
  id: string
  name: string
  status: 'not_configured' | 'not_available' | 'mapping_required' | 'validation_required' | 'ready' | 'unavailable'
  is_owner: boolean
  schema: string | null
  relation: string | null
  mapping_confirmed: boolean
  business_view_semantics_confirmed?: boolean
  query_enabled?: boolean
  order_id_column?: string | null
  grain?: 'order' | 'item' | null
  metrics: Array<{ id: string; column?: string; definition?: string; confirmed?: boolean }>
  dimensions: Array<{ id: string; column?: string; confirmed?: boolean }>
  tables: Array<{ name: string; kind: 'table' | 'view'; columns: Array<{ name: string; data_type: string; nullable: boolean }>; primary_key: string[]; foreign_keys: Array<{ columns: string[]; references: string; referenced_columns: string[] }> }>
  database_name?: string | null
  message: string
}
export type ManagedPostgresSources = { sources: ManagedPostgresSource[]; limit: number; message?: string }
export type SemanticEntry = { label: string; english_name: string; definition: string; english_definition: string; aliases: string[]; ambiguity_terms: string[] }
export type CustomMetric = {
  id: string; label: string; english_name: string; definition: string; english_definition: string
  source_view: string; grain: 'order' | 'item'; operation: 'sum' | 'avg' | 'count' | 'count_distinct' | 'min' | 'max' | 'ratio'
  field: string; numerator_field: string; numerator_operation: string; denominator_field: string; denominator_operation: string
  aggregation_rule: 'additive' | 'semi_additive' | 'non_additive'; unit: string; scope: string
  filters: Array<{ field: string; operator: 'eq' | 'in'; value: string | number | boolean | Array<string | number | boolean> }>
  aliases: string[]; ambiguity_terms: string[]
}
export type MetricView = { grain: 'order' | 'item'; columns: Record<string, string> }
export type SemanticModel = { source_id: string; version: number; config: { metrics: Record<string, SemanticEntry>; dimensions: Record<string, SemanticEntry>; custom_metrics: CustomMetric[] }; available_views?: Record<string, MetricView>; available_views_error?: string }

export class ApiError extends Error {
  status: number
  retryAfterSeconds: number | null

  constructor(message: string, status: number, retryAfterSeconds: number | null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.retryAfterSeconds = retryAfterSeconds
  }
}

type CacheEntry = { value: unknown; expiresAt: number }
const responseCache = new Map<string, CacheEntry>()
const inFlightRequests = new Map<string, Promise<unknown>>()
const CACHE_TTL_MS = 60_000
const MAX_CACHE_ENTRIES = 200

function storeCachedValue(key: string, value: unknown) {
  responseCache.delete(key)
  responseCache.set(key, { value, expiresAt: Date.now() + CACHE_TTL_MS })
  while (responseCache.size > MAX_CACHE_ENTRIES) responseCache.delete(responseCache.keys().next().value as string)
}

function peekCachedValue<T>(key: string): T | undefined {
  const entry = responseCache.get(key)
  if (!entry) return undefined
  if (entry.expiresAt <= Date.now()) { responseCache.delete(key); return undefined }
  responseCache.delete(key)
  responseCache.set(key, entry)
  return entry.value as T
}

async function cachedRequest<T>(key: string, load: () => Promise<T>, force = false): Promise<T> {
  if (!force) {
    const cached = peekCachedValue<T>(key)
    if (cached !== undefined) return cached
    const pending = inFlightRequests.get(key)
    if (pending) return pending as Promise<T>
  }
  let pending: Promise<T>
  pending = load().then((value) => {
    if (inFlightRequests.get(key) === pending) storeCachedValue(key, value)
    return value
  }).finally(() => { if (inFlightRequests.get(key) === pending) inFlightRequests.delete(key) })
  inFlightRequests.set(key, pending)
  return pending
}

export function invalidateApiCache(...prefixes: string[]) {
  if (prefixes.length === 0) {
    responseCache.clear()
    inFlightRequests.clear()
    return
  }
  for (const key of responseCache.keys()) if (prefixes.some((prefix) => key.startsWith(prefix))) responseCache.delete(key)
  for (const key of inFlightRequests.keys()) if (prefixes.some((prefix) => key.startsWith(prefix))) inFlightRequests.delete(key)
}

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(',')}]`
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>
    return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`).join(',')}}`
  }
  return JSON.stringify(value) ?? 'null'
}

function dashboardRequestKey(dataset_id: string | undefined, payload: { range?: 'last_n_days' | 'all' | 'custom'; start?: string; end?: string; filters?: Record<string, string> }) {
  const normalized = { ...payload, filters: Object.fromEntries(Object.entries(payload.filters || {}).sort(([left], [right]) => left.localeCompare(right))) }
  return { key: `dashboard:${dataset_id || 'active'}:${stableJson(normalized)}`, payload: normalized }
}

export type AuthState = {
  authenticated: boolean
  email?: string | null
  mode: 'anonymous' | 'user' | 'demo'
  message?: string
}

export type AccountInfo = {
  mode: 'user' | 'demo'
  email: string | null
  created_at: string | null
}

export type AnalysisAnswer = {
  conclusion: string
  key_changes: string[]
  drivers: string[]
  trend_evidence: string[]
  limitations: string[]
  follow_up_questions: string[]
  error?: string
}
export type QueryPlanInfo = {
  status: 'query' | 'clarify' | 'unsupported'
  metric_ids: string[]
  time_range: { kind: 'all' | 'last_n_days' | 'custom'; days?: number | null; start?: string | null; end?: string | null } | null
  comparison: 'none' | 'previous_period' | 'previous_year'
  filters: Array<{ dimension_id: string; operator: 'eq' | 'in'; value: string | number | boolean | Array<string | number | boolean> }>
  group_by: string[]
  sort: { metric_id: string; direction: 'asc' | 'desc' } | null
  limit: number
  request_detail: boolean
  chart_type: 'line' | 'bar' | 'table' | 'metric' | 'none'
  clarifying_question?: string | null
  reason?: string | null
}
export type QueryResult = {
  dataset: { id: string; name: string; mode: 'demo' | 'upload' | 'business_demo_postgresql' | 'managed_postgresql' }
  period: { start: string | null; end: string | null; kind: string }
  previous_period: { start: string | null; end: string | null; comparison: string; matching_rows: number } | null
  filters: Array<{ dimension_id: string; label: string; operator: string; value: unknown }>
  metrics: Record<string, { label: string; value: number | null; unit: string; formula: string }>
  comparison: Record<string, { current: number | null; previous: number | null; delta: number | null; change_pct: number | null }>
  groups: Array<{ dimensions: Record<string, string>; metrics: Record<string, number | null>; previous_metrics: Record<string, number | null> | null; changes: Record<string, { current: number | null; previous: number | null; delta: number | null; change_pct: number | null }>; row_count: number }>
  drivers: QueryResult['groups']
  chart: { type: string; x_key: string | null; x_label: string; series: Array<{ metric_id: string; label: string }>; data: Array<Record<string, string | number | null>> } | null
  details: { columns: string[]; rows: Array<Record<string, string | null>>; returned_rows: number; matching_rows: number; truncated: boolean } | null
  sample_scope: { matching_rows: number; dataset_rows: number | null; date_field: string | null }
  limitations: string[]
  available_metric_ids: string[]
  query_trace?: { sql_generated_by_model: boolean; summary_sql: string; group_sql: string; parameters: Record<string, unknown>; candidate_attempts?: number; candidate_result_verified?: boolean; fallback_reason?: string | null }
}
export type QueryTurnInfo = {
  id: string
  sequence: number
  question: string
  status: 'query' | 'clarify' | 'unsupported' | 'error'
  is_favorite: boolean
  plan: QueryPlanInfo | Record<string, never>
  result: QueryResult | Record<string, never>
  answer: AnalysisAnswer
  context: Record<string, unknown>
  created_at: string
}
export type ConversationInfo = {
  id: string
  title: string
  dataset_id: string | null
  data_source_id?: string | null
  dataset_name: string
  mode: 'user' | 'demo'
  created_at: string
  updated_at: string
  turn_count: number
  has_favorites: boolean
  last_question: string | null
  turns?: QueryTurnInfo[]
}
export type AskResponse = { status: QueryTurnInfo['status']; conversation: ConversationInfo; turn: QueryTurnInfo; result: QueryResult | Record<string, never>; answer: AnalysisAnswer; interpretation_warning?: string | null }
export type AskProgressEvent = { node: string; status: 'running' | 'completed' | 'retrying' | 'fallback' | 'failed'; duration_ms?: number; error_code?: string | null }
export type DashboardResult = {
  dataset: QueryResult['dataset']
  period: QueryResult['period']
  metrics: QueryResult['metrics']
  comparison: QueryResult['comparison']
  available_metrics: Array<{ key: string; label: string; formula?: string }>
  unavailable_metrics: Array<{ key: string; label: string; reason: string | null }>
  conversion_hidden_reason: string | null
  filters: Record<string, string>
  filter_options: Record<string, { label: string; values: string[] }>
  trend: QueryResult | null
  breakdowns: Record<string, QueryResult>
  limitations: string[]
}
export type FavoriteInfo = { turn_id: string; conversation_id: string; question: string; status: string; dataset_id: string | null; dataset_name: string; mode: 'user' | 'demo'; created_at: string; result: QueryResult | Record<string, never>; answer: AnalysisAnswer }
export type ReportInfo = { id: string; title: string; dataset_id: string | null; dataset_name: string; source_turn_id: string | null; mode: 'user' | 'demo'; content: { question: string; answer: AnalysisAnswer; result: QueryResult; context: Record<string, unknown>; created_at: string }; created_at: string; updated_at: string }

function errorMessage(payload: { detail?: unknown; message?: string }): string {
  if (typeof payload.detail === 'string') return payload.detail
  if (payload.detail && typeof payload.detail === 'object' && 'message' in payload.detail) return String((payload.detail as { message: unknown }).message)
  return payload.message || '请求暂时未完成，请稍后重试'
}

function readCookie(name: string): string {
  const prefix = `${name}=`
  const entry = document.cookie.split('; ').find((part) => part.startsWith(prefix))
  return entry ? decodeURIComponent(entry.slice(prefix.length)) : ''
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method || 'GET').toUpperCase()
  const headers = new Headers(init.headers)
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = readCookie('chatbi_csrf')
    if (csrf) headers.set('X-CSRF-Token', csrf)
  }
  const response = await fetch(`/api${path}`, { ...init, method, headers, credentials: 'include' })
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    const retryAfterHeader = response.headers.get('Retry-After')
    const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : Number.NaN
    throw new ApiError(errorMessage(payload), response.status, Number.isFinite(retryAfter) ? retryAfter : null)
  }
  return payload as T
}

async function requestAskStream(payload: { question: string; conversation_id?: string; clarification_turn_id?: string; data_source_id?: string }, onProgress?: (event: AskProgressEvent) => void): Promise<AskResponse> {
  const headers = new Headers({ 'Content-Type': 'application/json', Accept: 'text/event-stream' })
  const csrf = readCookie('chatbi_csrf')
  if (csrf) headers.set('X-CSRF-Token', csrf)
  const response = await fetch('/api/analytics/ask/stream', { method: 'POST', headers, credentials: 'include', body: JSON.stringify(payload) })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new ApiError(errorMessage(body), response.status, null)
  }
  if (!response.body) throw new Error('浏览器未能建立查询进度连接，请重试。')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const received: { result?: AskResponse } = {}
  const consumeFrame = (frame: string) => {
    let eventName = 'message'
    const data: string[] = []
    for (const line of frame.replace(/\r/g, '').split('\n')) {
      if (line.startsWith('event:')) eventName = line.slice(6).trim()
      else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
    }
    if (!data.length) return
    const value = JSON.parse(data.join('\n'))
    if (eventName === 'progress') onProgress?.(value as AskProgressEvent)
    else if (eventName === 'result') received.result = value as AskResponse
    else if (eventName === 'error') throw new ApiError(String(value.message || '本轮问数未完成，请稍后重试。'), 422, null)
  }

  while (true) {
    const { value, done } = await reader.read()
    buffer += decoder.decode(value, { stream: !done })
    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      consumeFrame(buffer.slice(0, boundary))
      buffer = buffer.slice(boundary + 2)
      boundary = buffer.indexOf('\n\n')
    }
    if (done) break
  }
  if (buffer.trim()) consumeFrame(buffer)
  if (!received.result) throw new Error('查询连接提前结束，没有收到结果。请检查网络后重试。')
  return received.result
}

export const api = {
  config: () => cachedRequest('public:config', () => request<PublicConfig>('/config')),
  me: () => cachedRequest('auth:me', () => request<AuthState>('/auth/me')),
  login: async (email: string, password: string) => { const value = await request<AuthState>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) }); invalidateApiCache(); return value },
  register: async (email: string, password: string, invitation_code?: string) => { const value = await request<AuthState>('/auth/register', { method: 'POST', body: JSON.stringify({ email, password, invitation_code }) }); invalidateApiCache(); return value },
  demo: async () => { const value = await request<AuthState>('/auth/demo', { method: 'POST', body: '{}' }); invalidateApiCache(); return value },
  logout: async () => { const value = await request<{ ok: boolean }>('/auth/logout', { method: 'POST', body: '{}' }); invalidateApiCache(); return value },
  account: () => request<AccountInfo>('/account'),
  demoBusinessSource: (force = false) => cachedRequest('data-source:ecommerce-demo', () => request<DemoBusinessSource>('/data-sources/ecommerce-demo'), force),
  semanticModel: (sourceId: string, force = false) => cachedRequest(`semantic-model:${sourceId}`, () => request<SemanticModel>(`/data-sources/semantic-model/${encodeURIComponent(sourceId)}`), force),
  saveSemanticModel: async (sourceId: string, config: SemanticModel['config']) => { const value = await request<SemanticModel>(`/data-sources/semantic-model/${encodeURIComponent(sourceId)}`, { method: 'PUT', body: JSON.stringify(config) }); invalidateApiCache(`semantic-model:${sourceId}`); return value },
  validateCustomMetric: async (sourceId: string, metric: Partial<CustomMetric>) => request<{ metric: CustomMetric; formula_preview: string; valid: boolean }>(`/data-sources/semantic-model/${encodeURIComponent(sourceId)}/validate-custom-metric`, { method: 'POST', body: JSON.stringify(metric) }),
  managedPostgresSources: (force = false) => cachedRequest('data-source:managed-postgresql', () => request<ManagedPostgresSources>(`/data-sources/managed-postgresql${force ? '?refresh_status=true' : ''}`), force),
  managedPostgresSource: (sourceId: string) => request<ManagedPostgresSource>(`/data-sources/managed-postgresql/${encodeURIComponent(sourceId)}`),
  testManagedPostgres: (payload: { name: string; host: string; port: number; database: string; username: string; password: string; schema: string }) => request<{ status: string; schema: string; objects: ManagedPostgresSource['tables']; database_name: string }>('/data-sources/managed-postgresql/test', { method: 'POST', body: JSON.stringify(payload) }),
  saveManagedPostgres: async (payload: { name: string; host: string; port: number; database: string; username: string; password: string; schema: string }) => { const value = await request<{ ok: boolean; id: string; name: string; schema: string; mapping_confirmed: boolean; message: string }>('/data-sources/managed-postgresql', { method: 'POST', body: JSON.stringify(payload) }); invalidateApiCache('data-source:managed-postgresql'); return value },
  saveManagedSemantics: async (sourceId: string, payload: { relation: string; grain: 'order' | 'item'; business_view_semantics_confirmed: boolean; order_id_column: string; metric_columns: Record<string, string>; dimension_columns: Record<string, string>; confirm_metric_ids: string[]; confirm_dimension_ids: string[] }) => { const value = await request<{ ok: boolean; mapping_confirmed: boolean; relation: string; metrics: string[]; dimensions: string[]; message: string }>(`/data-sources/managed-postgresql/${encodeURIComponent(sourceId)}/semantics`, { method: 'PUT', body: JSON.stringify(payload) }); invalidateApiCache('data-source:managed-postgresql', `semantic-model:${sourceId}`); return value },
  enableManagedPostgres: (sourceId: string, attestations: { readonly_permissions_verified: true; query_results_verified: true; source_isolation_verified: true }) => request<{ ok: boolean; query_enabled: boolean; message: string }>(`/data-sources/managed-postgresql/${encodeURIComponent(sourceId)}/enable`, { method: 'POST', body: JSON.stringify(attestations) }),
  deleteManagedPostgres: async (sourceId: string) => { const value = await request<{ ok: boolean }>(`/data-sources/managed-postgresql/${encodeURIComponent(sourceId)}`, { method: 'DELETE', body: '{}' }); invalidateApiCache('data-source:managed-postgresql'); return value },
  ask: async (question: string, conversation_id?: string, clarification_turn_id?: string, data_source_id?: string, onProgress?: (event: AskProgressEvent) => void) => { const value = await requestAskStream({ question, conversation_id, clarification_turn_id, data_source_id }, onProgress); invalidateApiCache('conversations:', 'favorites:'); return value },
  conversations: () => cachedRequest('conversations:list', () => request<{ conversations: ConversationInfo[] }>('/analytics/conversations')),
  cachedConversations: () => peekCachedValue<{ conversations: ConversationInfo[] }>('conversations:list'),
  searchConversations: (q: string) => cachedRequest(`conversations:search:${q}`, () => request<{ conversations: ConversationInfo[] }>(`/analytics/conversations?q=${encodeURIComponent(q)}`)),
  conversation: (conversation_id: string) => cachedRequest(`conversation:${conversation_id}`, () => request<ConversationInfo>(`/analytics/conversations/${conversation_id}`)),
  deleteConversation: async (conversation_id: string) => { const value = await request<{ ok: boolean }>(`/analytics/conversations/${conversation_id}`, { method: 'DELETE', body: '{}' }); invalidateApiCache('conversations:', 'favorites:'); return value },
  favorite: async (turn_id: string, favorite: boolean) => { const value = await request<{ ok: boolean; is_favorite: boolean }>(`/analytics/turns/${turn_id}/favorite`, { method: 'POST', body: JSON.stringify({ favorite }) }); invalidateApiCache('conversations:', 'favorites:'); return value },
  cancelClarification: async (turn_id: string) => { const value = await request<{ ok: boolean; status: string }>(`/analytics/turns/${turn_id}/clarification/cancel`, { method: 'POST', body: '{}' }); invalidateApiCache('conversation:', 'conversations:'); return value },
  favorites: (q = '') => cachedRequest(`favorites:${q}`, () => request<{ favorites: FavoriteInfo[] }>(`/analytics/favorites?q=${encodeURIComponent(q)}`)),
  cachedFavorites: () => peekCachedValue<{ favorites: FavoriteInfo[] }>('favorites:'),
  dashboard: (dataset_id: string | undefined, payload: { range?: 'last_n_days' | 'all' | 'custom'; start?: string; end?: string; filters?: Record<string, string>; data_source_id?: string }, force = false) => {
    const { key, payload: normalized } = dashboardRequestKey(dataset_id, payload)
    return cachedRequest(key, () => request<DashboardResult>('/analytics/dashboard', { method: 'POST', body: JSON.stringify(normalized) }), force)
  },
  cachedDashboard: (dataset_id: string | undefined, payload: { range?: 'last_n_days' | 'all' | 'custom'; start?: string; end?: string; filters?: Record<string, string>; data_source_id?: string }) => peekCachedValue<DashboardResult>(dashboardRequestKey(dataset_id, payload).key),
  reports: (q = '') => cachedRequest(`reports:${q}`, () => request<{ reports: ReportInfo[] }>(`/analytics/reports?q=${encodeURIComponent(q)}`)),
  report: (report_id: string) => cachedRequest(`report:${report_id}`, () => request<ReportInfo>(`/analytics/reports/${report_id}`)),
  createReport: async (turn_id: string, title?: string) => { const value = await request<ReportInfo>('/analytics/reports', { method: 'POST', body: JSON.stringify({ turn_id, title }) }); invalidateApiCache('reports:'); return value },
  deleteReport: async (report_id: string) => { const value = await request<{ ok: boolean }>(`/analytics/reports/${report_id}`, { method: 'DELETE', body: '{}' }); invalidateApiCache('reports:', `report:${report_id}`); return value },
  downloadReport: async (report_id: string, file_format: 'xlsx' | 'svg') => {
    const response = await fetch(`/api/analytics/reports/${report_id}/export/${file_format}`, { credentials: 'include' })
    if (!response.ok) throw new Error('报表导出失败，请稍后重试。')
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = file_format === 'xlsx' ? '经营分析报表.xlsx' : '经营分析报表.svg'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  },
}
