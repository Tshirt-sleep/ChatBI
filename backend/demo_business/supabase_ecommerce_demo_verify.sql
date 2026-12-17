-- Run after supabase_ecommerce_demo_seed.sql in the Supabase SQL Editor.
-- Expected values are generated independently by backend/scripts/init_demo_business.py --dry-run.

DO $$
DECLARE
    actual record;
BEGIN
    IF (SELECT COUNT(*) FROM ecommerce_demo.customers) <> 800
       OR (SELECT COUNT(*) FROM ecommerce_demo.products) <> 72
       OR (SELECT COUNT(*) FROM ecommerce_demo.orders) <> 4800
       OR (SELECT COUNT(*) FROM ecommerce_demo.order_items) <> 7760
       OR (SELECT COUNT(*) FROM ecommerce_demo.refunds) <> 776 THEN
        RAISE EXCEPTION 'Demo seed row counts do not match the expected release.';
    END IF;

    SELECT COUNT(DISTINCT order_id) AS order_count,
           SUM(line_amount)::numeric(16,2) AS sales,
           SUM(confirmed_refund_amount)::numeric(16,2) AS refunds,
           SUM(net_sales_amount)::numeric(16,2) AS net_sales,
           ROUND(SUM(net_sales_amount) / NULLIF(COUNT(DISTINCT order_id), 0), 2) AS aov,
           SUM(contribution_profit)::numeric(16,2) AS profit
    INTO actual
    FROM ecommerce_demo.v_valid_item_financials;

    IF actual.order_count <> 4378
       OR actual.sales <> 10795909.98
       OR actual.refunds <> 621914.42
       OR actual.net_sales <> 10173995.56
       OR actual.aov <> 2323.89
       OR actual.profit <> 4155731.44 THEN
        RAISE EXCEPTION 'Demo seed metric totals do not match the expected release: %', actual;
    END IF;

    IF NOT has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'SELECT')
       OR NOT has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_order_financials', 'SELECT')
       OR NOT has_table_privilege('chatbi_reader', 'ecommerce_demo.demo_release', 'SELECT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.orders', 'SELECT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.order_items', 'SELECT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.customers', 'SELECT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.products', 'SELECT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.refunds', 'SELECT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'INSERT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'UPDATE')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'DELETE')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_order_financials', 'INSERT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_order_financials', 'UPDATE')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_order_financials', 'DELETE')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.demo_release', 'INSERT')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.demo_release', 'UPDATE')
       OR has_table_privilege('chatbi_reader', 'ecommerce_demo.demo_release', 'DELETE')
       OR has_schema_privilege('chatbi_reader', 'ecommerce_demo', 'CREATE')
       OR has_database_privilege('chatbi_reader', current_database(), 'CREATE') THEN
        RAISE EXCEPTION 'chatbi_reader is missing SELECT-only grants or has an unexpected write privilege.';
    END IF;
    RAISE NOTICE 'Demo seed verification passed.';
END $$;

SELECT 'customers' AS table_name, COUNT(*) AS row_count FROM ecommerce_demo.customers
UNION ALL SELECT 'products', COUNT(*) FROM ecommerce_demo.products
UNION ALL SELECT 'orders', COUNT(*) FROM ecommerce_demo.orders
UNION ALL SELECT 'order_items', COUNT(*) FROM ecommerce_demo.order_items
UNION ALL SELECT 'refunds', COUNT(*) FROM ecommerce_demo.refunds
ORDER BY table_name;

SELECT
    COUNT(DISTINCT order_id) AS valid_order_count,
    SUM(line_amount)::numeric(16,2) AS sales_amount_cny,
    SUM(confirmed_refund_amount)::numeric(16,2) AS confirmed_refund_amount_cny,
    SUM(net_sales_amount)::numeric(16,2) AS net_sales_amount_cny,
    ROUND(SUM(net_sales_amount) / NULLIF(COUNT(DISTINCT order_id), 0), 2) AS average_order_value_cny,
    SUM(contribution_profit)::numeric(16,2) AS contribution_profit_cny
FROM ecommerce_demo.v_valid_item_financials;

SELECT sales_region, SUM(net_sales_amount)::numeric(16,2) AS net_sales_amount_cny
FROM ecommerce_demo.v_valid_item_financials
GROUP BY sales_region
ORDER BY net_sales_amount_cny DESC;

SELECT
    has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'SELECT') AS can_select_approved_view,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_order_financials', 'SELECT') AS can_select_order_view,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.demo_release', 'SELECT') AS can_select_demo_release_metadata,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.orders', 'SELECT') AS can_select_raw_orders,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'INSERT') AS can_insert,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_order_financials', 'INSERT') AS can_insert_order_view,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.demo_release', 'INSERT') AS can_insert_metadata,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'UPDATE') AS can_update,
    has_table_privilege('chatbi_reader', 'ecommerce_demo.v_valid_item_financials', 'DELETE') AS can_delete,
    has_schema_privilege('chatbi_reader', 'ecommerce_demo', 'CREATE') AS can_create_schema_objects;

-- Expected table counts:
-- customers 800, products 72, orders 4800, order_items 7760, refunds 776.
-- Expected annual values:
-- valid orders 4378, sales 10795909.98, successful refunds 621914.42,
-- net sales 10173995.56, AOV 2323.89, contribution profit 4155731.44.
