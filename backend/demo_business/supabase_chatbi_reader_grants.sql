-- Run in the Supabase SQL Editor as the project database owner (postgres).
-- This keeps the shared demo reader read-only and grants only the approved views
-- and dataset release metadata required by ChatBI's public demo experience.

ALTER ROLE chatbi_reader SET default_transaction_read_only = on;
ALTER ROLE chatbi_reader SET statement_timeout = '5s';
ALTER ROLE chatbi_reader SET lock_timeout = '1s';
ALTER ROLE chatbi_reader SET search_path = pg_catalog, ecommerce_demo;

REVOKE ALL PRIVILEGES ON DATABASE postgres FROM chatbi_reader;
GRANT CONNECT ON DATABASE postgres TO chatbi_reader;

REVOKE ALL ON SCHEMA ecommerce_demo FROM PUBLIC;
REVOKE ALL ON SCHEMA ecommerce_demo FROM chatbi_reader;
GRANT USAGE ON SCHEMA ecommerce_demo TO chatbi_reader;

REVOKE ALL ON ALL TABLES IN SCHEMA ecommerce_demo FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA ecommerce_demo FROM chatbi_reader;
GRANT SELECT ON ecommerce_demo.demo_release,
                ecommerce_demo.v_valid_item_financials,
                ecommerce_demo.v_valid_order_financials
TO chatbi_reader;
