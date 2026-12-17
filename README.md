# ChatBI

个人电商经营数据分析工作台。当前问数、工作台经营指标和经营仪表盘使用只读 PostgreSQL 数据源：服务端校验模型查询计划，将 Text-to-SQL 限制在授权语义视图内执行，并对比服务端确定性 SQL 结果。CSV/XLSX 文件导入、文件数据集管理和 Parquet/Python 问数路径已从当前产品入口与 API 移除；内置 CSV/Parquet 演示资产已清理。旧版本应用数据库中的数据集元数据和历史分析快照未被本次清理删除。

## 技术结构

- `frontend/`：React、TypeScript、Vite、Tailwind CSS 4 与 Lucide 图标。
- `backend/`：FastAPI、SQLAlchemy 2、Alembic；生产数据库使用 PostgreSQL。
- `docker-compose.yml`：与技术方案一致的本地 PostgreSQL 开发环境，含前端和 API 热更新。
- `Dockerfile`、`render.yaml`：单容器生产构建与 Render 部署蓝图草稿。
- 本地也可用 SQLite 运行 API，适合没有 Docker 的环境；这只是便捷模式。

## 启动方式 A：Docker Compose（推荐）

需要 Docker Desktop、Node.js 20.19+（Compose 前端镜像为 Node 24）和 Git/PowerShell。

1. 在项目根目录复制环境模板并设置随机密钥：

   ```powershell
   Copy-Item .env.example .env
   ```

   将 `.env` 中的 `APP_SECRET_KEY` 改为仅用于本地的随机长值。Compose 会将数据库连接覆盖为本地 PostgreSQL 服务。
2. 启动数据库、API 和前端：

   ```powershell
   docker compose up --build
   ```

   API 容器首次启动会安装 Python 依赖并执行 `alembic upgrade head`。
3. 打开 `http://localhost:5173`。API 地址为 `http://localhost:8000`，健康检查为 `/api/health`。
4. 停止服务使用 `Ctrl+C`，后台停止用 `docker compose down`。要重置本地数据库时，需明确删除 Compose volume：`docker compose down -v`（这会删除本机开发数据库内容）。

## 启动方式 B：本机进程 + SQLite

需要 Python 3.11+、Node.js 20.19+ 和 npm；不需要 Docker/PostgreSQL。

1. 在根目录复制 `.env.example` 为 `.env`，更换 `APP_SECRET_KEY`。模板默认使用 `sqlite:///./chatbi.db`。
2. 启动 API：

   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   alembic upgrade head
   uvicorn app.main:app --reload --port 8000
   ```

3. 新开终端启动前端：

   ```powershell
   cd frontend
   npm install --cache .npm-cache
   npm run dev
   ```

4. 打开 `http://localhost:5173`。Vite 将 `/api` 转发至 `http://localhost:8000`。迁移需在 `backend/` 目录执行；SQLite 数据文件 `backend/chatbi.db` 已加入 Git 忽略规则。

## 注册、登录与演示

- 默认 `REGISTRATION_MODE=open`：公开邮箱密码注册。密码至少 10 位，由 Argon2 哈希保存。
- `REGISTRATION_MODE=invite_only`：注册需配置 `REGISTRATION_INVITE_CODE` 并输入邀请码。
- `REGISTRATION_MODE=closed`：关闭新注册，但已有账户可登录。
- 登录页的“一键体验演示环境”会创建独立 `demo` 会话，演示身份没有用户 ID，不能读取个人账户数据。退出演示后才进入注册页。
- 首版不实现忘记密码和邮箱验证。
- 认证接口：`/api/auth/register`、`/api/auth/login`、`/api/auth/demo`、`/api/auth/logout`、`/api/auth/me`；账户信息接口：`/api/account`。浏览器仅持有 HttpOnly 会话 cookie 和 CSRF cookie，数据库保存会话令牌摘要。
- 注册和登录已启用数据库持久化限流：默认每 IP 登录 15 分钟最多 30 次、注册 1 小时最多 20 次；同一邮箱连续 5 次登录失败后暂时锁定 15 分钟。超限分别返回 HTTP 429 / 423 和 `Retry-After`，登录页会展示触发原因和等待提示；成功登录后清除该邮箱的失败计数。只保存由 `APP_SECRET_KEY` 生成的 HMAC 标识，不保存明文 IP 或邮箱；认证事件在两天后清理。反向代理部署时必须由可信代理正确传递客户端地址，并确保 ASGI 服务器只信任该代理，不能直接信任任意客户端的 `X-Forwarded-For`。

## 数据库迁移

```powershell
cd backend
alembic upgrade head
```

迁移创建用户/会话、历史数据集元数据、分析对话/查询轮次和数据源配置等应用表。生产环境设置 PostgreSQL `DATABASE_URL` 并在发布时执行 Alembic migration；不要在生产使用 SQLite。旧版本上传文件资产未随本次代码清理自动删除；本地仓库中的内置 CSV/Parquet 演示资产已移除。部署环境若曾存储用户文件，需由部署管理员按存储备份和用户数据保留要求单独盘点，不要直接清空存储卷。

## 独立电商 SQL 演示库（当前问数数据源）

项目新增了一套独立 PostgreSQL 电商经营模拟数据源，名为“电商 SQL 演示库”。它和 ChatBI 应用数据库 `DATABASE_URL` 使用不同的 PostgreSQL 服务、账号、连接配置和存储卷：应用数据库保存用户/会话/上传集等应用信息；演示业务库保存模拟订单、明细、商品、客户与退款。

数据源管理页面检查该库连接状态并展示表/视图、字段类型、主外键、唯一约束、索引和指标口径。`DEMO_BUSINESS_DATABASE_URL` 是服务端全局配置：所有登录账户都能看到并选择同一套“电商 SQL 演示库”，无需各自配置连接；账户之间的会话和历史仍相互隔离。当前问数计划由 DeepSeek 生成，但服务端只允许查询预先授权的语义视图，并用确定性 SQL 独立核对汇总结果；查询仅使用只读 PostgreSQL 账号、绑定参数、只读事务和语句超时。首页、仪表盘及问数结果统一使用此演示数据源。它是模拟业务数据，不代表客户真实经营数据。

“表与字段”“指标与维度”支持账户/演示会话级语义覆盖：可维护中文/英文展示名、说明和补充指标/维度别名。别名碰撞会走现有澄清；系统内置别名继续保留。演示数据库物理表名、字段名、类型、关系、指标公式、字段映射和 SQL 白名单仍只读；个人 PostgreSQL 的字段依赖须通过原有字段映射确认流程修改。语义覆盖不会写入共享业务库，也不会改变他人配置。演示模式的配置仅属于当前演示会话；登录账户配置按账户保存。保存语义修改后需新建问数对话，避免同一对话混用语义版本。应用迁移 `0009_user_semantic_overrides` 创建配置表，部署启动会自动执行 Alembic migration。

### 用户自助 PostgreSQL 数据源

登录用户可在“数据与语义 → 数据源概览”添加自己的 PostgreSQL 连接，每个账户最多 3 个。设置独立且稳定的 `DATA_SOURCE_ENCRYPTION_SECRET`（至少 32 个字符随机值），用于加密保存在 ChatBI 应用数据库中的连接串；丢失或更换密钥会使已保存凭据无法解密。连接使用 TLS（`sslmode=require`），首版端口限定为 PostgreSQL 默认端口 5432。生产环境只接受解析为公网地址的数据库主机；部署时还应配置网络出口白名单/防火墙。连接密码仅在提交时发往服务端，不回传给浏览器或模型。

用户连接成功后需选择单个 schema 中的一张只读视图，并确认字段粒度、指标与维度口径；未确认的指标不能问数。开启问数前，用户需核对只读权限、独立 SQL 结果和账户隔离，服务端还会执行只读聚合探测。数据源记录按账户隔离，用户只能列出、修改、查询或删除自己的连接；演示身份无法添加自有数据库。每个对话固定绑定创建时的数据源，更新语义配置后应新建对话。演示库仍可独立选择。

真实业务库由用户自行提供。登录用户可在“数据与语义”添加 PostgreSQL 连接，完成字段语义确认和只读验收后用于问数；实际连接状态以站内检查为准。部署需通过密钥管理服务或安全环境注入 `DATA_SOURCE_ENCRYPTION_SECRET`，不要写入 `.env.example` 或版本库。

### 文件问数停用策略

- CSV/XLSX 上传、文件管理 API 和前端文件数据集管理已移除；文件数据不参与问数、首页或仪表盘。
- 本次清理删除仓库内置模拟 CSV/Parquet 文件及旧文件管理页面，不清空应用数据库，也不删除历史对话、报表和用户偏好记录。
- 部署环境的持久化文件存储可能仍有旧上传资产。由于其属于用户数据且不在当前工作区可核实范围内，本次不会清空部署卷；管理员需按备份与保留政策单独处理。
- 旧版本数据库表仍保留用于兼容历史会话外键和快照；它们不代表当前仍支持文件数据源。

### 本地创建和初始化

以下步骤适用于 Windows PowerShell + Docker Desktop。两个 example 中的 `CHANGE_ME_*` 都是占位值，不可作为真实凭据使用。

1. 在项目根目录分别复制通用环境模板和业务库私有环境模板。生成仅本地使用的随机管理员密码与只读账号密码，写入被 Git 忽略的 `.env` / `.env.demo-business`：

   ```powershell
   Copy-Item .env.example .env
   Copy-Item .env.demo-business.example .env.demo-business
   ```

   `.env` 中配置本机 API 使用的 `DEMO_BUSINESS_DATABASE_URL`，其 reader 密码必须和 `.env.demo-business` 的 `DEMO_BUSINESS_READER_PASSWORD` 一致；后者还保存管理员密码、管理员 URL 和 Compose 内网只读 URL。密码若含 URL 特殊字符，须百分号编码后写入 URL。管理员凭据不进入 API/前端容器；API 只读连接使用 `chatbi_demo_reader`。不要把任一实际环境文件提交到版本库。
2. 启动独立业务数据库容器（单独 volume；不会清除或覆盖应用数据库）：

   ```powershell
   docker compose --env-file .env --env-file .env.demo-business --profile demo-business up -d demo-business-db
   ```

3. 在项目根目录运行后端初始化脚本。它会创建 `ecommerce_demo` schema、建表/视图和索引、以固定种子插入数据、创建只读账号并授予指定 schema 的 SELECT 权限。脚本可重复运行，不会清表或静默重置：

   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   python scripts/init_demo_business.py --dry-run
   python scripts/init_demo_business.py
   ```

4. 用只读账号实际核对数据库结果和写操作拒绝：

   ```powershell
   python scripts/verify_demo_business.py
   ```

   验证脚本输出实际执行的查询 SQL、数据库汇总值、行数、外键悬空检查和 INSERT/UPDATE/DELETE/CREATE/DROP 拒绝结果；与 [电商 SQL 演示库数据字典](docs/电商SQL演示库数据字典.md) 中的确定性参考值对照。
5. 本机启动 API 时，使用 `.env` 中指向 `127.0.0.1:5433` 的只读 `DEMO_BUSINESS_DATABASE_URL` 并重启服务。数据源管理页可刷新“电商 SQL 演示库”卡片，再展开表结构查看字段。使用 Compose 启动整站和该数据库时：

   ```powershell
   docker compose --env-file .env --env-file .env.demo-business --profile demo-business up --build
   ```

   初始化脚本仍从主机通过 `127.0.0.1:5433` 连接；Compose API 通过 `demo-business-db:5432` 连接。页面显示“未配置/不可用/待初始化/权限待修复”时会说明处理方向；文件数据源已停用。

### 数据库用户与安全边界

- `DEMO_BUSINESS_ADMIN_DATABASE_URL`：仅存在于 `.env.demo-business`，由初始化脚本使用；不注入 API/前端容器。
- `DEMO_BUSINESS_DATABASE_URL`：API 使用的全局只读连接（本机默认 `chatbi_demo_reader`；Supabase 初始化脚本使用 `chatbi_reader`）；API 不读取管理员 URL/密码。该变量配置一次后，所有账户共用同一套演示数据。
- 初始化脚本撤销 reader 在目标 schema 的其他权限，只授予 `demo_release` 元数据表、`v_valid_item_financials` 与 `v_valid_order_financials` 的 SELECT；原始业务表无 SELECT。reader 禁止超级用户、创建数据库/角色和直接数据库 CREATE/TEMP 授权，并设置只读事务默认值和 5 秒 statement timeout。
- API 使用 3 秒连接超时、单连接池、只读事务和 5 秒语句超时。接口没有接收连接串、schema、表名或 SQL 的参数，只能读取固定 `ecommerce_demo` 元数据；不返回数据库异常原文。
- 业务库 schema 使用独立初始化脚本，不经过应用库 Alembic；二者不得配置成同一个数据库。Render Blueprint 创建应用 PostgreSQL；部署时还需把一套独立业务 PostgreSQL 的只读连接配置到服务端 `DEMO_BUSINESS_DATABASE_URL`。该连接对所有用户共享；未配置或权限未通过时页面会如实显示不可用。
- seed 脚本不会删除数据。若要重建一个开发库，请先备份并由开发者显式删除专用 `chatbi_demo` 数据库/volume，再重新初始化；不要使用会同时移除应用数据库卷的 `docker compose down -v`。

表粒度、指标边界、退款/有效订单规则、样例 SQL 与预期值详见 [电商 SQL 演示库数据字典](docs/电商SQL演示库数据字典.md)。

## 环境变量

根目录 `.env.example` 列有完整模板：

- `APP_ENV`、`APP_SECRET_KEY`、`DATABASE_URL`（ChatBI 应用数据库）
- `DEMO_BUSINESS_DATABASE_URL`（独立业务演示库只读连接；缺省时页面显示未配置）。初始化/Compose 专用 `DEMO_BUSINESS_ADMIN_DATABASE_URL`、`DEMO_BUSINESS_READER_PASSWORD`、`DEMO_BUSINESS_ADMIN_PASSWORD` 和 `DEMO_BUSINESS_DATABASE_URL_DOCKER` 放在单独且 Git 忽略的 `.env.demo-business`，不注入应用/前端通用环境。
- `COOKIE_SECURE`、`COOKIE_DOMAIN`、`SESSION_TTL_HOURS`
- `VITE_AMAP_KEY`、`AMAP_SECURITY_JS_CODE`：经营仪表盘地图配置。Key 由浏览器加载，安全密钥只由 Vite 服务端代理追加到高德地图请求；填入根目录 `.env` 后需重建/重启 frontend 容器。生产部署要在生产反向代理中实现同样的高德安全密钥代理，不能把安全密钥打进前端构建产物。
- `REGISTRATION_MODE`、`REGISTRATION_INVITE_CODE`
- 认证保护：`AUTH_LOGIN_IP_LIMIT`、`AUTH_LOGIN_WINDOW_SECONDS`、`AUTH_REGISTER_IP_LIMIT`、`AUTH_REGISTER_WINDOW_SECONDS`、`AUTH_LOGIN_FAILURE_LIMIT`、`AUTH_LOGIN_LOCKOUT_SECONDS`。限流记录存入应用数据库，因此使用 PostgreSQL 的多个 API 实例可共享计数；SQLite 仅建议本地单进程开发使用。
- `FRONTEND_ORIGIN`
- 智能问数：`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`、`DEEPSEEK_API_KEY`、`DEEPSEEK_TIMEOUT_SECONDS`、`DEEPSEEK_MAX_TOKENS`。型号不预设；密钥只在服务端读取。未配置时问题仍会记录，但界面明确显示模型配置错误，不生成假回答。

不要把真实 `.env`、数据库连接串或模型 API 密钥提交到 Git。生产必须使用高熵随机 `APP_SECRET_KEY`、HTTPS 和 `COOKIE_SECURE=true`。

## 部署

`render.yaml` 和根目录 `Dockerfile` 是 Render Blueprint 配置，当前设为免费试部署：Web 服务和应用 PostgreSQL 均使用 Free 计划，不创建持久化磁盘（当前问数流程不使用本地文件存储）。Free Web 服务空闲 15 分钟后会休眠，唤醒通常约需一分钟；Free PostgreSQL 为 1 GB，创建 30 天后到期，过期后有 14 天升级宽限期，之后数据库会被删除且没有备份。因此此配置仅用于短期演示验证，不适合长期生产。Render 每个 workspace 每月共用 750 小时免费实例额度，多个 Free Web 服务会共用该额度。DeepSeek API 用量不包含在 Render 免费额度内，配置 `DEEPSEEK_API_KEY` 后仍可能产生模型供应商费用。

Blueprint 默认开放邮箱密码注册。首次创建时需在 Render 中配置 `DEEPSEEK_MODEL`、`DEEPSEEK_API_KEY` 和 `DEMO_BUSINESS_DATABASE_URL`。`DATA_SOURCE_ENCRYPTION_SECRET` 由 Blueprint 自动生成并保存在 Render 环境变量中；不要轮换此密钥，否则已保存的数据源凭据将无法解密。不配置模型凭据时，应用可以部署，但模型问数不可用；不配置业务库连接时，固定演示业务库不可用。`DATABASE_URL` 由 Blueprint 创建的 Render 应用数据库提供。将已有 Blueprint 同步到 Render 前，先检查 Preview 中的资源变更；本文件不应被用于删除或覆盖其他现有服务及数据库。当前仓库配置变更本身不会创建、升级或删除 Render 云资源。

## 智能问数协议与验收示例

意图规划器输出必须符合 `backend/app/prompts/query_plan.schema.json`，并由 `analysis_service.py` 中的 Pydantic 模型和数据源 profile 再次校验。结构化计划本身不接收 SQL 或代码。之后 SQL 生成器会收到已校验计划、固定数据库语义目录、允许的字段、指标公式和绑定参数名，并生成摘要及分组 SQL。服务端使用 SQL AST 校验，只允许单条简单 SELECT 查询一个授权的 `ecommerce_demo` 语义视图；CTE、嵌套子查询、JOIN、集合运算、视图别名和星号均拒绝。查询采用只读事务、绑定参数、5 秒语句超时和 500 行结果上限。候选结果必须未截断且与服务端确定性 SQL 的列及数值结果完全一致才可采用；最终展示采用核对后的确定性查询结果。任意 SQL、DML/DDL、未授权对象和字段均拒绝；数据库问数首版不提供明细行查询。AI 解释失败时保留已验证的数字和图表，并明确提示文字解读暂不可用。

示例问题：“查看最近 30 天净销售额按区域拆分，并和上一周期比较。”（字段 ID 由当前数据集语义上下文动态提供。）

```json
{
  "status": "query",
  "metric_ids": ["net_sales_amount"],
  "time_range": {"kind": "last_n_days", "days": 30, "start": null, "end": null},
  "comparison": "previous_period",
  "filters": [],
  "group_by": ["region"],
  "sort": {"metric_id": "net_sales_amount", "direction": "desc"},
  "limit": 10,
  "request_detail": false,
  "chart_type": "bar",
  "clarifying_question": null,
  "reason": null
}
```

数据库问数使用所选 PostgreSQL 数据源的已确认语义目录和授权视图，不读取 CSV/XLSX 或 Parquet 行；实际统计值来自 PostgreSQL 的只读查询，然后将已核对的汇总结果交给解释器。澄清示例：若用户问“销售表现怎么样”，而当前语义允许销售额和净销售额两种口径，规划器返回 `status: "clarify"` 并询问希望看哪种口径；无法支持的字段或维度会在 SQL 生成/执行前拒绝。

## 当前实现和限制

### LangGraph 问数工作流（渐进启用）

问数工作流可由服务端环境变量 `ASK_WORKFLOW_ENGINE` 选择：`legacy`（默认回滚路径）或 `langgraph`。新流程复用所选 PostgreSQL 数据源的语义 profile、QueryPlan/Pydantic 校验、SQLGlot 校验、只读事务和结果 contract；不会启用旧 CSV/XLSX/Parquet 问数。

LangGraph 显式编排上下文加载 → 计划生成 → 计划再校验 → 澄清/拒答分流 → 基准 SQL 编译 → 受限候选 SQL 与 AST 安全校验 → 候选及基准只读执行 → 结果等价核对 → 结果/图表组装 → 真实结果解读 → 对话与轨迹保存。SQL 生成最多尝试 2 次（只对输出结构/SQL 校验错误修复）；模型服务不可用、候选执行错误、数据库错误不循环重试。候选结果与确定性结果不一致或被截断时丢弃候选值；不可用时走确定性 SQL，并保留回退原因。解释阶段模型未配置、超时、空响应、HTTP 错误或 JSON/schema 错误时，轮次仍为成功查询，保留结果快照并保存解释降级提示。

澄清状态保存在原始 QueryTurn 的 context snapshot，绑定会话中最新待澄清轮次，有效期 30 分钟。用户可回答、取消，或直接发新问题使旧澄清失效；跨会话、非最新轮次、已处理和过期轮次不能恢复。轨迹只存节点、状态、时长、尝试数和错误代码，不存密钥、连接串或原始查询行。页面提供轨迹查看。`ASK_WORKFLOW_ENGINE=legacy` 可立即切回原问数实现。

工作流依赖 LangGraph（未直接使用 LangChain chain/模型抽象）；安装后执行 `cd backend; .venv/Scripts/python.exe -m unittest discover -s tests -v` 和 `cd frontend; npm run build`。切换默认值前，仍需完成真实演示库上的新旧流程完整对照、澄清交互、SQL 拒绝、隔离和导出回归。

- 已实现：全局导航、响应式布局、登录/注册/退出、一键演示、数据库只读语义视图问数、模型 SQL 校验与结果核对、数据库工作台指标及日期范围、经营仪表盘筛选/趋势/分组、连续追问、对话自动保存/收藏、报表预览与 PDF/Excel/SVG 导出、帮助中心和新手引导。CSV/XLSX 上传与文件管理已从当前产品移除。
- 仍未实现：跨数据库联合分析、公开分享、团队协作、自定义仪表盘。登录用户可管理个人 PostgreSQL 数据源，但每轮只绑定一个数据源；当前经营仪表盘是固定预设视图。数据库问数每轮最多 3 个指标、2 个分组维度、8 个筛选条件；不支持数据库明细行查询。
- 本次数据库迁移验证：后端 Python 源码编译和前端 `npm run build` 通过。已连接本机只读 PostgreSQL，实际调用配置中的 DeepSeek 生成区域分组 SQL，SQL 被接受并执行，结果等价核对通过；最近 30 天净销售额为 ¥1,011,498.28、有效订单数 435、区域分组 7 组。另验证了品类销售/净销售/退款/订单结果、自定义日期+数据库实际渠道筛选，以及仪表盘区域/品类/渠道选项。验证模型 SQL 输出不打印密钥。
- DeepSeek 分别负责结构化意图规划、受限 Text-to-SQL 和真实查询结果解读；计划使用 `backend/app/prompts/query_plan.schema.json` 并由 Pydantic 再校验。模型 SQL 仅在 AST 安全校验与结果等价核对通过时使用。
- 数据传输范围：查询规划请求只发送当前问题、同一会话里有限的历史问题/已校验计划、固定 SQL 演示数据源及获准的语义视图/指标口径；不发送原始数据库行或用户明细。SQL 生成请求发送已校验计划、字段白名单、口径表达式和绑定参数名，不发送行数据。解释请求只发送经服务端查询与核对的聚合结果、分组和口径。
- 外部配置：开发环境当前 DeepSeek 配置已用于一次真实 SQL 生成验证；部署时仍需在目标服务端安全配置 `DEEPSEEK_API_KEY`、`DEEPSEEK_MODEL` 和 `DEEPSEEK_BASE_URL`。该验证不代表生产部署已完成。
- 历史实现记录：早期版本曾基于 10,000 行 CSV 测量文件扫描耗时；文件解析能力已从当前产品移除，该记录仅作历史背景。
- 本次已验证：`npm run build` 完成，TypeScript 检查和 Vite 8.4.2 生产构建均通过。
- 页面验收：产品方确认登录/注册及受保护页面可打开，桌面、平板和手机导航正常。
- 本次未验证：改动后的浏览器手工交互、PDF/Excel/SVG 导出回归、Docker 全栈冷启动、Render 部署；未创建云资源。SQL 生成真实请求使用了开发环境现有 DeepSeek 配置。当前没有部署云资源。
- 本地 `.env` 已创建，含随机开发密钥且被 Git 忽略；生产密钥需在部署平台单独设置。当前没有部署云资源。
