import { createContext, FormEvent, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import {
  ArrowRight, BarChart3, BookOpenText, ChevronDown, CircleHelp, Database,
  FileChartColumn, Files, Heart, Home, Layers3, LogOut, Menu, MessageCircle, PanelLeftClose,
  PanelLeftOpen, Settings2, ShieldCheck, Sparkles, X,
} from 'lucide-react'
import { AccountInfo, ApiError, api, AuthState, DashboardResult, ManagedPostgresSource, PublicConfig } from './api'
import { DataSourcesPage } from './DataSourcesPage'
import { AskPage } from './AskPage'
import { DashboardPage } from './DashboardPage'
import { LibraryPage } from './LibraryPage'

type AuthContextValue = {
  user: AuthState
  config: PublicConfig
  refresh: () => Promise<void>
  signIn: (next: AuthState) => void
  signOut: () => Promise<void>
}

const defaultUser: AuthState = { authenticated: false, mode: 'anonymous' }
const defaultConfig: PublicConfig = { registration_mode: 'open', demo_available: true, ai_configured: false, auth_protection: { login_ip_limit: 30, login_window_seconds: 900, register_ip_limit: 20, register_window_seconds: 3600, login_failure_limit: 5, login_lockout_seconds: 900 }, stage: 'foundation' }
const AuthContext = createContext<AuthContextValue | null>(null)

function useAuth() {
  const value = useContext(AuthContext)
  if (!value) throw new Error('AuthContext is missing')
  return value
}

export default function App() {
  const [user, setUser] = useState<AuthState>(defaultUser)
  const [config, setConfig] = useState<PublicConfig>(defaultConfig)
  const [ready, setReady] = useState(false)

  const refresh = async () => {
    try {
      const [auth, publicConfig] = await Promise.all([api.me(), api.config()])
      setUser(auth)
      setConfig(publicConfig)
    } catch {
      setUser(defaultUser)
    } finally {
      setReady(true)
    }
  }

  useEffect(() => { void refresh() }, [])

  const signIn = (next: AuthState) => {
    setUser(next)
  }
  const signOut = async () => {
    await api.logout()
    setUser(defaultUser)
  }

  const value = useMemo(() => ({ user, config, refresh, signIn, signOut }), [user, config])
  if (!ready) return <div className="boot-screen"><span className="brand-mark"><Sparkles size={19} /></span><span>正在打开工作台…</span></div>

  return <AuthContext.Provider value={value}>
    <Routes>
      <Route path="/login" element={user.authenticated ? <Navigate to="/" replace /> : <AuthPage kind="login" />} />
      <Route path="/register" element={user.authenticated ? <Navigate to="/" replace /> : <AuthPage kind="register" />} />
      <Route path="*" element={user.authenticated ? <AppShell /> : <Navigate to="/login" replace />} />
    </Routes>
  </AuthContext.Provider>
}

function AuthPage({ kind }: { kind: 'login' | 'register' }) {
  const { config, signIn } = useAuth()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [invitationCode, setInvitationCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const isRegister = kind === 'register'
  const needsInvite = config.registration_mode === 'invite_only'
  const registrationClosed = config.registration_mode === 'closed'
  const protection = config.auth_protection
  const loginWindow = formatDuration(protection.login_window_seconds)
  const registerWindow = formatDuration(protection.register_window_seconds)
  const lockoutWindow = formatDuration(protection.login_lockout_seconds)

  const describeAuthError = (caught: unknown) => {
    if (caught instanceof ApiError) {
      if (caught.status === 401 && !isRegister) return `邮箱或密码不正确。为保护账户，同一邮箱在 ${lockoutWindow} 内连续输错 ${protection.login_failure_limit} 次会临时锁定 ${lockoutWindow}，请核对后重试。`
      if (caught.status === 423 && !isRegister) {
        const wait = caught.retryAfterSeconds ? `约${formatDuration(caught.retryAfterSeconds)}` : lockoutWindow
        return `登录失败次数过多，当前邮箱已临时锁定。请等待${wait}后再试；连续输错 ${protection.login_failure_limit} 次会触发 ${lockoutWindow} 保护锁定。`
      }
      if (caught.status === 429) {
        const wait = caught.retryAfterSeconds ? `约${formatDuration(caught.retryAfterSeconds)}` : '一段时间'
        return isRegister
          ? `注册请求过于频繁，同一 IP 每 ${registerWindow}最多注册 ${protection.register_ip_limit} 次。请等待${wait}后重试。`
          : `登录请求过于频繁，同一 IP 每 ${loginWindow}最多登录 ${protection.login_ip_limit} 次。请等待${wait}后重试。`
      }
    }
    return caught instanceof Error ? caught.message : '操作未完成，请重试。'
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setError('')
    setSuccess('')
    if (isRegister && password.length < 10) {
      setError('密码至少需要 10 个字符。')
      return
    }
    setBusy(true)
    try {
      const auth = isRegister ? await api.register(email, password, invitationCode || undefined) : await api.login(email, password)
      signIn(auth)
      setSuccess(auth.mode === 'user' ? '登录成功，正在进入工作台…' : auth.message || '正在进入演示环境…')
      navigate('/', { replace: true })
    } catch (caught) {
      setError(describeAuthError(caught))
    } finally {
      setBusy(false)
    }
  }

  const startDemo = async () => {
    setError('')
    setBusy(true)
    try {
      const auth = await api.demo()
      signIn(auth)
      navigate('/', { replace: true })
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '暂时无法进入演示环境。')
    } finally {
      setBusy(false)
    }
  }

  return <main className="auth-layout">
    <section className="auth-intro">
      <div className="brand-lockup"><span className="brand-mark"><Sparkles size={20} /></span><span>ChatBI</span></div>
      <div className="intro-copy">
        <span className="eyebrow">E-COMMERCE BUSINESS INTELLIGENCE</span>
        <h1>让经营数据，<br /><em>开口说话。</em></h1>
        <p>用自然语言探索电商经营表现，把每一次追问变成清晰、有依据的分析。</p>
      </div>
      <div className="intro-art" aria-hidden="true"><div className="art-orb orb-a" /><div className="art-orb orb-b" /><div className="art-orb orb-c" /><div className="art-grid" /></div>
      <div className="intro-foot"><span className="status-dot" />为销售与运营团队设计的个人分析工作台</div>
    </section>

    <section className="auth-panel-wrap">
      <div className="auth-panel">
        <div className="auth-mobile-brand"><span className="brand-mark"><Sparkles size={18} /></span>ChatBI</div>
        <div className="auth-heading">
          <span className="eyebrow">{isRegister ? 'CREATE YOUR WORKSPACE' : 'WELCOME BACK'}</span>
          <h2>{isRegister ? '创建你的账户' : '欢迎回来'}</h2>
          <p>{isRegister ? '注册后即可开始管理自己的分析数据。' : '登录后继续探索你的经营数据。'}</p>
        </div>

        <div className="auth-protection-note" role="note">
          {isRegister
            ? `注册保护：同一 IP 每 ${registerWindow}最多注册 ${protection.register_ip_limit} 次。达到限制时，页面会提示等待时间。`
            : `登录保护：同一 IP 每 ${loginWindow}最多登录 ${protection.login_ip_limit} 次；同一邮箱在 ${lockoutWindow} 内连续输错 ${protection.login_failure_limit} 次，会临时锁定 ${lockoutWindow}。`}
        </div>

        <form className="auth-form" onSubmit={submit}>
          <label className="field-label" htmlFor="email">邮箱</label>
          <input id="email" type="email" autoComplete="email" required value={email} onChange={(event) => setEmail(event.target.value)} placeholder="name@example.com" />
          <div className="field-row"><label className="field-label" htmlFor="password">密码</label>{isRegister && <span className="field-hint">至少 10 个字符</span>}</div>
          <input id="password" type="password" autoComplete={isRegister ? 'new-password' : 'current-password'} required minLength={isRegister ? 10 : 1} value={password} onChange={(event) => setPassword(event.target.value)} placeholder={isRegister ? '创建一个安全密码' : '输入你的密码'} />
          {isRegister && needsInvite && <><label className="field-label" htmlFor="invite">邀请码</label><input id="invite" required value={invitationCode} onChange={(event) => setInvitationCode(event.target.value)} placeholder="输入管理员提供的邀请码" /></>}
          {error && <div className="form-alert error-alert" role="alert">{error}</div>}
          {success && <div className="form-alert success-alert" role="status">{success}</div>}
          <button className="button button-primary auth-submit" type="submit" disabled={busy || (isRegister && registrationClosed)}>
            {busy ? <span className="spinner" /> : null}{isRegister ? '创建账户' : '登录'}<ArrowRight size={17} />
          </button>
          {isRegister && registrationClosed && <p className="form-note">当前暂未开放注册。你仍可登录已有账户或体验演示模式。</p>}
        </form>

        <div className="auth-switch">{isRegister ? '已经有账户？' : '还没有账户？'} <Link to={isRegister ? '/login' : '/register'}>{isRegister ? '返回登录' : registrationClosed ? '注册暂未开放' : '创建账户'}</Link></div>
        {!isRegister && config.demo_available && <>
          <div className="auth-divider"><span>或者</span></div>
          <button className="button button-demo" type="button" onClick={startDemo} disabled={busy}>
            <Sparkles size={17} />一键体验演示环境<ArrowRight size={16} />
          </button>
        <div className="demo-caption"><span className="demo-pill">演示模式</span><span>可以查看模拟电商数据库与指标语义，并体验智能问数。</span></div>
        </>}
        <div className="auth-privacy"><ShieldCheck size={15} /><span>你的账户数据与演示环境分开保存</span></div>
      </div>
    </section>
  </main>
}

function formatDuration(seconds: number) {
  if (seconds >= 3600 && seconds % 3600 === 0) return `${seconds / 3600} 小时`
  if (seconds >= 60) return `${Math.ceil(seconds / 60)} 分钟`
  return `${seconds} 秒`
}

type NavItem = { label: string; path: string; icon: typeof Home; group: 'analysis' | 'content' | 'data' | 'settings' }
const navItems: NavItem[] = [
  { label: '工作台', path: '/', icon: Home, group: 'analysis' },
  { label: '智能问数', path: '/ask', icon: MessageCircle, group: 'analysis' },
  { label: '仪表盘', path: '/dashboard', icon: BarChart3, group: 'analysis' },
  { label: '分析记录与报表', path: '/library', icon: Files, group: 'content' },
  { label: '数据与语义', path: '/datasets', icon: Database, group: 'data' },
  { label: '设置与帮助', path: '/help', icon: Settings2, group: 'settings' },
]

function AppShell() {
  const { user, config, signOut } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const [collapsed, setCollapsed] = useState(() => window.innerWidth <= 1100 && window.innerWidth > 767)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [logoutError, setLogoutError] = useState('')
  const [guideOpen, setGuideOpen] = useState(() => window.localStorage.getItem('chatbi-onboarding-dismissed') !== 'yes')
  const [guideStep, setGuideStep] = useState(0)
  const page = navItems.find((item) => item.path === location.pathname) ?? (location.pathname === '/settings' ? { label: '账户设置' } : navItems[0])

  const leave = async () => {
    setLogoutError('')
    try { await signOut(); navigate('/login', { replace: true }) }
    catch (caught) { setLogoutError(caught instanceof Error ? caught.message : '退出失败，请重试。') }
  }

  const leaveDemoForAccount = async () => {
    try {
      await signOut()
      navigate('/register', { replace: true })
    } catch (caught) {
      setLogoutError(caught instanceof Error ? caught.message : '暂时无法切换到账户，请重试。')
    }
  }

  const grouped = [
    { label: '分析', group: 'analysis' }, { label: '内容', group: 'content' }, { label: '数据', group: 'data' },
  ] as const

  return <div className={`app-frame ${collapsed ? 'sidebar-collapsed' : ''}`}>
    {mobileOpen && <button className="mobile-scrim" aria-label="关闭导航" onClick={() => setMobileOpen(false)} />}
    <aside className={`sidebar ${mobileOpen ? 'mobile-open' : ''}`}>
      <div className="sidebar-brand"><span className="brand-mark"><Sparkles size={17} /></span>{!collapsed && <span className="brand-name">ChatBI</span>}
        <button className="icon-button collapse-toggle" aria-label={collapsed ? '展开侧边栏' : '收起侧边栏'} onClick={() => setCollapsed((value) => !value)}>{collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}</button>
        <button className="icon-button mobile-close" aria-label="关闭导航" onClick={() => setMobileOpen(false)}><X size={18} /></button>
      </div>
      <div className="workspace-switcher">
        <span className="workspace-icon"><BarChart3 size={16} /></span>
        {!collapsed && <span className="workspace-label">{user.mode === 'demo' ? '演示工作区' : '个人工作区'}<small>{user.mode === 'demo' ? '演示身份 · 模拟数据' : '个人账户'}</small></span>}
      </div>
      <nav className="side-nav" aria-label="主导航">
        {grouped.map(({ label, group }) => <div className="nav-group" key={group}>
          {!collapsed && <span className="nav-group-label">{label}</span>}
          {navItems.filter((item) => item.group === group).map((item) => <NavLink key={item.path} to={item.path} end={item.path === '/'} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`} onClick={() => setMobileOpen(false)} title={collapsed ? item.label : undefined}>
            <item.icon size={18} strokeWidth={1.8} /><span>{item.label}</span>{item.path === '/ask' && !collapsed && <span className="nav-key">⌘ K</span>}
          </NavLink>)}
        </div>)}
      </nav>
      {!collapsed && <div className="sidebar-bottom-card"><div className="help-card-icon"><BookOpenText size={17} /></div><strong>第一次使用？</strong><p>从快速指南开始，了解如何探索经营数据。</p><Link to="/help">查看使用指南 <ArrowRight size={14} /></Link></div>}
      <div className="sidebar-user-wrap">
        {logoutError && <div className="sidebar-error" role="alert">{logoutError}</div>}
        <button className="sidebar-user" onClick={() => setAccountOpen((value) => !value)} aria-expanded={accountOpen}>
          <span className="avatar">{user.mode === 'demo' ? '演' : (user.email?.[0]?.toUpperCase() || 'U')}</span>
          {!collapsed && <><span className="user-label">{user.mode === 'demo' ? '演示访客' : user.email}<small>{user.mode === 'demo' ? '一键体验' : '个人账户'}</small></span><ChevronDown size={15} /></>}
        </button>
        {accountOpen && <div className="account-menu"><button onClick={() => { setAccountOpen(false); navigate('/settings') }}><Settings2 size={15} />账户设置</button><button onClick={() => { setAccountOpen(false); navigate('/help') }}><BookOpenText size={15} />使用指南</button><button onClick={() => void leave()}><LogOut size={15} />退出登录</button></div>}
      </div>
    </aside>

    <div className="main-frame">
      <header className="topbar">
        <button className="icon-button mobile-menu-button" aria-label="打开导航" onClick={() => setMobileOpen(true)}><Menu size={19} /></button>
        <div className="breadcrumb"><span>ChatBI</span><span className="crumb-separator">/</span><strong>{page.label}</strong></div>
        <div className="topbar-actions">
          <div className="current-dataset" aria-label="数据库问数模式" data-tour="dataset-context"><span className="dataset-dot" /><span>数据库问数 · 数据源可在页面中选择</span></div>
          <Link to="/help" className="icon-button help-top" aria-label="帮助"><CircleHelp size={18} /></Link>
          <span className="top-avatar">{user.mode === 'demo' ? '演' : (user.email?.[0]?.toUpperCase() || 'U')}</span>
        </div>
      </header>

      <main className="page-content">
        {user.mode === 'demo' && <div className="demo-banner"><Sparkles size={15} /><span><strong>演示模式</strong> · 使用内置模拟电商数据；问数和经营指标由服务端实际计算，AI 解读需要配置模型服务。</span><button className="demo-switch-link" onClick={() => void leaveDemoForAccount()}>创建个人账户 <ArrowRight size={13} /></button></div>}
        <Routes>
          <Route path="/" element={<WorkspacePage />} />
          <Route path="/ask" element={<AskPage aiConfigured={config.ai_configured} userMode={user.mode as 'user' | 'demo'} />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/library" element={<LibraryPage />} />
          <Route path="/datasets" element={<DataSourcesPage userMode={user.mode as 'user' | 'demo'} />} />
          <Route path="/metrics" element={<Navigate to="/datasets?tab=metrics" replace />} />
          <Route path="/settings" element={<AccountSettingsPage />} />
          <Route path="/help" element={<HelpPage onReopenGuide={() => { setGuideStep(0); setGuideOpen(true) }} />} />
          <Route path="*" element={<WorkspacePage />} />
        </Routes>
      </main>
    </div>
    <nav className="mobile-bottom-nav" aria-label="手机主导航">
      {navItems.slice(0, 3).map((item) => <NavLink key={item.path} to={item.path} end={item.path === '/'} className={({ isActive }) => `mobile-nav-link ${isActive ? 'active' : ''}`}><item.icon size={19} /><span>{item.label}</span></NavLink>)}
      <NavLink to="/library" className={({ isActive }) => `mobile-nav-link ${isActive ? 'active' : ''}`}><Files size={19} /><span>内容</span></NavLink>
      <button className="mobile-nav-link" onClick={() => setMobileOpen(true)}><Menu size={19} /><span>更多</span></button>
    </nav>
    {guideOpen && <OnboardingGuide step={guideStep} setStep={setGuideStep} onClose={() => { setGuideOpen(false); window.localStorage.setItem('chatbi-onboarding-dismissed', 'yes') }} navigate={navigate} />}
  </div>
}

function AccountSettingsPage() {
  const { signOut } = useAuth()
  const navigate = useNavigate()
  const [account, setAccount] = useState<AccountInfo | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { void api.account().then(setAccount).catch((caught) => setError(caught instanceof Error ? caught.message : '无法读取账户信息。')) }, [])
  const leave = async () => {
    setBusy(true)
    try { await signOut(); navigate('/login', { replace: true }) }
    catch (caught) { setError(caught instanceof Error ? caught.message : '退出失败，请重试。') }
    finally { setBusy(false) }
  }
  return <div className="help-page">
    <div className="page-heading-row"><div><span className="eyebrow">ACCOUNT & PREFERENCES</span><h1>账户设置</h1><p>查看当前使用身份并安全退出。</p></div></div>
    {error && <div className="form-alert error-alert" role="alert">{error}</div>}
    <section className="settings-card card-surface">
      <div className="settings-card-heading"><span className="topic-icon"><Settings2 size={17} /></span><div><h2>账户信息</h2><p>账户与演示环境使用独立的会话身份。</p></div></div>
      {account ? <dl className="account-details"><div><dt>使用模式</dt><dd>{account.mode === 'demo' ? <span className="demo-pill">演示模式 · 内置模拟数据</span> : '个人账户'}</dd></div><div><dt>邮箱</dt><dd>{account.email || '演示访客（无需注册）'}</dd></div><div><dt>注册时间</dt><dd>{account.created_at ? new Date(account.created_at).toLocaleString('zh-CN') : '不适用'}</dd></div></dl> : !error && <div className="loading-inline"><span className="spinner" />正在读取账户信息…</div>}
      <div className="settings-actions"><button className="button button-soft" type="button" disabled={busy} onClick={() => void leave()}><LogOut size={15} />{busy ? '正在退出…' : account?.mode === 'demo' ? '退出演示模式' : '退出登录'}</button></div>
    </section>
    <div className="help-banner card-surface settings-help-link"><span className="help-banner-mark"><BookOpenText size={20} /></span><div><strong>需要操作帮助？</strong><p>快速开始、数据保留规则和常见问题都在帮助中心。</p></div><Link to="/help" className="button button-soft">打开帮助中心 <ArrowRight size={14} /></Link></div>
  </div>
}

function WorkspacePage() {
  const { user } = useAuth()
  const [question, setQuestion] = useState('')
  const [range, setRange] = useState<'last_n_days' | 'all' | 'custom'>('last_n_days')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [sourceId, setSourceId] = useState('ecommerce-sql-demo-v1')
  const [managedSources, setManagedSources] = useState<ManagedPostgresSource[]>([])
  const defaultDashboardPayload = { range: 'last_n_days' as const, data_source_id: 'ecommerce-sql-demo-v1' }
  const [dashboard, setDashboard] = useState<DashboardResult | null>(() => api.cachedDashboard('ecommerce-sql-demo-v1', defaultDashboardPayload) ?? null)
  const [recent, setRecent] = useState<Awaited<ReturnType<typeof api.conversations>>['conversations']>(() => api.cachedConversations()?.conversations.slice(0, 4) ?? [])
  const [favorites, setFavorites] = useState<Awaited<ReturnType<typeof api.favorites>>['favorites']>(() => api.cachedFavorites()?.favorites.slice(0, 4) ?? [])
  const [loadingOverview, setLoadingOverview] = useState(false)
  const [overviewError, setOverviewError] = useState('')
  const overviewRequestId = useRef(0)
  const navigate = useNavigate()
  const loadOverview = async (nextRange = range, nextStart = start, nextEnd = end, nextSourceId = sourceId) => {
    const requestId = ++overviewRequestId.current
    const dashboardPayload = { range: nextRange, ...(nextRange === 'custom' ? { start: nextStart, end: nextEnd } : {}), data_source_id: nextSourceId }
    const hasCachedOverview = Boolean(api.cachedDashboard(nextSourceId, dashboardPayload))
    if (!hasCachedOverview) setLoadingOverview(true)
    setOverviewError('')
    try {
      const [metrics, conversations, saved] = await Promise.all([
        api.dashboard(nextSourceId, dashboardPayload),
        api.conversations(), api.favorites(),
      ])
      if (requestId === overviewRequestId.current) { setDashboard(metrics); setRecent(conversations.conversations.slice(0, 4)); setFavorites(saved.favorites.slice(0, 4)) }
    } catch (caught) { if (requestId === overviewRequestId.current) setOverviewError(caught instanceof Error ? caught.message : '经营概览暂时无法加载。') }
    finally { if (requestId === overviewRequestId.current) setLoadingOverview(false) }
  }
  useEffect(() => {
    if (user.mode !== 'user') { setManagedSources([]); return }
    void api.managedPostgresSources(true).then((value) => setManagedSources(value.sources.filter((item) => item.status === 'ready'))).catch(() => setManagedSources([]))
  }, [user.mode])
  useEffect(() => {
    const payload = { range, ...(range === 'custom' ? { start, end } : {}), data_source_id: sourceId }
    setDashboard(api.cachedDashboard(sourceId, payload) ?? null)
    void loadOverview(range, start, end, sourceId)
  // loadOverview reads the date range and source selected by this effect.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceId])
  const selectedSource = managedSources.find((item) => item.id === sourceId)
  const selectedSourceName = sourceId === 'ecommerce-sql-demo-v1' ? '电商 SQL 演示库' : selectedSource?.name || 'PostgreSQL 数据源'
  const metricLabel = dashboard?.available_metrics.find((item) => item.key === 'net_sales_amount')?.label || dashboard?.available_metrics[0]?.label || '经营指标'
  const dimensionEntries = Object.entries(dashboard?.filter_options || {}).filter(([key]) => key !== 'date')
  const dateSupported = sourceId === 'ecommerce-sql-demo-v1' || Boolean(selectedSource?.dimensions.some((item) => item.id === 'date'))
  const readyQuestions = [
    ...(dateSupported ? [`最近 30 天${metricLabel}有什么变化？`] : []),
    ...(dimensionEntries[0] ? [`哪个${dimensionEntries[0][1].label}的${metricLabel}最高？`] : []),
    ...(dimensionEntries[1] ? [`按${dimensionEntries[1][1].label}拆分${metricLabel}，看看各组表现。`] : []),
  ]
  const money = (value: number | null | undefined, unit: string) => value == null ? '暂不可用' : unit === 'CNY' ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : value.toLocaleString('zh-CN')
  return <div className="workspace-page">
    <div className="page-heading-row"><div><span className="eyebrow">YOUR BUSINESS, IN CONTEXT</span><h1>早上好，欢迎回来 <span className="wave">✦</span></h1><p>从一个问题开始，看看数据能告诉你什么。问数建议和经营概览会根据当前选择的数据源更新。</p></div><div className="home-range"><select aria-label="选择经营概览数据源" value={sourceId} onChange={(event) => setSourceId(event.target.value)}><option value="ecommerce-sql-demo-v1">电商 SQL 演示库</option>{managedSources.map((item) => <option key={item.id} value={item.id}>{item.name} · PostgreSQL</option>)}</select><select aria-label="选择统计周期" value={range} onChange={(event) => { const next = event.target.value as typeof range; setRange(next); if (next !== 'custom') void loadOverview(next) }}><option value="last_n_days">最近 30 天</option><option value="all">全部时间</option><option value="custom">自定义日期</option></select>{range === 'custom' && <><input aria-label="开始日期" type="date" value={start} onChange={(event) => setStart(event.target.value)} /><input aria-label="结束日期" type="date" value={end} onChange={(event) => setEnd(event.target.value)} /><button className="button button-soft" disabled={!start || !end || start > end || loadingOverview} onClick={() => void loadOverview('custom', start, end)}>{loadingOverview ? '查询中…' : '应用'}</button></>}</div></div>
    <section className="query-starter card-surface">
      <div className="starter-overline"><span className="sparkle-mini"><Sparkles size={14} /></span>问问你的经营数据</div>
      <form className="starter-input-row" data-tour="home-question" onSubmit={(event) => { event.preventDefault(); navigate('/ask', { state: { question, dataSourceId: sourceId } }) }}>
        <input value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="例如：最近 30 天净销售额比之前 30 天变化多少？" aria-label="输入经营分析问题" />
        <button type="submit" className="button button-primary" disabled={!question.trim()}><span>开始分析</span><ArrowRight size={16} /></button>
      </form>
    <div className="starter-footer"><span><span className="dataset-dot" />当前数据源：{selectedSourceName} · PostgreSQL 只读查询</span><Link to="/datasets"><Database size={14} />查看数据与语义</Link></div>
      <div className="starter-prompts"><span>基于当前数据源试试这样问</span>{readyQuestions.length ? readyQuestions.map((item) => <button key={item} onClick={() => { setQuestion(item); navigate('/ask', { state: { question: item, dataSourceId: sourceId } }) }}>{item}<ArrowRight size={13} /></button>) : <span className="starter-prompts-empty">当前数据源还没有可用于推荐的问题；请先确认指标和分析维度。</span>}</div>
    </section>

    <div className="section-head"><div><h2>经营概览</h2><span className="section-caption">{dashboard?.dataset.name || selectedSourceName} · {dashboard?.period.start || '全量'} 至 {dashboard?.period.end || '全量'}</span></div><Link to="/dashboard" className="text-link">查看仪表盘 <ArrowRight size={14} /></Link></div>
    {overviewError && <div className="form-alert error-alert">{overviewError}<button className="button button-soft" onClick={() => void loadOverview()}>重试</button></div>}
    <section className="metric-grid" aria-label="经营指标状态">
      {dashboard?.available_metrics.map((item) => { const metric = dashboard.metrics[item.key]; const comparison = dashboard.comparison[item.key]; return <article className="metric-card card-surface" key={item.key}><div className="metric-top"><span>{item.label}</span><span className="metric-icon"><BarChart3 size={16} /></span></div><div className="metric-value">{loadingOverview ? '计算中…' : money(metric?.value, metric?.unit || 'CNY')}</div><div className="metric-foot"><span>{comparison?.change_pct != null ? `较上一周期 ${comparison.change_pct > 0 ? '+' : ''}${comparison.change_pct}%` : metric?.formula || item.formula}</span></div></article>})}
      {dashboard?.unavailable_metrics.map((item) => <article className="metric-card card-surface" key={item.key}><div className="metric-top"><span>{item.label}</span><span className="metric-icon"><BarChart3 size={16} /></span></div><div className="metric-value unavailable">暂不可用</div><div className="metric-foot"><span>{item.reason || '当前 SQL 数据源暂不支持该指标'}</span></div></article>)}
      {!dashboard && [0,1,2,3].map((item) => <article className="metric-card card-surface" key={item}><div className="metric-top"><span>正在读取指标…</span></div><div className="metric-value">{loadingOverview ? '计算中…' : '—'}</div></article>)}
    </section>
    <div className="metric-rule-note"><ShieldCheck size={15} /><span>仅展示当前数据源已确认且由 PostgreSQL 实际计算的指标。</span></div>

    <div className="home-lower-grid">
      <section className="content-card card-surface">
        <div className="section-head inner-head"><div><h2>最近提问</h2><span className="section-caption">你的分析会自动保存</span></div><Link to="/library" className="text-link">查看记录 <ArrowRight size={14} /></Link></div>
        {recent.length ? <div className="home-recent-list">{recent.map((item) => <button key={item.id} onClick={() => navigate('/ask', { state: { conversationId: item.id, datasetId: item.dataset_id } })}><MessageCircle size={14} /><span><strong>{item.title}</strong><small>{item.dataset_name} · {item.turn_count} 轮</small></span><ArrowRight size={13} /></button>)}</div> : <div className="empty-state compact-empty"><span className="empty-icon"><MessageCircle size={18} /></span><strong>还没有分析记录</strong><p>开始问一个问题，分析结果会出现在这里。</p><Link to="/ask" className="button button-soft">开始提问 <ArrowRight size={14} /></Link></div>}
      </section>
      <section className="content-card card-surface">
        <div className="section-head inner-head"><div><h2>收藏与报表</h2><span className="section-caption">保存重要发现，随时回来查看</span></div><Link to="/library" className="text-link">打开内容库 <ArrowRight size={14} /></Link></div>
        {favorites.length ? <div className="home-recent-list">{favorites.map((item) => <button key={item.turn_id} onClick={() => navigate('/ask', { state: { conversationId: item.conversation_id, datasetId: item.dataset_id } })}><Heart size={14} /><span><strong>{item.question}</strong><small>{item.dataset_name} · 收藏分析</small></span><ArrowRight size={13} /></button>)}</div> : <div className="empty-state compact-empty"><span className="empty-icon"><FileChartColumn size={18} /></span><strong>这里会收纳你的重要发现</strong><p>在问数结果中收藏分析，或整理为报表。</p></div>}
      </section>
    </div>
    {dashboard?.conversion_hidden_reason && <p className="conversion-hidden-note">转化率未显示：{dashboard.conversion_hidden_reason}</p>}
    <div className="foundation-note"><span className="foundation-icon"><Sparkles size={16} /></span><div><strong>经营概览使用{selectedSourceName}</strong><p>工作台、问数和仪表盘使用已验收的只读 PostgreSQL 数据源。</p></div><Link to="/dashboard">查看经营趋势 <ArrowRight size={14} /></Link></div>
  </div>
}

function HelpPage({ onReopenGuide }: { onReopenGuide: () => void }) {
  const topics = [
    { icon: Sparkles, title: '演示模式', text: '登录页的一键体验会进入独立演示会话。演示数据是模拟数据，不会读取或混入个人账户上传的数据。' },
    { icon: Database, title: '查看数据与语义', text: '进入“数据与语义”查看数据库连接、表字段、已确认指标和维度。工作台、智能问数和仪表盘都可选择已验收的数据源。' },
    { icon: MessageCircle, title: '提问与追问', text: '可询问指标、时间变化、分组贡献和趋势。遇到指标口径不清或字段缺失，系统会澄清或说明不可回答。' },
    { icon: Layers3, title: '指标口径', text: '净销售额按已确认映射；订单按唯一订单编号去重并排除可识别的取消/作废订单；客单价为净销售额除以有效订单数。利润优先使用利润字段，否则仅在收入、成本费用齐备时计算。' },
    { icon: BarChart3, title: '仪表盘筛选与下钻', text: '默认最近 30 天，可选全部时间或自定义区间。区域、渠道、品类等筛选仅在字段存在并已确认时显示；点击分组可设为筛选，再应用更新整体结果。' },
    { icon: Heart, title: '记录与收藏', text: '对话自动保存到分析记录，可搜索、重新打开和删除；已完成的分析可单独收藏。' },
    { icon: FileChartColumn, title: '生成与导出报表', text: '在已完成的问数结果中选择“整理为报表”，预览标题、摘要、指标、分组结果和口径。支持 Excel、SVG 图片下载，以及打印/另存为 PDF。' },
    { icon: CircleHelp, title: '常见问题', text: '指标是否可用取决于数据与语义页显示的数据库能力；筛选结果为空时，检查时间和筛选条件；模型解读失败时，服务端计算结果仍以指标卡和表格为准，可检查模型配置后重试。' },
    { icon: ShieldCheck, title: '数据保留与删除', text: '上传数据、分析记录和报表保留至你主动删除。删除数据集时可选择保留历史内容，或同时删除关联分析和报表。' },
  ]
  return <div className="help-page">
    <div className="page-heading-row"><div><span className="eyebrow">HELP & GETTING STARTED</span><h1>帮助与使用指南</h1><p>从演示体验开始，逐步了解如何准备数据、提出问题和保存分析。</p></div></div>
    <div className="help-banner card-surface"><span className="help-banner-mark"><BookOpenText size={21} /></span><div><strong>几分钟了解 ChatBI</strong><p>先在“数据与语义”查看数据库连接、表结构和指标口径，再进入智能问数提出问题。</p></div><Link to="/datasets" className="button button-soft">打开数据与语义 <ArrowRight size={14} /></Link><button className="button button-soft" onClick={onReopenGuide}>重新打开新手引导</button></div>
    <div className="help-topic-grid">{topics.map(({ icon: Icon, title, text }) => <article className="help-topic card-surface" key={title}><span className="topic-icon"><Icon size={17} /></span><h2>{title}</h2><p>{text}</p></article>)}</div>
    <div className="help-retention card-surface"><div className="retention-icon"><ShieldCheck size={17} /></div><div><strong>你的数据由你掌控</strong><p>分析记录和报表快照不会自动过期。旧版本上传文件已从当前产品移除，历史快照仍可查看或导出。</p></div></div>
    <div className="help-footer"><span>报表支持 Excel、SVG 图片下载，也可打印或另存为 PDF。历史分析快照不会自动过期；文件数据源已从当前产品移除。</span><Link to="/datasets">查看数据与语义 <ArrowRight size={13} /></Link></div>
  </div>
}

const onboardingSteps = [
  { title: '选择问数数据源', text: '工作台、智能问数和仪表盘都可以选择要查询的只读 PostgreSQL 数据源。可用数据源及建议问题会根据已确认的指标和维度更新；历史文件不会混入数据库查询。', path: '/', selector: '[data-tour="dataset-context"]' },
  { title: '检查数据与语义', text: '在数据与语义查看数据库连接状态、表字段和指标口径。完成字段确认与只读验收的数据源，才会开放给问数和经营分析使用。', path: '/datasets', selector: '[data-tour="database-source"]' },
  { title: '从问题开始分析', text: '在这里输入经营问题，也可以点击示例问题。系统会用服务端实际计算结果回答；口径不明确时会先向你确认。', path: '/', selector: '[data-tour="home-question"]' },
  { title: '查看分析结果', text: '提问后在对话区查看结论、指标、图表和明细。结果会自动保存，也可以追问或收藏。', path: '/ask', selector: '[data-tour="ask-main"]' },
  { title: '整理并导出报表', text: '把已完成的分析整理成报表，在这里预览后导出 Excel、图片或 PDF。', path: '/library?tab=reports', selector: '[data-tour="library-content"]' },
]

function OnboardingGuide({ step, setStep, onClose, navigate }: { step: number; setStep: (value: number) => void; onClose: () => void; navigate: (path: string) => void }) {
  const current = onboardingSteps[step]
  const [spotlight, setSpotlight] = useState<DOMRect | null>(null)
  const [mobile, setMobile] = useState(window.innerWidth <= 767)

  useEffect(() => {
    navigate(current.path)
    let frame = 0
    const locate = (scrollToTarget = false) => {
      const target = document.querySelector<HTMLElement>(current.selector)
      if (!target) { setSpotlight(null); return }
      if (scrollToTarget) target.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' })
      frame = window.requestAnimationFrame(() => setSpotlight(target.getBoundingClientRect()))
    }
    const timer = window.setTimeout(() => locate(true), 120)
    const resize = () => { setMobile(window.innerWidth <= 767); locate() }
    const updateSpotlight = () => locate()
    window.addEventListener('resize', resize)
    window.addEventListener('scroll', updateSpotlight, true)
    return () => { window.clearTimeout(timer); window.cancelAnimationFrame(frame); window.removeEventListener('resize', resize); window.removeEventListener('scroll', updateSpotlight, true) }
  }, [current, navigate])

  const advance = (next: number) => {
    if (next < 0 || next >= onboardingSteps.length) { onClose(); return }
    setStep(next)
  }
  const style = spotlight ? { top: Math.max(6, spotlight.top - 6), left: Math.max(6, spotlight.left - 6), width: Math.min(window.innerWidth - 12, spotlight.width + 12), height: Math.min(window.innerHeight - 12, spotlight.height + 12) } : undefined
  const popoverStyle = mobile ? undefined : spotlight ? {
    left: Math.min(Math.max(16, spotlight.left + spotlight.width / 2 - 170), window.innerWidth - 356),
    top: spotlight.top > 230 ? Math.max(16, spotlight.top - 174) : Math.min(window.innerHeight - 168, spotlight.bottom + 16),
  } : undefined
  return <div className={`guide-tour ${mobile ? 'guide-tour-mobile' : ''}`} role="presentation">
    {spotlight && <div className="guide-spotlight" style={style} aria-hidden="true" />}
    <section className={`guide-popover card-surface ${spotlight ? '' : 'guide-popover-centered'}`} style={popoverStyle} role="dialog" aria-modal="false" aria-labelledby="guide-title">
      <button className="icon-button guide-close" aria-label="关闭新手引导" onClick={onClose}><X size={17} /></button>
      <span className="eyebrow">CHATBI QUICK START · {step + 1} / {onboardingSteps.length}</span>
      <div className="guide-progress">{onboardingSteps.map((_, index) => <i key={index} className={index <= step ? 'active' : ''} />)}</div>
      <h2 id="guide-title">{current.title}</h2><p>{current.text}</p>
      <div className="guide-controls"><button className="text-link" onClick={onClose}>跳过引导</button><div><button className="button button-soft" disabled={step === 0} onClick={() => advance(step - 1)}>上一步</button>{step < onboardingSteps.length - 1 ? <button className="button button-primary" onClick={() => advance(step + 1)}>下一步 <ArrowRight size={14} /></button> : <button className="button button-primary" onClick={onClose}>完成</button>}</div></div>
    </section>
  </div>
}
