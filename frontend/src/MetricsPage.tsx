import { Check, CircleAlert, Database, X } from 'lucide-react'
import { DemoBusinessSource } from './api'

type Metric = { id: string; label: string; aliases: string[]; definition: string; formula: string; dependencies: string; available: boolean; reason?: string }
type Dimension = { id: string; label: string; aliases: string[]; field?: string; operations?: string; reason?: string }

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
  { id: 'date', label: '日期', aliases: ['交易日期', '成交时间', '支付时间', '下单时间'], field: 'order_date', operations: '时间筛选、趋势、周期对比、分组' },
  { id: 'region', label: '区域', aliases: ['大区', '地区', '区域名称'], field: 'sales_region', operations: '筛选、分组、下钻' },
  { id: 'channel', label: '销售渠道', aliases: ['渠道', '销售平台', '订单来源'], field: 'sales_channel', operations: '筛选、分组、下钻' },
  { id: 'category', label: '商品品类', aliases: ['类目', '商品类别', '产品类别'], field: 'category', operations: '筛选、分组、下钻（商品明细粒度）' },
  { id: 'product', label: '商品名称', aliases: ['SKU', '货号', '商品标题', '产品名称'], field: 'product_name', operations: '筛选、分组、明细核对（商品明细粒度）' },
]

const unavailableDimensions = [
  ['province', '省份'], ['city', '城市'], ['product_code', '商品编码'], ['store', '门店 / 店铺'], ['store_type', '门店类型'], ['customer_type', '客户类型'], ['order_status', '订单状态筛选'],
]

export function MetricsPage({ source, loading = false }: { source: DemoBusinessSource | null; loading?: boolean }) {
  const connected = source?.status === 'connected'
  return <div className="metrics-page metrics-page-embedded">
    <div className="metrics-intro card-surface"><span className="metrics-intro-icon"><Database size={18} /></span><div><strong>电商 SQL 演示库指标语义目录</strong><span className="semantic-profile-source">固定数据源 · 只读</span></div><p>当前问数使用此数据库能力 profile。标准名、常用说法、公式、字段依赖和可用范围与服务端 SQL 语义白名单对应；这里仅供查看。</p></div>
    {loading && <div className="metrics-caveat"><CircleAlert size={14} />正在确认当前演示数据库连接状态；下方目录展示固定的数据源语义配置。</div>}
    {!loading && !connected && <div className="metrics-caveat"><CircleAlert size={14} />数据库当前未连接，以下展示的是配置的语义能力目录；指标查询暂不可用。{source?.message ? ` ${source.message}` : ''}</div>}
    <section className="metrics-section"><div className="metrics-section-heading"><div><h2>经营指标</h2><p>只展示已登记口径；不可用概念会明确说明，不会用相近指标代替。</p></div><span>{metrics.filter((item) => item.available).length} / {metrics.length} 项支持</span></div><div className="metrics-catalog">{metrics.map((item) => <article className="metric-definition-card card-surface" key={item.id}><div className="metric-definition-top"><div><span className="metric-definition-group">{item.id}</span><h3>{item.label}</h3></div><span className={`metric-status ${item.available ? 'available' : 'unavailable'}`}>{item.available ? <><Check size={12} />支持</> : <><X size={12} />暂不支持</>}</span></div><p>{item.definition}</p><div className="metric-alias-row"><small>常用说法</small><span>{item.aliases.join('、')}</span></div><div className="metric-definition-formula"><small>计算口径</small><strong>{item.formula}</strong></div><div className="metric-dependencies"><small>依赖字段 / 语义</small><span>{item.dependencies}</span></div>{item.reason && <div className="metric-definition-note">{item.reason}</div>}</article>)}</div></section>
    <section className="metrics-section"><div className="metrics-section-heading"><div><h2>分析维度</h2><p>字段名对应授权语义视图；商品维度按商品明细粒度统计。</p></div><span>{dimensions.length} 项支持</span></div><div className="dimension-catalog card-surface">{dimensions.map((item) => <article key={item.id}><span className="dimension-mark available"><Check size={13} /></span><div><strong>{item.label} · {item.id}</strong><small>字段：{item.field} · {item.operations} · 常用说法：{item.aliases.join('、')}</small></div><em className="available">支持</em></article>)}</div></section>
    <section className="metrics-section"><div className="metrics-section-heading"><div><h2>当前数据源不支持的维度</h2><p>这些概念不在演示库可执行维度白名单内，不会被模型映射成相近字段。</p></div><span>{unavailableDimensions.length} 项</span></div><div className="dimension-catalog card-surface">{unavailableDimensions.map(([id, label]) => <article key={id}><span className="dimension-mark"><X size={13} /></span><div><strong>{label} · {id}</strong><small>当前演示库查询 profile 未开放此维度。</small></div><em>暂不支持</em></article>)}</div></section>
    <section className="metrics-rules card-surface"><div className="metrics-section-heading"><div><h2>容易混淆的问法</h2><p>语义目录会优先消歧，未明确的口径需要澄清。</p></div></div><div className="metrics-rule-grid"><article><strong>销售额 / 净销售额</strong><p>销售额为退款前；净销售额扣除确认成功退款，二者不会互换。</p></article><article><strong>订单数 / 商品件数</strong><p>订单数按唯一订单编号去重；当前没有独立商品销量/件数指标。</p></article><article><strong>“成交额”“业绩”</strong><p>可能对应多个业务口径，需要用户明确选择销售额、净销售额或利润。</p></article></div></section>
  </div>
}
