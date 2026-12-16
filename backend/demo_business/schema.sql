-- Isolated synthetic e-commerce business database schema.
-- Apply only to the dedicated chatbi_demo business database, never the app DB.

CREATE SCHEMA IF NOT EXISTS ecommerce_demo;

CREATE TABLE IF NOT EXISTS ecommerce_demo.customers (
    customer_id TEXT PRIMARY KEY,
    customer_type TEXT NOT NULL CHECK (customer_type IN ('new', 'returning', 'enterprise')),
    registered_at TIMESTAMPTZ NOT NULL,
    home_region TEXT NOT NULL CHECK (home_region IN ('华东', '华南', '华北', '华中', '西南', '西北', '东北')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON TABLE ecommerce_demo.customers IS '客户主数据；一行一个客户。仅为模拟资料。';
COMMENT ON COLUMN ecommerce_demo.customers.customer_type IS '客户类型：new 新客、returning 老客、enterprise 企业客户。';

CREATE TABLE IF NOT EXISTS ecommerce_demo.products (
    product_id TEXT PRIMARY KEY,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    brand TEXT NOT NULL,
    catalog_unit_cost NUMERIC(12,2) NOT NULL CHECK (catalog_unit_cost >= 0),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON TABLE ecommerce_demo.products IS '商品目录；一行一个商品。历史成交成本以订单明细成本快照为准。';

CREATE TABLE IF NOT EXISTS ecommerce_demo.orders (
    order_id TEXT PRIMARY KEY,
    order_time TIMESTAMPTZ NOT NULL,
    order_date DATE NOT NULL,
    order_status TEXT NOT NULL CHECK (order_status IN ('pending_payment', 'paid', 'shipped', 'completed', 'partially_refunded', 'refunded', 'cancelled', 'closed')),
    customer_id TEXT NOT NULL REFERENCES ecommerce_demo.customers(customer_id),
    sales_channel TEXT NOT NULL CHECK (sales_channel IN ('online_store', 'marketplace', 'live_commerce', 'offline_store')),
    sales_region TEXT NOT NULL CHECK (sales_region IN ('华东', '华南', '华北', '华中', '西南', '西北', '东北')),
    paid_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((order_status IN ('pending_payment', 'cancelled') AND paid_at IS NULL) OR order_status IN ('closed') OR paid_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_orders_order_date ON ecommerce_demo.orders(order_date);
CREATE INDEX IF NOT EXISTS ix_orders_status_date ON ecommerce_demo.orders(order_status, order_date);
CREATE INDEX IF NOT EXISTS ix_orders_customer ON ecommerce_demo.orders(customer_id);
CREATE INDEX IF NOT EXISTS ix_orders_channel_region_date ON ecommerce_demo.orders(sales_channel, sales_region, order_date);
COMMENT ON TABLE ecommerce_demo.orders IS '订单主表；一行一个订单。订单金额由订单明细聚合，不在此表重复存储。';
COMMENT ON COLUMN ecommerce_demo.orders.order_status IS '有效订单状态为 paid、shipped、completed、partially_refunded、refunded；排除 pending_payment、cancelled、closed。退款订单仍是有效订单。';

CREATE TABLE IF NOT EXISTS ecommerce_demo.order_items (
    order_item_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES ecommerce_demo.orders(order_id),
    line_number SMALLINT NOT NULL CHECK (line_number > 0),
    product_id TEXT NOT NULL REFERENCES ecommerce_demo.products(product_id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(12,2) NOT NULL CHECK (unit_price >= 0),
    discount_amount NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0 AND discount_amount <= quantity * unit_price),
    line_amount NUMERIC(14,2) GENERATED ALWAYS AS (quantity * unit_price - discount_amount) STORED,
    unit_cost_at_sale NUMERIC(12,2) NOT NULL CHECK (unit_cost_at_sale >= 0),
    platform_fee NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (platform_fee >= 0),
    fulfillment_cost NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (fulfillment_cost >= 0),
    marketing_cost NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (marketing_cost >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (order_id, line_number),
    UNIQUE (order_id, order_item_id)
);
CREATE INDEX IF NOT EXISTS ix_order_items_order ON ecommerce_demo.order_items(order_id);
CREATE INDEX IF NOT EXISTS ix_order_items_product ON ecommerce_demo.order_items(product_id);
COMMENT ON TABLE ecommerce_demo.order_items IS '订单明细；一行一个订单商品行。销售额只能从此表按行聚合，不能与多笔退款明细直接同时求和。';
COMMENT ON COLUMN ecommerce_demo.order_items.line_amount IS '成交商品金额 = 数量 × 单价 - 折扣；未扣退款。';
COMMENT ON COLUMN ecommerce_demo.order_items.unit_cost_at_sale IS '下单时单位商品成本快照，历史利润不使用可能变化的当前目录成本。';

CREATE TABLE IF NOT EXISTS ecommerce_demo.refunds (
    refund_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    order_item_id TEXT NOT NULL,
    refund_time TIMESTAMPTZ NOT NULL,
    refund_status TEXT NOT NULL CHECK (refund_status IN ('pending', 'succeeded', 'rejected')),
    refund_amount NUMERIC(12,2) NOT NULL CHECK (refund_amount > 0),
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (order_id, order_item_id) REFERENCES ecommerce_demo.order_items(order_id, order_item_id)
);
CREATE INDEX IF NOT EXISTS ix_refunds_order_status_time ON ecommerce_demo.refunds(order_id, refund_status, refund_time);
CREATE INDEX IF NOT EXISTS ix_refunds_item_status ON ecommerce_demo.refunds(order_item_id, refund_status);
COMMENT ON TABLE ecommerce_demo.refunds IS '退款流水；一行一笔退款，外键保证退款商品行属于该订单。指标只计 succeeded。';

CREATE TABLE IF NOT EXISTS ecommerce_demo.demo_release (
    release_key TEXT PRIMARY KEY CHECK (release_key = 'ecommerce_demo_v1'),
    dataset_version TEXT NOT NULL,
    random_seed INTEGER NOT NULL,
    data_start DATE NOT NULL,
    data_end DATE NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL,
    row_counts JSONB NOT NULL,
    metric_definitions JSONB NOT NULL
);
COMMENT ON TABLE ecommerce_demo.demo_release IS '演示数据集版本、生成种子、日期范围和实际行数；用于数据源说明，不参与业务指标计算。';

-- Pre-aggregated views make the grain boundary explicit for the future NL2SQL phase.
-- Refunds are aggregated before joining to order lines, preventing fanout duplication.
CREATE OR REPLACE VIEW ecommerce_demo.v_item_financials AS
WITH refund_by_item AS (
    SELECT order_item_id, SUM(refund_amount) AS confirmed_refund_amount
    FROM ecommerce_demo.refunds
    WHERE refund_status = 'succeeded'
    GROUP BY order_item_id
)
SELECT oi.order_item_id, oi.order_id, o.order_date, o.order_time, o.order_status,
       o.customer_id, o.sales_channel, o.sales_region, oi.product_id,
       p.product_name, p.category, p.brand, oi.quantity, oi.unit_price,
       oi.discount_amount, oi.line_amount,
       COALESCE(r.confirmed_refund_amount, 0)::NUMERIC(14,2) AS confirmed_refund_amount,
       oi.line_amount - COALESCE(r.confirmed_refund_amount, 0) AS net_sales_amount,
       oi.quantity * oi.unit_cost_at_sale AS cost_of_goods,
       oi.platform_fee, oi.fulfillment_cost, oi.marketing_cost,
       (oi.line_amount - COALESCE(r.confirmed_refund_amount, 0)
        - oi.quantity * oi.unit_cost_at_sale - oi.platform_fee
        - oi.fulfillment_cost - oi.marketing_cost) AS contribution_profit
FROM ecommerce_demo.order_items oi
JOIN ecommerce_demo.orders o ON o.order_id = oi.order_id
JOIN ecommerce_demo.products p ON p.product_id = oi.product_id
LEFT JOIN refund_by_item r ON r.order_item_id = oi.order_item_id;
COMMENT ON VIEW ecommerce_demo.v_item_financials IS '订单商品行粒度财务视图。退款先按商品行聚合；贡献利润按模拟口径计算。';

CREATE OR REPLACE VIEW ecommerce_demo.v_order_financials AS
WITH item_by_order AS (
    SELECT order_id, SUM(line_amount) AS sales_amount,
           SUM(cost_of_goods) AS cost_of_goods,
           SUM(platform_fee) AS platform_fee,
           SUM(fulfillment_cost) AS fulfillment_cost,
           SUM(marketing_cost) AS marketing_cost
    FROM ecommerce_demo.v_item_financials
    GROUP BY order_id
), refund_by_order AS (
    SELECT order_id, SUM(refund_amount) AS refund_amount
    FROM ecommerce_demo.refunds
    WHERE refund_status = 'succeeded'
    GROUP BY order_id
)
SELECT o.order_id, o.order_date, o.order_time, o.order_status, o.customer_id,
       o.sales_channel, o.sales_region,
       COALESCE(i.sales_amount, 0)::NUMERIC(14,2) AS sales_amount,
       COALESCE(r.refund_amount, 0)::NUMERIC(14,2) AS refund_amount,
       (COALESCE(i.sales_amount, 0) - COALESCE(r.refund_amount, 0))::NUMERIC(14,2) AS net_sales_amount,
       COALESCE(i.cost_of_goods, 0)::NUMERIC(14,2) AS cost_of_goods,
       COALESCE(i.platform_fee, 0)::NUMERIC(14,2) AS platform_fee,
       COALESCE(i.fulfillment_cost, 0)::NUMERIC(14,2) AS fulfillment_cost,
       COALESCE(i.marketing_cost, 0)::NUMERIC(14,2) AS marketing_cost,
       (COALESCE(i.sales_amount, 0) - COALESCE(r.refund_amount, 0)
        - COALESCE(i.cost_of_goods, 0) - COALESCE(i.platform_fee, 0)
        - COALESCE(i.fulfillment_cost, 0) - COALESCE(i.marketing_cost, 0))::NUMERIC(14,2) AS contribution_profit
FROM ecommerce_demo.orders o
LEFT JOIN item_by_order i ON i.order_id = o.order_id
LEFT JOIN refund_by_order r ON r.order_id = o.order_id;
COMMENT ON VIEW ecommerce_demo.v_order_financials IS '订单粒度财务视图。订单明细、退款分别预聚合后再关联，适合订单级指标；退款订单不会被排除。';

CREATE OR REPLACE VIEW ecommerce_demo.v_valid_order_financials AS
SELECT * FROM ecommerce_demo.v_order_financials
WHERE order_status IN ('paid', 'shipped', 'completed', 'partially_refunded', 'refunded');
COMMENT ON VIEW ecommerce_demo.v_valid_order_financials IS '仅有效订单；保留已退款订单，排除待付款、取消、关闭订单。';

CREATE OR REPLACE VIEW ecommerce_demo.v_valid_item_financials AS
SELECT * FROM ecommerce_demo.v_item_financials
WHERE order_status IN ('paid', 'shipped', 'completed', 'partially_refunded', 'refunded');
COMMENT ON VIEW ecommerce_demo.v_valid_item_financials IS '有效订单商品行粒度视图；用于品类/商品分析，排除待付款、取消、关闭订单。';

CREATE OR REPLACE VIEW ecommerce_demo.v_daily_business_metrics AS
SELECT order_date, sales_channel, sales_region,
       COUNT(DISTINCT order_id) AS valid_order_count,
       SUM(sales_amount)::NUMERIC(16,2) AS sales_amount,
       SUM(refund_amount)::NUMERIC(16,2) AS refund_amount,
       SUM(net_sales_amount)::NUMERIC(16,2) AS net_sales_amount,
       SUM(contribution_profit)::NUMERIC(16,2) AS contribution_profit
FROM ecommerce_demo.v_valid_order_financials
GROUP BY order_date, sales_channel, sales_region;
COMMENT ON VIEW ecommerce_demo.v_daily_business_metrics IS '日期 × 渠道 × 区域粒度的有效订单经营汇总视图；不包含流量或转化率。';
