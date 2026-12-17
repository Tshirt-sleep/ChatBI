# 电商 SQL 演示库数据字典

## 用途与边界

`电商 SQL 演示库` 是独立的 PostgreSQL 业务演示数据库，与 ChatBI 应用数据库（`DATABASE_URL`）分离。仅包含确定性生成的模拟业务数据。服务端通过唯一的 `DEMO_BUSINESS_DATABASE_URL` 使用专用只读角色（本机 `chatbi_demo_reader` 或 Supabase `chatbi_reader`）；所有登录账户共享该数据源，但会话和历史记录按账户隔离。当前数据库问数由结构化 QueryPlan 驱动，服务端按白名单语义视图生成确定性 SQL；可选模型 SQL 必须通过只读/AST 校验并与确定性结果核对。首页、仪表盘与问数共用该只读查询层。

该数据源不是现有内置 CSV 文件演示数据，也不是用户上传文件。它不会设成当前文件数据集，不与文件数据混合或联合，也不是用户自有数据库连接器。未配置/连接失败/初始化不完整/权限不安全时，页面不得显示“已连接”。没有访客粒度数据，因此访客数、转化率不提供。

问数角色仅获准读取 `demo_release` 版本元数据、`v_valid_order_financials` 和 `v_valid_item_financials` 两个语义视图；原始订单、客户、商品、明细、退款表没有直接 SELECT 权限。SQL AST 白名单仍限制模型候选 SQL 只能访问授权视图。

## 版本与可重复数据

| 项目 | 值 |
| --- | --- |
| 版本 | `ecommerce-demo-v1` |
| 固定随机种子 | `20261214` |
| 业务日期范围 | 2025-01-01 至 2025-12-31（UTC） |
| 客户 | 800 行 |
| 商品 | 72 行 |
| 订单 | 4,800 行 |
| 订单明细 | 7,760 行 |
| 退款流水 | 776 行 |
| 访客/流量 | 不建表；不支持转化率 |

行数是 v1 固定种子生成器的预期值；初始化脚本使用稳定主键和 `ON CONFLICT DO NOTHING`，重复运行不会重复插入或清空已有数据。版本元数据只在首次生成时建立。更改生成规则应创建新版本和明确迁移/重置方案，不要悄悄覆盖该版本。

模拟数据保证日期全年覆盖，区域/渠道/品类分布有差异；包含待付款、取消、关闭、已支付、已发货、已完成、部分退款和全额退款订单。订单商品价格由商品成本按确定的加价区间生成，优惠、平台费、履约成本和营销成本也逐行确定。客户注册日期早于演示订单日期。所有金额为人民币数值。

## 表与关系

| 对象 | 粒度 / 主键 | 主要外键与唯一约束 | 用途 |
| --- | --- | --- | --- |
| `customers` | 一行一个客户；`customer_id` | 主键 | 客户类型、注册时间、常驻区域 |
| `products` | 一行一个商品；`product_id` | 主键 | 品类、品牌、目录单位成本 |
| `orders` | 一行一个订单；`order_id` | `customer_id → customers.customer_id` | 下单/支付时间、状态、渠道、区域 |
| `order_items` | 一行一个订单商品行；`order_item_id` | `order_id → orders`；`product_id → products`；`UNIQUE(order_id,line_number)`；`UNIQUE(order_id,order_item_id)` | 数量、成交单价、折扣、成本快照和费用 |
| `refunds` | 一行一笔退款；`refund_id` | 复合外键 `(order_id,order_item_id) → order_items(order_id,order_item_id)` | 可将退款归属到确切订单商品行；支持成功、待处理、拒绝状态 |
| `demo_release` | 一行 v1 发布元信息；`release_key` | 固定键检查约束 | 版本、日期范围、行数、指标定义和生成时间 |

订单金额不在订单主表重复存储，而从订单明细聚合。订单主表到明细为一对多；商品到明细为一对多；客户到订单为一对多。退款可对同一订单商品行有多笔记录，但不会单独复制订单/商品维度。

`orders` 对日期、状态、客户和渠道/区域/日期组合建索引；`order_items` 对订单和商品建索引；`refunds` 对订单/状态/时间及商品行/状态建索引。主键、唯一约束、非空约束、金额非负和状态枚举约束由 PostgreSQL 强制。退款复合外键防止退款引用不属于该订单的商品行。

## 视图与聚合边界

| 视图 | 粒度 | 使用说明 |
| --- | --- | --- |
| `v_item_financials` | 订单商品行 | 退款先按 `order_item_id` 预汇总，再关联商品行；用于品类/商品层指标 |
| `v_valid_item_financials` | 有效订单商品行 | 与上表相同，但排除无效订单；退款订单保留 |
| `v_order_financials` | 订单 | 商品金额与费用先按订单汇总，退款也独立按订单汇总，再与订单连接；防止明细 × 多笔退款造成金额倍增 |
| `v_valid_order_financials` | 有效订单 | 订单视图的有效订单子集，订单数直接按订单行计数 |
| `v_daily_business_metrics` | 日期 × 渠道 × 区域 | 基于有效订单财务视图汇总，不含访客指标 |

当前 SQL 执行器按分析粒度选视图：订单级指标用 `v_valid_order_financials`；商品/品类级指标用 `v_valid_item_financials`。不要把原始订单明细与多行退款直接连接后再同时求和；类别间订单数可能重叠，不能把各品类 distinct 订单数简单相加当总订单数。

## 字段摘要

具体 PostgreSQL 类型、可空性、主外键、索引和列注释由数据源页面从 PostgreSQL 元数据读取。下列关键字段是后续语义层建议依赖的字段：

- `orders.order_id`, `order_time`, `order_date`, `order_status`, `customer_id`, `sales_channel`, `sales_region`, `paid_at`
- `order_items.order_item_id`, `order_id`, `line_number`, `product_id`, `quantity`, `unit_price`, `discount_amount`, `line_amount`, `unit_cost_at_sale`, `platform_fee`, `fulfillment_cost`, `marketing_cost`
- `products.product_id`, `product_name`, `category`, `brand`, `catalog_unit_cost`
- `customers.customer_id`, `customer_type`, `registered_at`, `home_region`
- `refunds.refund_id`, `order_id`, `order_item_id`, `refund_time`, `refund_status`, `refund_amount`, `reason`

## 指标口径

| 指标 | v1 定义 | 粒度与限制 |
| --- | --- | --- |
| 销售额 `sales_amount` | 有效订单商品成交金额之和；行金额为 `quantity × unit_price - discount_amount`；退款前 | 商品行金额汇总。仅统计有效订单 |
| 退款金额 `refund_amount` | `refund_status='succeeded'` 的退款流水金额之和 | 只统计成功退款；退款先按商品行/订单预聚合再关联 |
| 净销售额 `net_sales_amount` | 销售额 − 已成功退款金额 | 只统计有效订单；金额不足时不估算 |
| 有效订单数 `valid_order_count` | 不重复订单数；有效状态：`paid`,`shipped`,`completed`,`partially_refunded`,`refunded` | `COUNT(DISTINCT order_id)`；待付款、取消和关闭排除；退款订单仍有效 |
| 客单价 `average_order_value` | 有效订单净销售额 ÷ 有效订单数 | 分子、分母应来自同一时间/筛选范围；订单数为 0 时不可计算 |
| 贡献利润 `contribution_profit` | 净销售额 − 销售成本 − 平台费 − 履约成本 − 营销费用 | 模拟账本口径；销售成本按成交时成本快照计，退款不模拟库存/成本回收。不能表述为真实企业会计利润 |
| 访客数 | 未提供 | 无访客表与流量数据 |
| 转化率 | 未提供 | 没有可信的访客与订单用户级关联；不可用聚合比值代替真实转化率 |

销售额与净销售额明确分开。取消/关闭/待付款订单不计有效订单数，也不计有效订单财务指标。退款本身不会让订单从有效订单数中消失。所有金额为 CNY。

### 语义 ID 与数据库列名

QueryPlan 和结果 contract 使用稳定语义 ID；SQL schema 中的列名/视图别名属于物理实现，两者不要求同名：

| 稳定语义 ID | SQL 演示库物理实现 | 说明 |
| --- | --- | --- |
| `sales_amount` | `sales_amount`（商品粒度视图按 `line_amount`） | 退款前销售额；只统计有效订单 |
| `net_sales_amount` | `net_sales_amount` | 销售额减成功退款 |
| `order_count` | `COUNT(DISTINCT order_id)`；日汇总视图已有 `valid_order_count` | 订单去重；退款订单保留 |
| `average_order_value` | `SUM(net_sales_amount) / COUNT(DISTINCT order_id)` | 同一查询范围的净销售额除以有效订单数 |
| `profit` | `contribution_profit` | 对用户显示为利润；本演示口径是模拟贡献利润，不代表会计利润 |
| `refund_amount` | 订单视图 `refund_amount`；商品视图 `confirmed_refund_amount` | 只计成功退款 |

`visitor_count` 和 `conversion_rate` 是通用语义目录概念，但不属于本 SQL 数据源白名单；本库没有访客表，也不会在问数、首页或仪表盘中计算它们。类似地，通用词库中的省份、城市、店铺等维度只有在当前来源 profile 明确提供时才可用；当前 SQL 演示库只开放日期、区域、渠道、品类和商品。

## 可复核样例

### 问数执行安全补充

候选模型 SQL 与服务端确定性 SQL 均应使用一致的绑定参数及日期边界。候选 SQL 只允许读取一个经授权的有效订单或有效商品语义视图；当前校验拒绝 CTE、嵌套子查询、JOIN、集合运算和视图别名。候选结果的列集合、完整分组行及每个值必须与基准结果一致；行顺序和等价的数据库数值类型表示不影响比较，结果截断则一律不接受。最终结果仍由基准查询提供。解释模型失败时保留已验证查询结果并标记文字解读降级。


`python scripts/init_demo_business.py --dry-run` 可在不连接数据库、不写入数据的情况下重新生成确定性参考值。v1 全年参考：

| 指标 | 预期值 |
| --- | ---: |
| 有效订单数 | 4,378 |
| 销售额 | ¥10,795,909.98 |
| 已成功退款 | ¥621,914.42 |
| 净销售额 | ¥10,173,995.56 |
| 客单价 | ¥2,323.89 |
| 模拟贡献利润 | ¥4,155,731.44 |

净销售额区域分组预期：东北 ¥891,931.33；华东 ¥2,640,887.77；华中 ¥1,161,750.90；华北 ¥1,637,046.18；华南 ¥1,924,313.82；西北 ¥812,871.48；西南 ¥1,105,194.08。

全年的订单级指标样例 SQL：

```sql
SELECT COUNT(*) AS valid_order_count,
       SUM(sales_amount)::numeric(16,2) AS sales_amount_cny,
       SUM(refund_amount)::numeric(16,2) AS confirmed_refund_amount_cny,
       SUM(net_sales_amount)::numeric(16,2) AS net_sales_amount_cny,
       SUM(contribution_profit)::numeric(16,2) AS contribution_profit_cny
FROM ecommerce_demo.v_valid_order_financials;
```

区域净销售额样例 SQL：

```sql
SELECT sales_region, SUM(net_sales_amount)::numeric(16,2) AS net_sales_amount_cny
FROM ecommerce_demo.v_valid_order_financials
GROUP BY sales_region
ORDER BY sales_region;
```

实库验收用 `python scripts/verify_demo_business.py`：它以只读账号执行行数、汇总、区域分组和外键引用检查，并在事务只读连接中尝试 INSERT/UPDATE/DELETE/CREATE/DROP，要求全部被拒绝。该命令打印实际 SQL 与数据库结果，以便与上面的确定性参考值核对。
