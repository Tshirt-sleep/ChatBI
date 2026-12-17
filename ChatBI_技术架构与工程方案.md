# ChatBI 技术架构与工程方案

> 阶段：技术架构与工程方案（阶段 2）  
> 产品需求基准：《ChatBI_产品需求与建站Prompt.md》  
> 方案日期：2026-12-10  
> 状态：产品方已接受 Render 低成本生产候选、分析/报表快照删除语义和数据库备份窗口；文件备份保留期在上线前确定  
> 本阶段只检查和规划，不创建应用代码、不初始化云服务、不产生费用。

## 当前实现补充（截至 2026-12-17）

本文主体记录初始架构方案；以下为后续代码状态更新，较早章节中与此处冲突的描述仅保留为方案历史。初始版本曾通过 PyArrow 读取 Parquet 并在 Python 中计算，现已将自然语言问数、工作台经营指标和预设仪表盘迁至独立 PostgreSQL 电商演示库。`DATABASE_URL` 仍只连接 ChatBI 应用数据库。

### 当前数据库问数链路

- 用户可在新会话中选择内置“电商 SQL 演示库”或已完成语义确认与验收的个人 PostgreSQL 数据源；演示库使用 `DEMO_BUSINESS_DATABASE_URL`，个人连接凭据加密保存在应用数据库。历史文件数据不参与当前问数。
- DeepSeek 先生成结构化意图计划并经 Pydantic 校验，再接收固定语义目录、已确认业务口径、授权视图及参数要求，生成摘要 SQL 与分组 SQL。
- `backend/app/sql_query_service.py` 使用 SQLGlot 检查 SQL，只允许单条 SELECT 查询 `ecommerce_demo` schema 的白名单语义视图和允许列；使用绑定参数、只读事务、5 秒语句超时、500 行结果上限。候选 SQL 执行后与服务端编译的确定性 SQL 结果核对；匹配后将核对后的结果交给现有页面和结果解读器。模型失败、无效 SQL 或结果不匹配时回退到确定性 SQL，并标注限制。
- 问数会话快照存储数据源 ID、业务语义版本、指标/维度和匹配术语；旧文件对话可读，但不能切换为数据库上下文继续追问。
- 首页、仪表盘使用同一演示库，默认最近 30 天，并提供全量/自定义日期和区域、渠道、品类筛选。数据库 schema 未提供可可靠计算的访客转化口径，故不展示转化率。
- CSV/XLSX 上传、文件数据集管理页面/API 和 Parquet/Python 问数路径已从当前应用入口移除。仓库内置旧 CSV/Parquet 演示资产及其生成脚本已清理。旧应用数据库表和历史对话/报表快照保留，避免破坏已有记录；部署持久化卷中的历史用户文件需管理员按数据保留政策单独盘点。
- 上述“尚无用户数据库连接器”是 2026-12-14 的历史状态，已由下方用户自助 PostgreSQL 数据源框架更新；部署实例的真实连通性以站内连接状态和问数验收为准。

### 用户自助 PostgreSQL 数据源框架（2026-12-16）

- 应用数据库 `DATABASE_URL` 与用户业务库连接分开。`managed_postgres_sources` 按 `owner_user_id` 隔离用户连接，保存加密连接串、批准的单个 schema/view 和确认后的语义 profile；加密密钥由服务端 `DATA_SOURCE_ENCRYPTION_SECRET` 提供。迁移 `0008_user_owned_postgres_sources` 为连接记录增加所有者，旧记录按原创建者归属。
- 登录用户可添加最多 3 个自己的 PostgreSQL 连接；演示身份不能添加。连接测试和元数据读取限制为单个 schema，问数仅允许该账户批准的一张只读语义视图。生产环境限制连接主机解析到公网地址、端口为 5432；部署仍应配置网络出口白名单/防火墙，避免应用被用作内网探测代理。
- 用户确认字段、视图粒度和指标口径后进入待验收状态。用户需核验真实只读权限、独立 SQL 结果和账户隔离；服务端再执行只读聚合探测。问数和仪表盘按数据源 ID 检查所有权，Conversation 绑定来源 ID 与语义版本，追问不能切换数据源。仍使用 SQLGlot、只读事务、绑定参数、超时、行数限制和候选 SQL 与确定性 SQL 结果核对。
- 真实业务库尚未提供，因此外部连接、真实只读角色、查询对照和多账户实库隔离仍未验证。接入框架可供登录用户配置，但不代表真实库问数已经通过验收。

### LangGraph 工作流增量（渐进启用）

- `ASK_WORKFLOW_ENGINE=legacy|langgraph` 控制问数编排，默认 `legacy`，保留原 ask 实现作为回滚路径。LangGraph 只负责显式流程编排，不替换模型 HTTP 调用、QueryPlan、语义目录或 SQL 服务。
- 新图节点：`load_context`、`plan_question`、`validate_plan`、`clarify`、`refuse`、`compile_baseline_sql`、`generate_candidate_sql`、`validate_candidate_sql`、`execute_candidate_sql`、`execute_reference_sql`、`verify_candidate_results`、`assemble_results`、`explain_result`、`persist_turn`。候选 SQL 最多尝试 2 次；数据库/执行错误不循环重试，模型不可用或 SQL 不通过时使用确定性编译器；不一致时丢弃候选结果。
- 共享状态为 `AskWorkflowState`（问题、会话 ID、上下文、计划、结果、答案、错误、澄清和轨迹）；节点失败通过错误代码进入保存分支。轨迹写入现有 `QueryTurn.context_snapshot.workflow.trace`，不新增应用表或 checkpoint 服务。轨迹过滤到节点元信息，不含凭据和原始行。
- 澄清需指定原轮次 ID，由服务端校验该轮次属于当前会话、是最新待处理澄清且未超过 30 分钟；回答、取消和新问题打断分别持久化状态。此校验仍受现有用户/演示会话隔离查询约束。
- 旧产品需求中“上传 CSV/XLSX 并问数”属于历史范围，已由 PostgreSQL 问数实现取代。当前页面/API 不提供文件上传、文件管理或文件问数；应用数据库保留旧表仅为历史兼容，不参与当前数据源选择。
- 当前状态：源码已新增 LangGraph 编排及配置，但默认仍为 legacy。见 README 的验证记录；只有实际运行的测试/数据库验证才算通过，切换默认前应继续对照验收。

### 问数安全审查补充（2026-12-16）

- SQL 演示库的计划校验以 `SQL_DEMO_PROFILE` 为来源限制可用指标和维度；通用语义词条不授予当前数据源查询权限。
- 候选 SQL 只接受一个授权语义视图上的简单 SELECT；CTE、嵌套查询、JOIN、集合运算和视图别名一律拒绝，以避免未完整验证的 AST 标识符作用域。
- 候选与基准结果比较忽略行顺序及等价数值类型表示，但检查列集合、每个维度/指标值和完整行集合；任一结果截断即视为不一致。页面数值仍取确定性基准结果。
- SQL 查询成功后，解释器的模型/传输/格式失败只导致文字解读降级，不覆盖结果快照；API 返回 `interpretation_warning`，解释限制也随轮次保存。
- 以上规则需以自动化测试及本地数据库权限验证为证据；仅通过源码检查不能证明运行时数据库权限或服务状态。

### 账户级语义展示配置（2026-12-17）

- `user_semantic_overrides` 保存账户或演示会话对当前数据源的展示名、双语说明及补充指标/维度别名；通过 `scope_key + source_id` 隔离。演示模式绑定当前演示会话，登录模式绑定当前用户，不能修改或读取他人的覆盖配置。内置别名不被覆盖；自定义别名冲突时沿用澄清流程。
- 表和字段物理标识、schema、类型、键关系、指标公式、维度字段绑定、可用能力和 SQL 白名单均来自服务端数据源 profile，不能经此配置更改。只允许调整 UI/规划使用的名称、说明和别名；别名进入现有语义检索并保留碰撞澄清。
- 语义版本随问数快照保存；覆盖版本变化后，旧对话拒绝继续查询，提示新建对话。迁移 `0009_user_semantic_overrides` 增加配置表，服务启动通过 Alembic 升级。
- 演示业务库的订单/商品/退款等模拟行数据继续使用全局只读库，不提供普通用户写入。个性化只影响本人/当前演示会话的语义解释与展示。

当前工作区已包含完整前后端代码、应用与演示数据库脚本、环境配置及部署草案；下方“项目检查结果”和原始分层方案是项目早期记录，不代表当前代码状态。

本地 Compose 的业务库使用 `demo-business` profile、独立 5433 映射端口及独立 volume；初始化走 `backend/demo_business/schema.sql` 与 `backend/scripts/init_demo_business.py`，不走应用数据库 Alembic。部署蓝图不自动创建额外业务库或产生资源费用，须部署方明确配置后状态才会显示已连接。

## 1. 项目检查结果

当前工作区包含：

- 产品需求文档和分阶段 Prompt 文档。
- 一份约 2.6 MB 的 CSV 文件。
- 没有前端或后端代码、依赖清单、数据库 schema/迁移、部署配置、运行说明或可复用 UI 组件/设计系统。

本阶段仅确认上述文件类型与项目结构；没有检查 CSV 的列和业务内容。后续数据导入阶段再验证该文件能否作为演示数据。

因此目前没有既定技术栈需要沿用。建议采用 TypeScript 前端 + Python API + PostgreSQL + DuckDB 的组合，以复用 Python 的表格解析和分析生态，同时把 LLM 限制在“计划和解释”，由服务端实际查询数据。

## 2. 建议技术选型

| 层 | 建议 | 用途与理由 |
|---|---|---|
| Web 前端 | React + TypeScript + Vite | SPA 工作台适合登录后的分析应用；独立前端构建，API 边界清晰。 |
| UI 样式 | Tailwind CSS + 自定义设计 tokens；少量可访问性基础组件 | 当前无既有组件库；便于准确实现紫灰主题、响应式导航和轻量组件，不绑定重型后台模板。 |
| 图表 | Apache ECharts | 支持趋势、对比、结构图和下钻，适合 BI 交互；通过统一封装约束色板、单位、tooltip 和移动端行为。 |
| API 服务 | Python + FastAPI | 适合 CSV/XLSX 解析、数据校验和分析服务；API schema 可自动生成，便于前端联调。 |
| 业务数据库 | PostgreSQL + SQLAlchemy 2 + Alembic | 保存账户、数据集元信息、字段映射、对话、结果快照、收藏和报表；成熟且易迁移。 |
| 文件解析 | `charset-normalizer`（编码检测）、`openpyxl`（XLSX 工作表）、`pyarrow`（Parquet 转换） | 支持识别 CSV 常见编码、预览 XLSX 工作表，并将导入后的分析数据规范化存储。版本在阶段 3 按兼容性和安全更新情况锁定。 |
| 分析引擎 | DuckDB 查询每个数据集转换后的 Parquet 文件 | 适合单用户、单次分析一个上传文件的首版分析；不会把用户问题直接变成可执行 SQL。利用参数化查询和后端生成的内部字段标识。 |
| 模型调用 | 服务端模型适配层，DeepSeek 作为可配置供应商 | 服务端保管 endpoint、model、API key 和调用参数；模型型号不写死，以官方接口和当前可用型号为准。 |
| 生产文件存储 | 首选 Render 持久化磁盘的存储适配层；后续可切换 S3 兼容对象存储 | 首版应用单实例可用；把文件读写封装为接口，后续迁移到对象存储时无需改业务流程。 |
| 本地开发 | Docker Compose：FastAPI、PostgreSQL；文件写入本地 `data/` 忽略目录 | 本地可重复启动，用户上传文件和密钥不进入 Git。DuckDB 读取本地规范化文件。 |

这套方案是建议，不是采购或平台授权。若产品方希望全部使用 JavaScript/TypeScript，需在架构确认前讨论；当前建议保留 Python 后端，因为表格导入和分析能力是产品主路径。

## 3. 系统组成与数据流

```mermaid
flowchart LR
  U[浏览器：React / TypeScript] -->|HTTPS / JSON / 上传| API[FastAPI 服务]
  API --> AUTH[认证与权限检查]
  API --> PG[(PostgreSQL：账户、映射、对话、报表元数据)]
  API --> FS[(私有持久化文件存储：原文件 + Parquet)]
  API --> PARSE[CSV / XLSX 导入与校验]
  PARSE --> FS
  API --> PLAN[查询规划器：DeepSeek 可配置]
  PLAN --> VALIDATE[结构化计划校验与策略检查]
  VALIDATE --> DUCK[DuckDB：查询当前数据集 Parquet]
  DUCK --> RESULT[事实结果 + 口径元数据]
  RESULT --> COMPOSE[结果解释器：DeepSeek 可配置]
  COMPOSE --> API
  API --> PG
  API --> U
```

### 问数服务端执行链

1. 浏览器发送问题、会话 ID、当前数据集 ID 和用户当前选择的时间/筛选条件。
2. API 从认证会话取得真实 user ID；不信任请求体中的 user ID 或 dataset owner。
3. 服务端读取当前数据集已确认的字段映射、指标口径和允许的维度；不会把完整原始行数据发给模型。
4. 查询规划器只返回符合 JSON Schema 的结构化意图：指标、时间范围、比较方式、筛选、分组、排序/限制、明细请求或澄清状态。
5. 后端校验数据集归属、指标映射、日期/订单规则、字段 ID、操作范围、结果行数和计算限制；拒绝未知字段、跨数据集、任意 SQL/代码或越权访问。
6. 服务端把内部字段 ID 映射成安全标识，通过参数化查询构造器执行 DuckDB 查询。来自用户文件的列名不直接拼进 SQL。
7. 查询结果（聚合值、比较值、趋势点、贡献分组、样本范围）由服务端确定。图表配置来自实际结果。
8. 只有用户明确请求明细时，后端在权限和行数限制内把所需明细返回浏览器；原始明细不进入结果解释器上下文。
9. 结果解释器仅接收已计算的结果和口径元数据，输出解释与后续追问。回答数值必须能对应到结果，不得补造数据或把相关性说成因果。
10. 将用户问题、查询计划、口径和筛选、结果快照、回答保存到 PostgreSQL，供历史重访和报表使用。

演示模式使用独立只读演示数据与演示身份/会话标记，不将演示数据挂到真实用户的 dataset owner 下。演示数据可以查询和生成演示报告，但演示会话不得访问用户上传文件。

## 4. 数据模型草案

### 4.1 关系概览

```text
User 1 ── N Session
User 1 ── N Dataset
Dataset 1 ── N DatasetAsset（原始文件、选定工作表、规范化文件）
Dataset 1 ── N DatasetField
Dataset 1 ── N DatasetMetricMapping
User 1 ── N Conversation 1 ── N Message
Conversation 1 ── N QueryRun
User 1 ── N Favorite（指向消息或报表）
User 1 ── N Report ── N ReportSource（引用对话/分析结果快照）
```

### 4.2 核心表/对象

- **users**：UUID、规范化 email（唯一索引）、密码哈希、账户状态、创建/更新时间。
- **sessions**：不可预测的会话 token 哈希、user_id 或明确的 demo session 类型、过期时间、撤销时间。Cookie 只向浏览器发不可读的 HttpOnly 会话凭据。
- **datasets**：UUID、owner_user_id（演示数据使用独立 demo 标识，不属于真实用户）、名称、来源/模式、状态、当前选中工作表、行数、日期范围、上传时间、更新时间、删除状态。
- **dataset_assets**：dataset_id、资产类型（原文件/规范化 Parquet）、服务端生成的 storage key、大小、校验和、格式、选定 sheet 名称；不得用原始文件名作为路径。
- **dataset_fields**：dataset_id、内部稳定 field_id、原始字段名、识别类型、质量摘要、样例值、去重基数（高基数时封顶并标明，仅用于匹配解释，不代表精确值）。
- **metric_definitions**：平台标准指标 ID、定义版本、公式说明、所需字段和类型、单位（人民币金额或数量）。
- **dataset_metric_mappings**：dataset_id、metric_id、映射 field_id、确认状态、用户确认时间、候选字段、评分证据、冲突/质量提示。未经用户确认的歧义映射不可用于分析。
- **user_metric_aliases**：owner_user_id、metric_key、原始别名、规范化别名、可选来源数据集；用户确认过的字段名及手工补充别名按该账户隔离，供其后续上传复用。
- **conversations / messages**：owner、dataset_id 快照、标题、用户问题、回答、顺序、时间戳、演示/个人模式。
- **query_runs**：消息/会话引用、plan JSON、schema 版本、筛选与时间范围、口径版本、查询摘要、result snapshot、状态和错误代码。不要长期保存不必要的完整原始明细。
- **favorites**：user_id、对象类型与对象 ID、创建时间。
- **reports / report_sources**：owner、标题、摘要、输出类型/存储 key、来源分析快照、生成时间、状态。

### 4.3 删除语义建议

- **仅删除数据集、保留分析与报表**：删除原文件、规范化 Parquet、字段映射和数据集元数据；保留已保存的文字回答、查询范围、汇总结果/图表快照及报表文件。保留内容标记“来源数据集已删除”，不能重新运行查询；原始明细行不作为历史快照长期保留。
- **同时删除关联分析与报表**：在同一确认流程中删除数据集资产、字段映射、关联会话/查询快照/收藏和报表文件及元数据。
- 文件删除应幂等；数据库事务与文件删除通过可重试的清理任务协调，避免一边成功、一边失败导致状态不明。
- **备份残留待产品确认**：数据库和文件的灾难恢复备份可能在配置的备份保留窗口内暂存已删除数据。需要在帮助/隐私说明中告知备份的清除周期，并选择满足恢复能力和用户预期的窗口；不能声称所有备份即时物理清除。

## 5. API / 服务边界

以下是早期建议的逻辑边界和示例路径，仅作为方案历史保留；当前 CSV/XLSX 导入与 `/api/datasets` 路由已移除，不能据此认为这些示例接口仍存在。

| 模块 | 示例接口 | 责任 |
|---|---|---|
| 认证 | `POST /api/auth/register`、`POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/me` | 邮箱密码、可配置注册策略、会话创建/撤销；不实现忘记密码或邮箱验证。 |
| 首页/仪表盘 | `GET /api/overview`、`POST /api/analytics/execute` | 使用已确认指标服务和数据集上下文计算指标、筛选、趋势与下钻。 |
| 对话问数 | `POST /api/conversations`、`POST /api/conversations/{id}/turns` | 创建对话、规划器调用、计划校验、查询执行、结果解释、自动保存。 |
| 历史/收藏 | `GET /api/conversations`、`GET /api/conversations/{id}`、`POST/DELETE /api/favorites` | 搜索、重访、收藏，按 owner 查询。 |
| 报表/导出 | `POST /api/reports`、`GET /api/reports/{id}`、`POST /api/reports/{id}/export` | 从分析快照整理报表、预览并导出 PDF/Excel/图片。 |
| 帮助/配置 | `GET /api/app-config`、静态帮助内容或只读接口 | 返回是否允许注册、模型可用性和帮助内容，不返回秘密值。 |

应用程序级服务模块建议包括 `AuthService`、`ImportService`、`DatasetService`、`MetricService`、`QueryPlanner`、`QueryValidator`、`DuckDBAnalyticsService`、`AnswerComposer`、`ConversationService`、`ReportService`、`StorageBackend`。

## 6. 文件处理与存储

### 导入流程

1. 服务端校验扩展名、MIME/实际文件签名、大小、压缩体积和用户权限；拒绝 XLS、宏执行和不受支持的内容。
2. CSV 使用常见编码检测（如 UTF-8、UTF-8 BOM、GB18030），展示识别结果；置信度不足时提供预览和手动选择/重新上传，而不是乱码导入。
3. XLSX 检查压缩包展开大小，列出工作表并限制单工作表预览范围；用户选择一个工作表后再解析。
4. 解析字段、类型、空值、重复和日期/金额候选；指标映射集中确认后，把数据规范化成带内部字段 ID 的 Parquet 文件。
5. 原文件与 Parquet 资产存放在私有路径或私有 bucket；数据库仅存元数据和随机 storage key。读取前检查用户 owner 和 dataset 状态。

### 文件上限

首版根据现有约 2.6 MB、10,000 行、32 列演示 CSV 做本地导入基准：解析约 0.35 秒（缓存优化后，开发机结果，不代表生产实例性能）。首版采用可配置的保守限制并在数据源页面公示：单文件 10 MiB、100,000 行、100 列；XLSX 展开体积 64 MiB、最多 25 个工作表；单元格文本 10,000 字符；解析预算 60 秒。仍需在生产目标实例上复测内存和导入耗时；超限时拒绝导入并说明缩小/拆分建议。

### 存储边界

- 本地开发：使用 `.gitignore` 覆盖的本地目录，开发者可清理测试上传。
- Render 首版生产候选：挂载持久化磁盘；应用使用随机对象 key，避免依赖容器临时文件系统。单实例限制需写入扩展说明。
- 若文件量、并发或多实例需求增大，迁移到 R2/S3 兼容对象存储；通过 `StorageBackend` 封装实现迁移。
- 备份策略应覆盖 PostgreSQL 与用户文件；恢复演练需能把 metadata 和文件引用恢复到一致状态。

## 7. 安全、隐私与模型边界

- **密码**：Argon2id 等现代密码哈希；禁止明文或可逆加密密码。
- **会话**：服务端会话或安全短期 token；浏览器凭据放 HttpOnly、Secure（生产）、SameSite Cookie；对写操作防 CSRF；登录/注册限速。
- **数据隔离**：所有用户资源查询都由服务端注入 owner 条件；使用统一授权函数和负向验证。随机 UUID 不等于授权。
- **文件安全**：随机文件名、路径规范化、签名/类型校验、压缩炸弹防护、大小/行数限制、非公开存储；不执行表格公式、宏或用户文件内代码。
- **模型秘密**：DeepSeek key、数据库密码仅存在部署平台 secrets/后端环境变量；接口不回显 key，日志过滤 Authorization 和文件内容。
- **传给 DeepSeek 的数据**：查询规划阶段只发送问题、标准指标描述、字段元信息和允许的 schema；结果解释阶段发送必要聚合结果与口径。默认不发送完整原始记录/明细行。发送范围在帮助/隐私说明中告知用户。
- **提示注入**：列名、单元格内容和用户文本均视为不可信输入；不允许表格内容覆盖系统提示或扩大工具权限。
- **费用控制**：模型请求限制输出 token、频率、超时和重试；应用可按会话/用户设置请求额度和费用提示。模型 API 按实际 token 用量计费，具体价格会变化，启用真实问数前需由产品方提供并授权 API 账号/密钥/预算。

## 8. 部署方案与成本

价格与额度核对日期：**2026-12-10**。托管方案的额度和价格会变更，正式部署前需再查官方页面。

### 8.1 推荐的低成本生产候选：Render 单体服务 + PostgreSQL + 持久化磁盘

- 将 Vite 构建的前端静态文件由 FastAPI 同源提供；一个 Python Web Service 承担 API、认证和分析流程，避免首版拆多个应用服务。
- PostgreSQL 使用 Render managed Postgres；上传原文件和 Parquet 放在该 Web Service 的持久化磁盘。
- 使用 Render 提供的 `onrender.com` 子域名和 TLS；不要求购买自定义域名。
- Render 当前 Web Service 入门付费规格显示约 **US$7/月**（0.5 CPU、512 MB）；Postgres 最小付费规格约 **US$6/月**（0.1 CPU、256 MB）；持久化磁盘约 **US$0.25/GB/月**。因此最低组合约 **US$13/月起，另加磁盘容量、数据库存储/流量超额和 DeepSeek API 用量**。实例规格很小，必须先用目标 CSV/XLSX 做性能验证；若内存/解析延迟不足，需升配并重新核价。参考 [Render 当前价格](https://render.com/pricing) 与 [Render 计算规格](https://render.com/docs/compute-plans)。
- 该方案对 Python 表格解析和 DuckDB 运行环境直接，运维组件较少；缺点是业务依赖 Render，单实例磁盘不适合水平扩展。用存储接口和标准 PostgreSQL 降低迁移成本。
- **迁移成本评估：低到中等**。应用为容器化 Python 服务、数据库为标准 PostgreSQL、文件存储通过接口封装，迁移时通常需导出/导入数据库、复制文件、改 secrets/部署流水线并验证域名；若未来需要多实例，还需把单机持久盘迁到对象存储并处理共享文件问题，会增加一次性工程工作。
- Render 免费 Web Service 可用于演示/预览，但会在空闲后休眠、仅 512 MB，Free Postgres 只有 1 GB 且 30 天后过期、免费实例不支持持久化磁盘；不适合作为承载长期用户数据和稳定生产体验的正式配置。详见 [Render 免费部署限制](https://render.com/docs/free) 与 [免费服务说明](https://render.com/hosting/docker)。
- Render Hobby Workspace 下付费 Postgres 的 PITR 窗口为 3 天，Pro 或更高为 7 天；手动导出的逻辑备份保留 7 天。免费数据库没有平台恢复能力。文件持久盘不等于独立备份，生产还需另定文件备份方案。详见 [Render Postgres 备份说明](https://render.com/docs/postgresql-backups)。

### 8.2 免费演示备选：Render Free + Neon Free + Cloudflare R2 Free

- 可用于教师评审或低流量原型演示，不作为对用户承诺稳定生产服务的方案。
- Render Free 应用会休眠且本地文件系统不持久；文件需放在 R2；业务数据放在 Neon PostgreSQL。
- Neon 官方当前 Free 额度为每项目 100 CU-hours/月、1 GB 存储、5 GB egress；超过后需升级/按用量付费。见 [Neon 官方价格](https://neon.com/pricing)。
- R2 Standard 当前免费额度为 10 GB-month、每月 100 万 Class A 和 1000 万 Class B 操作、无 egress 费用；超额存储/操作收费。见 [Cloudflare R2 官方价格](https://developers.cloudflare.com/r2/pricing/)。
- 免费方案需配置 Render、Neon、Cloudflare 三个账户和凭据，增加故障定位及迁移复杂度；Neon 免费额度和 Render 休眠也会影响响应速度/容量。教师演示可用，真实公开注册并长期保留用户文件前应切换到持久化生产配置。

### 8.3 不建议把 Vercel Hobby 作为正式方案

Vercel Hobby 当前为免费，但其条款限定个人非商业用途；正式 ChatBI 若用于业务/商业服务，需 Pro。官方页面当前列示 Pro 为 US$20/月并含 US$20 使用额度，外加独立数据库/API 和适用税费。由此不比上述 Render 单体方案简单或便宜。参考 [Vercel 价格](https://vercel.com/pricing) 和 [Hobby 计划用途](https://vercel.com/docs/plans/hobby)。

### 8.4 DeepSeek API 成本

DeepSeek 按模型输入/输出 token 用量收费，具体型号和价格会变；本方案不固定型号或预算。实施时查看 [DeepSeek 官方模型与价格](https://api-docs.deepseek.com/quick_start/pricing/)，再根据规划器+解释器的双阶段调用估算单次问数成本，设置最大 token、调用频率和应用侧限额。真实调用需 DeepSeek 账号、API key 和有额度的账户；是否允许产生 API 费用需产品方确认。

## 9. 风险、外部配置与待确认项

### 需要外部账户/配置

- Render 账号；若采用生产候选，需要付款方式或账单权限。
- PostgreSQL 与持久化磁盘资源及生产 secrets 配置权限。
- DeepSeek 账号、API key 和用量预算；型号以后通过环境变量选择。
- 若采用免费演示备选，另需 Neon 与 Cloudflare R2 账号和访问凭据。
- Git 仓库/CI 部署连接（若采用 Git 自动部署）。

### 主要风险和缓解

| 风险 | 缓解 |
|---|---|
| 免费服务休眠、短期限数据库、无磁盘 | 免费仅作演示；正式保留用户数据使用持久化存储和数据库。 |
| 上传规模未定导致内存/磁盘超限 | 通过目标部署实例基准测试后设置并公开限制，超限先拒绝，不静默截断。 |
| 删除数据集但保留报表的历史语义不清 | 将报表/分析存为不可重算的内容快照；产品确认明细保留范围和备份清理时间。 |
| DuckDB/本地磁盘单实例扩展受限 | 第一版固定单实例；存储接口与 query service 隔离，未来迁移对象存储或独立分析 worker。 |
| DeepSeek 价格、型号和可用性变化 | 模型配置化、可换供应商、短超时、错误反馈、限额和官方价格复核。 |
| 分析规划器被文件内容提示注入 | 表格内容不作为系统指令；结构化 schema、服务器字段 allowlist 和查询器硬校验。 |

### 已确认的部署与数据删除决定

1. **部署成本**：产品方接受 Render 低成本生产候选，约 US$13/月起，另有存储/流量和 DeepSeek API 用量；实际创建资源前仍按部署时价格核对。首版免费子域名。DeepSeek token/API 预算上限仍需在配置真实 API 前确定。
2. **保留历史分析与报表时的数据范围**：删除数据集时删除原始文件和规范化行数据，只保留回答、指标汇总、图表和报表快照；快照不可重跑，明细原始行不保留。
3. **备份删除周期**：接受 Render 数据库当前的 3 天 PITR / 7 天逻辑导出窗口。文件备份独立设计，具体保留期在上线前明确，并在帮助/隐私说明中告知。

产品方已接受以上方案。实际部署前仍需准备 Render 账号/账单权限和 DeepSeek API 配置；这些外部账号与预算不在本地阶段 3 实现时创建或计费。

## 10. 分阶段实施顺序与验收条件

| 阶段 | 实施内容 | 验收条件 |
|---|---|---|
| 3 应用骨架、认证与演示 | 路由/布局、认证会话、可配置注册策略、演示隔离、基础迁移 | 注册/登录/退出与一键体验可走通；密钥不在客户端；首版无忘记密码/邮箱验证流程。 |
| 4 文件数据源与数据集管理 | CSV/XLSX 导入、编码/工作表、预览、质量提示、集中映射、存储和删除 | 两种格式可导入；选 sheet 与字段映射可确认/再编辑；owner 隔离成立；两种删除选项按语义执行。 |
| 5 智能问数与分析 | planner/composer prompts、JSON Schema、校验、DuckDB 查询、图表/明细、自动保存 | 查询只使用当前单数据集；歧义会追问；非法计划拒绝；答案数值可追溯；连续对话、失败路径、密钥保护有效。 |
| 6 仪表盘、记录、报表与帮助 | 首页指标、默认 30 天、筛选/下钻、历史、报表/导出、引导/帮助 | 指标按已确认口径；无日期不伪造趋势；PDF/Excel/图片输出可打开；删除说明和数据保留文案齐全；响应式走查完成。 |
| 7 集成验收与修复 | 端到端路径、安全/隔离、构建和主要错误状态 | 形成通过/失败/未验证清单；关键缺陷修复并复验；说明上线阻塞项。 |
| 8 部署上线交接 | 按确认的托管配置部署、迁移、secrets、备份、健康检查、线上验证 | 有真实公开 URL；关键线上流程和移动端核验成功；交付部署/备份/回滚说明。没有 URL 或验证不得称已上线。 |

### 后续扩展记录：个人自定义数据看板（非当前实现范围）

用户提供的参考图包含看板列表/创建流程，以及包含图表组件和数据字段配置的看板编辑器。该能力与首版预设经营仪表盘不同，作为后续独立阶段规划，建议复用现有服务端语义映射和查询执行器，不另建一套可绕过口径校验的数据计算路径。

后续可评估的数据对象：`personal_dashboards`（owner_user_id、dataset_id、名称、状态、布局 JSON、布局版本、创建/更新时间）及布局内的 `widgets`（组件类型、已确认 metric_id/dimension_id、筛选配置、展示选项、网格位置和尺寸）。服务端应校验所有引用的指标、维度、筛选和结果限制；保存的是配置而不是可信业务结果，打开看板时重新按授权数据集执行。第一期继续限制单一数据集和个人用户，不默认加入团队/项目空间、公开分享、跨文件或 MySQL。

这只是数据模型与边界建议，不代表当前数据库已有上述表或接口；进入开发前仍需产品确认布局交互、组件范围、数据集被切换/删除时的处理方式、刷新策略及独立验收标准。

## 11. 外部资料与价格来源

以下均为官方页面，价格/额度核对日期为 2026-12-10；上线前需重新核对：

- [Render 价格](https://render.com/pricing)、[Render 计算规格](https://render.com/docs/compute-plans)、[Render 免费服务限制](https://render.com/docs/free)
- [Render Postgres 备份窗口](https://render.com/docs/postgresql-backups)
- [Neon 价格](https://neon.com/pricing)
- [Cloudflare R2 价格](https://developers.cloudflare.com/r2/pricing/)
- [Vercel 价格](https://vercel.com/pricing)、[Vercel Hobby 计划限制](https://vercel.com/docs/plans/hobby)
- [DeepSeek API 模型与价格](https://api-docs.deepseek.com/quick_start/pricing/)
