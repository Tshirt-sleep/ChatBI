"""Export the deterministic ChatBI ecommerce demo dataset for Supabase SQL Editor.

This creates SQL artifacts only; it does not connect to or modify any database.
The generated seed uses the same rows and schema as init_demo_business.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from init_demo_business import (
    END,
    SCHEMA,
    SCHEMA_FILE,
    SEED,
    START,
    VERSION,
    calculate_expected,
    generate_rows,
    validate_rows,
)

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "demo_business"

INSERT_COLUMNS = {
    "customers": ("customer_id", "customer_type", "registered_at", "home_region"),
    "products": ("product_id", "product_name", "category", "brand", "catalog_unit_cost"),
    "orders": ("order_id", "order_time", "order_date", "order_status", "customer_id", "sales_channel", "sales_region", "paid_at"),
    "order_items": ("order_item_id", "order_id", "line_number", "product_id", "quantity", "unit_price", "discount_amount", "unit_cost_at_sale", "platform_fee", "fulfillment_cost", "marketing_cost"),
    "refunds": ("refund_id", "order_id", "order_item_id", "refund_time", "refund_status", "refund_amount", "reason"),
}


def sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, datetime):
        return "'" + value.isoformat().replace("'", "''") + "'::timestamptz"
    if isinstance(value, date):
        return "'" + value.isoformat() + "'::date"
    return "'" + str(value).replace("'", "''") + "'"


def batched(items: list[dict], size: int = 300):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def render_seed(rows: dict[str, list[dict]]) -> str:
    lines = [
        "-- ChatBI ecommerce demo seed. Synthetic data only; generated from the fixed v1 seed.",
        "-- Run only in the intended Supabase BUSINESS database, not the ChatBI application database.",
        "-- Safe to rerun: stable primary keys use ON CONFLICT DO NOTHING.",
        "BEGIN;",
        SCHEMA_FILE.read_text(encoding="utf-8").rstrip(),
    ]
    for table, columns in INSERT_COLUMNS.items():
        col_sql = ", ".join(f'"{column}"' for column in columns)
        for group in batched(rows[table]):
            values_sql = ",\n".join(
                "(" + ", ".join(sql_literal(row[column]) for column in columns) + ")"
                for row in group
            )
            lines.append(
                f"INSERT INTO {SCHEMA}.{table} ({col_sql}) VALUES\n{values_sql}\n"
                f"ON CONFLICT DO NOTHING;"
            )
    definitions = {
        "sales_amount": "SUM(订单明细成交金额)=SUM(数量×单价-折扣)，未扣退款；仅统计有效订单。",
        "net_sales_amount": "销售额-已成功退款金额；仅统计有效订单。",
        "valid_order_count": "COUNT(DISTINCT 订单编号)，状态为已支付/已发货/已完成/部分退款/已退款；排除待付款/取消/关闭。",
        "average_order_value": "有效订单净销售额/有效订单数；订单去重。",
        "refund_amount": "仅汇总退款状态 succeeded 的退款流水；退款先按商品行聚合。",
        "contribution_profit": "净销售额-销售成本-平台费-履约成本-营销费用；模拟账本贡献利润口径。",
        "visitor_count": "未提供访客表。",
        "conversion_rate": "不提供；没有用户级访问与订单关联。",
    }
    counts = {table: len(values) for table, values in rows.items()}
    release_values = (
        "'ecommerce_demo_v1', " + sql_literal(VERSION) + f", {SEED}, "
        + sql_literal(START) + "::date, " + sql_literal(END) + "::date, now(), "
        + sql_literal(json.dumps(counts, ensure_ascii=False)) + "::jsonb, "
        + sql_literal(json.dumps(definitions, ensure_ascii=False)) + "::jsonb"
    )
    lines.append(
        "INSERT INTO ecommerce_demo.demo_release "
        "(release_key, dataset_version, random_seed, data_start, data_end, generated_at, row_counts, metric_definitions) "
        f"VALUES ({release_values}) ON CONFLICT (release_key) DO NOTHING;"
    )
    lines.extend([
        "COMMIT;",
        "",
        "-- Recommended ChatBI relation: ecommerce_demo.v_valid_item_financials",
        "-- It is item-grain and provides order_date, sales_region, sales_channel, category, product_name,",
        "-- line_amount, net_sales_amount, confirmed_refund_amount, contribution_profit, and order_id.",
        "-- The ChatBI connection should use a dedicated read-only login granted SELECT only on this view.",
    ])
    return "\n\n".join(lines) + "\n"


def render_reader_grants() -> str:
    return r"""-- Run via psql as the Supabase project database owner, after the seed completes.
-- psql's \password command prompts twice without echoing or storing the password in this file.
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chatbi_reader') AS chatbi_reader_exists \gset
\if :chatbi_reader_exists
\echo chatbi_reader already exists; keeping its current password.
\else
BEGIN;
CREATE ROLE chatbi_reader LOGIN
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
\password chatbi_reader
COMMIT;
\endif
ALTER ROLE chatbi_reader SET default_transaction_read_only = on;
ALTER ROLE chatbi_reader SET statement_timeout = '5s';
ALTER ROLE chatbi_reader SET lock_timeout = '1s';
ALTER ROLE chatbi_reader SET search_path = pg_catalog, ecommerce_demo;
REVOKE ALL PRIVILEGES ON DATABASE postgres FROM chatbi_reader;
GRANT CONNECT ON DATABASE postgres TO chatbi_reader;
REVOKE ALL ON SCHEMA ecommerce_demo FROM chatbi_reader;
REVOKE ALL ON SCHEMA ecommerce_demo FROM PUBLIC;
GRANT USAGE ON SCHEMA ecommerce_demo TO chatbi_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA ecommerce_demo FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA ecommerce_demo FROM chatbi_reader;
GRANT SELECT ON ecommerce_demo.demo_release,
    ecommerce_demo.v_valid_item_financials,
    ecommerce_demo.v_valid_order_financials
TO chatbi_reader;
"""


def render_setup_driver() -> str:
    return """-- psql driver: run from any directory with psql -f this file.
-- Seed is committed before role creation; if role setup is interrupted, rerunning is safe.
\\set ON_ERROR_STOP on
\\ir supabase_ecommerce_demo_seed.sql
\\ir supabase_chatbi_reader_role.psql
\\ir supabase_ecommerce_demo_verify.sql
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Create Supabase SQL artifacts without connecting to a database.")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()
    rows = generate_rows()
    validate_rows(rows)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    seed_path = args.output_dir / "supabase_ecommerce_demo_seed.sql"
    grants_path = args.output_dir / "supabase_chatbi_reader_role.psql"
    driver_path = args.output_dir / "supabase_ecommerce_demo_setup.psql"
    seed_path.write_text(render_seed(rows), encoding="utf-8")
    grants_path.write_text(render_reader_grants(), encoding="utf-8")
    driver_path.write_text(render_setup_driver(), encoding="utf-8")
    print(json.dumps({
        "seed_file": str(seed_path),
        "reader_role_file": str(grants_path),
        "setup_driver": str(driver_path),
        "expected": calculate_expected(rows),
        "generated_sql_bytes": seed_path.stat().st_size,
        "note": "SQL artifacts generated locally; no database connection or modification was made.",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Supabase SQL 导出失败：{type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from None
