"""Read-only integration checks for the SQL demo database and reference results."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from init_demo_business import calculate_expected, generate_rows, load_root_env


def main() -> None:
    load_root_env()
    url = os.environ.get("DEMO_BUSINESS_DATABASE_URL", "").strip()
    if not url:
        raise SystemExit("未设置 DEMO_BUSINESS_DATABASE_URL；请使用只读账号运行。")
    if not url.startswith(("postgresql://", "postgresql+psycopg://", "postgres://")):
        raise SystemExit("DEMO_BUSINESS_DATABASE_URL 必须是 PostgreSQL 只读连接。")
    if "chatbi_demo_reader" not in url:
        raise SystemExit("验证必须使用 chatbi_demo_reader 只读账号。")
    admin_url = os.environ.get("DEMO_BUSINESS_ADMIN_DATABASE_URL", "").strip()
    if not admin_url:
        raise SystemExit("验证原始表行数和外键需要设置独立的 DEMO_BUSINESS_ADMIN_DATABASE_URL。")

    engine = create_engine(
        url.replace("postgres://", "postgresql+psycopg://", 1).replace("postgresql://", "postgresql+psycopg://", 1),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3, "options": "-c default_transaction_read_only=on -c statement_timeout=5000"},
    )
    expected = calculate_expected(generate_rows())
    admin_engine = create_engine(
        admin_url.replace("postgres://", "postgresql+psycopg://", 1).replace("postgresql://", "postgresql+psycopg://", 1),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )
    try:
        with engine.connect() as connection:
            identity = connection.execute(text("SELECT current_database(), current_user, current_setting('transaction_read_only')")).one()
            assert identity[1] == "chatbi_demo_reader", "连接角色不匹配"
            assert identity[2] == "on", "事务没有以只读模式连接"

            with admin_engine.connect() as admin_connection:
                table_names = ["customers", "products", "orders", "order_items", "refunds"]
                counts = {name: admin_connection.execute(text(f"SELECT count(*) FROM ecommerce_demo.{name}")).scalar_one() for name in table_names}
                for name, count in counts.items():
                    assert count == expected["rows"][name], f"{name} 行数不匹配：实际 {count}，预期 {expected['rows'][name]}"

            sql_totals = """SELECT COUNT(*) AS valid_order_count,
                       SUM(sales_amount)::numeric(16,2) AS sales_amount,
                       SUM(refund_amount)::numeric(16,2) AS refund_amount,
                       SUM(net_sales_amount)::numeric(16,2) AS net_sales_amount,
                       SUM(contribution_profit)::numeric(16,2) AS contribution_profit
                FROM ecommerce_demo.v_valid_order_financials"""
            totals = connection.execute(text(sql_totals)).mappings().one()
            got_totals = {
                "valid_order_count": totals["valid_order_count"],
                "sales_amount_cny": str(totals["sales_amount"]),
                "confirmed_refund_amount_cny": str(totals["refund_amount"]),
                "net_sales_amount_cny": str(totals["net_sales_amount"]),
                "contribution_profit_cny": str(totals["contribution_profit"]),
            }
            for key, actual in got_totals.items():
                assert str(actual) == str(expected[key]), f"{key} 不匹配：实际 {actual}，预期 {expected[key]}"

            sql_regions = """SELECT sales_region, SUM(net_sales_amount)::numeric(16,2) AS net_sales_amount
                FROM ecommerce_demo.v_valid_order_financials
                GROUP BY sales_region ORDER BY sales_region"""
            regions = {row["sales_region"]: str(row["net_sales_amount"]) for row in connection.execute(text(sql_regions)).mappings()}
            assert regions == expected["net_sales_by_region_cny"], "区域净销售额与确定性参考结果不一致"

            sql_integrity = """SELECT
                (SELECT count(*) FROM ecommerce_demo.orders o LEFT JOIN ecommerce_demo.customers c USING (customer_id) WHERE c.customer_id IS NULL) AS orders_without_customer,
                (SELECT count(*) FROM ecommerce_demo.order_items i LEFT JOIN ecommerce_demo.orders o USING (order_id) WHERE o.order_id IS NULL) AS items_without_order,
                (SELECT count(*) FROM ecommerce_demo.order_items i LEFT JOIN ecommerce_demo.products p USING (product_id) WHERE p.product_id IS NULL) AS items_without_product,
                (SELECT count(*) FROM ecommerce_demo.refunds r LEFT JOIN ecommerce_demo.order_items i ON i.order_id = r.order_id AND i.order_item_id = r.order_item_id WHERE i.order_item_id IS NULL) AS refunds_without_item"""
            with admin_engine.connect() as admin_connection:
                integrity = admin_connection.execute(text(sql_integrity)).mappings().one()
            assert all(value == 0 for value in integrity.values()), f"发现悬空引用：{dict(integrity)}"

            try:
                connection.execute(text("SELECT count(*) FROM ecommerce_demo.orders")).scalar_one()
            except DBAPIError:
                raw_table_select_denied = True
                connection.rollback()
            else:
                raw_table_select_denied = False
            assert raw_table_select_denied, "只读问数账号不应直接读取原始订单表"

            denied: list[str] = []
            unsafe_commands = {
                "INSERT": "INSERT INTO ecommerce_demo.demo_release (release_key, dataset_version, random_seed, data_start, data_end, generated_at, row_counts, metric_definitions) VALUES ('write_probe', 'x', 0, DATE '2025-01-01', DATE '2025-01-01', now(), '{}'::jsonb, '{}'::jsonb)",
                "UPDATE": "UPDATE ecommerce_demo.demo_release SET dataset_version = 'write_probe' WHERE release_key = 'ecommerce_demo_v1'",
                "DELETE": "DELETE FROM ecommerce_demo.demo_release WHERE release_key = 'ecommerce_demo_v1'",
                "CREATE": "CREATE TABLE ecommerce_demo._read_only_probe (id integer)",
                "DROP": "DROP TABLE ecommerce_demo.demo_release",
            }
            for name, statement in unsafe_commands.items():
                try:
                    with connection.begin_nested():
                        connection.exec_driver_sql(statement)
                except DBAPIError:
                    denied.append(name)
            assert set(denied) == set(unsafe_commands), f"只读账号未拒绝所有写操作：拒绝了 {denied}"

            print("只读数据库验收通过。")
            print(f"身份：database={identity[0]}, role={identity[1]}, transaction_read_only={identity[2]}")
            print("实际执行的年度汇总 SQL：\n" + sql_totals)
            print("SQL 实际结果：" + json.dumps(got_totals, ensure_ascii=False, sort_keys=True))
            print("SQL 与确定性生成器参考结果一致；区域 SQL 结果一致。")
            print("实际行数：" + json.dumps(counts, ensure_ascii=False, sort_keys=True))
            print("外键悬空检查：" + json.dumps(dict(integrity), ensure_ascii=False, sort_keys=True))
            print("只读拒绝操作：" + ", ".join(denied))
            print("原始订单表 SELECT：已拒绝；问数只访问授权语义视图。")
    finally:
        engine.dispose()
        admin_engine.dispose()


if __name__ == "__main__":
    main()
