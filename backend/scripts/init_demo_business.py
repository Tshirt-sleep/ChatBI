"""Initialize the isolated synthetic e-commerce database and seed release v1.

This script is intentionally explicit and additive: it never truncates or drops
data. Re-running it recreates the idempotent schema and inserts stable IDs with
ON CONFLICT DO NOTHING.
"""

from __future__ import annotations

import json
import os
import random
import sys
import argparse
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = ROOT / "demo_business" / "schema.sql"
SCHEMA = "ecommerce_demo"
READER_ROLE = "chatbi_demo_reader"
SEED = 20261214
VERSION = "ecommerce-demo-v1"
START = date(2025, 1, 1)
END = date(2025, 12, 31)
REGIONS = ["华东", "华南", "华北", "华中", "西南", "西北", "东北"]
CHANNELS = ["online_store", "marketplace", "live_commerce", "offline_store"]
CATEGORIES = ["数码配件", "服饰箱包", "家居生活", "运动户外", "个护美妆", "食品饮料"]


def required_env(key: str) -> str:
    value = os.environ.get(key, "").strip()
    if not value or "CHANGE_ME" in value or "<" in value:
        raise SystemExit(f"缺少有效环境变量 {key}；请先按 README 设置独立演示库凭据。")
    return value


def database_identity(dsn: str) -> tuple[str, int, str] | None:
    from sqlalchemy.engine import make_url

    normalized = dsn.replace("postgres://", "postgresql+psycopg://", 1).replace("postgresql://", "postgresql+psycopg://", 1)
    parsed = make_url(normalized)
    if not parsed.drivername.startswith("postgresql"):
        return None
    host = (parsed.host or "").lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        host = "loopback"
    return host, parsed.port or 5432, parsed.database or ""


def money(value: Decimal | float | int) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def generate_rows() -> dict[str, list[dict]]:
    rng = random.Random(SEED)
    customers: list[dict] = []
    customer_types = ["new", "returning", "enterprise"]
    type_weights = [0.54, 0.38, 0.08]
    for i in range(1, 801):
        registered = datetime(2023, 1, 1, tzinfo=timezone.utc) + timedelta(days=rng.randrange(730), minutes=rng.randrange(1440))
        customers.append({
            "customer_id": f"CUS{i:05d}",
            "customer_type": rng.choices(customer_types, weights=type_weights, k=1)[0],
            "registered_at": registered,
            "home_region": rng.choices(REGIONS, weights=[26, 17, 17, 12, 11, 8, 9], k=1)[0],
        })

    products: list[dict] = []
    product_catalog: dict[str, dict] = {}
    brands = ["青屿", "北辰", "禾木", "行知", "云栖", "拾光"]
    for i in range(1, 73):
        category = CATEGORIES[(i - 1) % len(CATEGORIES)]
        base = Decimal(str(rng.randint(35, 1800))).quantize(Decimal("0.01"))
        cost = money(base * Decimal(str(rng.uniform(0.34, 0.68))))
        product = {
            "product_id": f"PRD{i:04d}", "product_name": f"{category}{(i - 1) // len(CATEGORIES) + 1:02d}款",
            "category": category, "brand": brands[(i - 1) % len(brands)], "catalog_unit_cost": cost,
        }
        products.append(product)
        product_catalog[product["product_id"]] = product

    # Guarantee broad date coverage while varying daily order volumes and seasonality.
    dates: list[date] = []
    current = START
    while current <= END:
        month_factor = {1: .95, 2: .78, 3: .98, 4: 1.0, 5: 1.04, 6: 1.20, 7: 1.02, 8: .96, 9: 1.05, 10: 1.12, 11: 1.48, 12: 1.32}[current.month]
        weekday_factor = 1.10 if current.weekday() >= 5 else 1.0
        dates.extend([current] * max(3, round(14 * month_factor * weekday_factor)))
        current += timedelta(days=1)
    rng.shuffle(dates)
    dates = dates[:4800]
    dates.sort()

    orders: list[dict] = []
    order_items: list[dict] = []
    refunds: list[dict] = []
    region_weights = [26, 17, 17, 12, 11, 8, 9]
    channel_weights = {
        "华东": [0.42, 0.31, 0.14, 0.13], "华南": [0.32, 0.30, 0.23, 0.15],
        "华北": [0.34, 0.31, 0.16, 0.19], "华中": [0.30, 0.29, 0.20, 0.21],
        "西南": [0.29, 0.28, 0.28, 0.15], "西北": [0.32, 0.30, 0.18, 0.20],
        "东北": [0.30, 0.28, 0.17, 0.25],
    }
    status_weights = [("pending_payment", .025), ("cancelled", .045), ("closed", .015), ("paid", .12), ("shipped", .19), ("completed", .605)]
    item_id_number = 0

    for index, order_day in enumerate(dates, start=1):
        order_id = f"ORD2025-{index:06d}"
        region = rng.choices(REGIONS, weights=region_weights, k=1)[0]
        channel = rng.choices(CHANNELS, weights=channel_weights[region], k=1)[0]
        customer = rng.choice(customers)
        order_time = datetime.combine(order_day, time(rng.randrange(8, 23), rng.randrange(60), rng.randrange(60)), tzinfo=timezone.utc)
        initial_status = rng.choices([x[0] for x in status_weights], weights=[x[1] for x in status_weights], k=1)[0]
        paid_at = None if initial_status in {"pending_payment", "cancelled"} or (initial_status == "closed" and rng.random() < .45) else order_time + timedelta(minutes=rng.randrange(1, 90))
        line_count = rng.choices([1, 2, 3, 4], weights=[.56, .29, .12, .03], k=1)[0]
        order_line_items: list[dict] = []
        for line_number in range(1, line_count + 1):
            item_id_number += 1
            product = rng.choice(products)
            quantity = rng.choices([1, 2, 3, 4], weights=[.68, .21, .085, .025], k=1)[0]
            price = money(product["catalog_unit_cost"] * Decimal(str(rng.uniform(1.45, 2.80))))
            subtotal = price * quantity
            discount = money(subtotal * Decimal(str(rng.uniform(0, .18)))) if rng.random() < .46 else Decimal("0.00")
            discount = min(discount, subtotal)
            channel_rate = {"online_store": .025, "marketplace": .065, "live_commerce": .085, "offline_store": .012}[channel]
            line_amount = subtotal - discount
            item = {
                "order_item_id": f"OI-{index:06d}-{line_number:02d}", "order_id": order_id,
                "line_number": line_number, "product_id": product["product_id"], "quantity": quantity,
                "unit_price": price, "discount_amount": discount,
                "unit_cost_at_sale": product["catalog_unit_cost"],
                "platform_fee": money(line_amount * Decimal(str(channel_rate))),
                "fulfillment_cost": money(Decimal(rng.randint(350, 1650)) / 100 + Decimal(quantity - 1) * Decimal("2.50")),
                "marketing_cost": money(line_amount * Decimal(str(rng.uniform(.005, .045)))) if rng.random() < .55 else Decimal("0.00"),
            }
            order_line_items.append(item)

        succeeded_refund_count = 0
        refunded_all_items = initial_status == "closed" and False
        if initial_status in {"paid", "shipped", "completed"}:
            if rng.random() < .028:
                refunded_all_items = True
            elif rng.random() < .13:
                selected = rng.choice(order_line_items)
                candidates = [selected]
                ratio = Decimal(str(rng.uniform(.18, .72)))
                refund_amount = money((selected["unit_price"] * selected["quantity"] - selected["discount_amount"]) * ratio)
                refund_amount = max(Decimal("0.01"), min(refund_amount, selected["unit_price"] * selected["quantity"] - selected["discount_amount"]))
                state = rng.choices(["succeeded", "pending", "rejected"], weights=[.78, .14, .08], k=1)[0]
                refunds.append({
                    "refund_id": f"RFD-{index:06d}-01", "order_id": order_id, "order_item_id": selected["order_item_id"],
                    "refund_time": min(order_time + timedelta(days=rng.randrange(1, 22)), datetime.combine(END, time.max, tzinfo=timezone.utc)), "refund_status": state,
                    "refund_amount": refund_amount, "reason": rng.choice(["尺寸不合", "商品差异", "重复下单", "物流问题", "其他"]),
                })
                succeeded_refund_count = int(state == "succeeded")
            if refunded_all_items:
                for item in order_line_items:
                    amount = item["unit_price"] * item["quantity"] - item["discount_amount"]
                    refunds.append({
                        "refund_id": f"RFD-{index:06d}-{item['line_number']:02d}", "order_id": order_id,
                        "order_item_id": item["order_item_id"], "refund_time": min(order_time + timedelta(days=rng.randrange(1, 22)), datetime.combine(END, time.max, tzinfo=timezone.utc)),
                        "refund_status": "succeeded", "refund_amount": amount, "reason": "整单退款",
                    })
                succeeded_refund_count = len(order_line_items)

        final_status = initial_status
        if succeeded_refund_count:
            final_status = "refunded" if refunded_all_items else "partially_refunded"
        if final_status not in {"pending_payment", "cancelled"} and paid_at is None:
            paid_at = order_time + timedelta(minutes=rng.randrange(1, 90))
        orders.append({
            "order_id": order_id, "order_time": order_time, "order_date": order_day,
            "order_status": final_status, "customer_id": customer["customer_id"],
            "sales_channel": channel, "sales_region": region, "paid_at": paid_at,
        })
        order_items.extend(order_line_items)

    return {"customers": customers, "products": products, "orders": orders, "order_items": order_items, "refunds": refunds}


INSERTS = {
    "customers": """INSERT INTO ecommerce_demo.customers (customer_id, customer_type, registered_at, home_region) VALUES (:customer_id, :customer_type, :registered_at, :home_region) ON CONFLICT (customer_id) DO NOTHING""",
    "products": """INSERT INTO ecommerce_demo.products (product_id, product_name, category, brand, catalog_unit_cost) VALUES (:product_id, :product_name, :category, :brand, :catalog_unit_cost) ON CONFLICT (product_id) DO NOTHING""",
    "orders": """INSERT INTO ecommerce_demo.orders (order_id, order_time, order_date, order_status, customer_id, sales_channel, sales_region, paid_at) VALUES (:order_id, :order_time, :order_date, :order_status, :customer_id, :sales_channel, :sales_region, :paid_at) ON CONFLICT (order_id) DO NOTHING""",
    "order_items": """INSERT INTO ecommerce_demo.order_items (order_item_id, order_id, line_number, product_id, quantity, unit_price, discount_amount, unit_cost_at_sale, platform_fee, fulfillment_cost, marketing_cost) VALUES (:order_item_id, :order_id, :line_number, :product_id, :quantity, :unit_price, :discount_amount, :unit_cost_at_sale, :platform_fee, :fulfillment_cost, :marketing_cost) ON CONFLICT (order_item_id) DO NOTHING""",
    "refunds": """INSERT INTO ecommerce_demo.refunds (refund_id, order_id, order_item_id, refund_time, refund_status, refund_amount, reason) VALUES (:refund_id, :order_id, :order_item_id, :refund_time, :refund_status, :refund_amount, :reason) ON CONFLICT (refund_id) DO NOTHING""",
}


def provision_reader(admin_dsn: str, password: str) -> None:
    import psycopg
    from psycopg import sql

    psycopg_dsn = admin_dsn.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(psycopg_dsn, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (READER_ROLE,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(READER_ROLE)))
        conn.execute(
            # PostgreSQL utility statements such as ALTER ROLE do not accept
            # bind parameters for PASSWORD. Compose the value as a safely
            # escaped SQL literal instead of interpolating raw text.
            sql.SQL("ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}").format(
                sql.Identifier(READER_ROLE), sql.Literal(password),
            ),
        )
        memberships = conn.execute("""
            SELECT granted.rolname
            FROM pg_auth_members membership
            JOIN pg_roles granted ON granted.oid = membership.roleid
            WHERE membership.member = (SELECT oid FROM pg_roles WHERE rolname = %s)
        """, (READER_ROLE,)).fetchall()
        for (granted_role,) in memberships:
            conn.execute(sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(granted_role), sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("ALTER ROLE {} SET search_path = pg_catalog, ecommerce_demo").format(sql.Identifier(READER_ROLE)))
        db_name = conn.execute("SELECT current_database()").fetchone()[0]
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON DATABASE {} FROM PUBLIC").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON DATABASE {} FROM {}").format(sql.Identifier(db_name), sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(db_name), sql.Identifier(READER_ROLE)))
        namespaces = conn.execute("SELECT nspname FROM pg_namespace WHERE nspname <> 'information_schema' AND nspname NOT LIKE 'pg_%'").fetchall()
        for (namespace,) in namespaces:
            if namespace == SCHEMA:
                continue
            identifier = sql.Identifier(namespace)
            conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(identifier))
            conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(identifier, sql.Identifier(READER_ROLE)))
            conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(identifier, sql.Identifier(READER_ROLE)))
            conn.execute(sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM {}").format(identifier, sql.Identifier(READER_ROLE)))
            conn.execute(sql.SQL("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA {} FROM {}").format(identifier, sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(SCHEMA)))
        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(sql.Identifier(SCHEMA), sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM PUBLIC").format(sql.Identifier(SCHEMA)))
        conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(sql.Identifier(SCHEMA), sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(SCHEMA), sql.Identifier(READER_ROLE)))
        conn.execute(sql.SQL("GRANT SELECT ON {}.demo_release, {}.v_valid_item_financials, {}.v_valid_order_financials TO {}").format(
            sql.Identifier(SCHEMA), sql.Identifier(SCHEMA), sql.Identifier(SCHEMA), sql.Identifier(READER_ROLE),
        ))
        conn.execute(sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} REVOKE SELECT ON TABLES FROM {}").format(
            sql.Identifier(SCHEMA), sql.Identifier(READER_ROLE),
        ))


def initialize() -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    admin_dsn = required_env("DEMO_BUSINESS_ADMIN_DATABASE_URL")
    reader_password = required_env("DEMO_BUSINESS_READER_PASSWORD")
    reader_dsn = os.environ.get("DEMO_BUSINESS_DATABASE_URL", "").strip()
    parsed_reader = make_url(reader_dsn) if reader_dsn else None
    if parsed_reader and parsed_reader.username != READER_ROLE:
        raise SystemExit(f"DEMO_BUSINESS_DATABASE_URL 必须使用只读账号 {READER_ROLE}。")
    app_dsn = os.environ.get("DATABASE_URL", "").strip()
    if app_dsn and database_identity(admin_dsn) == database_identity(app_dsn):
        raise SystemExit("初始化已拒绝：演示业务库管理员连接与 DATABASE_URL 指向同一 PostgreSQL 数据库。请先创建独立 chatbi_demo 数据库。")
    if reader_dsn and database_identity(admin_dsn) != database_identity(reader_dsn):
        raise SystemExit("初始化已拒绝：管理员连接与只读连接没有指向同一演示 PostgreSQL 数据库。")
    rows = generate_rows()
    if not SCHEMA_FILE.exists():
        raise SystemExit(f"找不到 schema 文件：{SCHEMA_FILE}")
    schema_sql = SCHEMA_FILE.read_text(encoding="utf-8")

    engine = create_engine(admin_dsn, pool_pre_ping=True, connect_args={"connect_timeout": 5})
    try:
        with engine.begin() as conn:
            # psycopg 3 supports a multi-statement script when prepare=False.
            raw = conn.connection.driver_connection
            raw.execute(schema_sql, prepare=False)
            for table in ("customers", "products", "orders", "order_items", "refunds"):
                conn.execute(text(INSERTS[table]), rows[table])
            definitions = {
                "sales_amount": "SUM(订单明细成交金额)=SUM(数量×单价-折扣)，未扣退款；仅统计有效订单。",
                "net_sales_amount": "销售额-已成功退款金额；仅统计有效订单。",
                "valid_order_count": "COUNT(DISTINCT 订单编号)，状态为已支付/已发货/已完成/部分退款/已退款；排除待付款/取消/关闭。",
                "average_order_value": "有效订单净销售额/有效订单数；订单去重。",
                "refund_amount": "仅汇总退款状态 succeeded 的退款流水；不与订单明细原始行直接多对多汇总。",
                "contribution_profit": "净销售额-销售成本-平台费-履约成本-营销费用；成本不因退款回收，属于模拟账本贡献利润口径。",
                "visitor_count": "未提供访客表。",
                "conversion_rate": "不提供；没有用户级访问与订单关联，避免用不可靠汇总比值冒充真实转化率。",
            }
            counts = {table: len(values) for table, values in rows.items()}
            conn.execute(text("""INSERT INTO ecommerce_demo.demo_release
                (release_key, dataset_version, random_seed, data_start, data_end, generated_at, row_counts, metric_definitions)
                VALUES ('ecommerce_demo_v1', :version, :seed, :start, :end, now(), CAST(:counts AS jsonb), CAST(:metrics AS jsonb))
                ON CONFLICT (release_key) DO NOTHING"""), {
                "version": VERSION, "seed": SEED, "start": START, "end": END,
                "counts": json.dumps(counts, ensure_ascii=False),
                "metrics": json.dumps(definitions, ensure_ascii=False),
            })
        provision_reader(admin_dsn, reader_password)
    finally:
        engine.dispose()

    print(f"已初始化独立电商演示库，版本 {VERSION}，日期范围 {START} 至 {END}。")
    print("生成行数：" + json.dumps({name: len(values) for name, values in rows.items()}, ensure_ascii=False, sort_keys=True))
    print("已创建/更新只读角色 chatbi_demo_reader；未打印连接串或凭据。")


def load_root_env() -> None:
    for env_file in (ROOT.parent / ".env", ROOT.parent / ".env.demo-business"):
        if not env_file.exists():
            continue
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def dry_run() -> None:
    rows = generate_rows()
    validate_rows(rows)
    result = calculate_expected(rows)
    result["in_memory_integrity"] = "passed"
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


def validate_rows(rows: dict[str, list[dict]]) -> None:
    customers = {item["customer_id"] for item in rows["customers"]}
    products = {item["product_id"] for item in rows["products"]}
    orders = {item["order_id"]: item for item in rows["orders"]}
    items = {item["order_item_id"]: item for item in rows["order_items"]}
    if len(orders) != len(rows["orders"]) or len(items) != len(rows["order_items"]):
        raise AssertionError("生成了重复主键")
    if any(item["customer_id"] not in customers for item in orders.values()):
        raise AssertionError("订单出现悬空客户外键")
    if any(item["order_id"] not in orders or item["product_id"] not in products for item in rows["order_items"]):
        raise AssertionError("订单明细出现悬空订单/商品外键")
    for refund in rows["refunds"]:
        item = items.get(refund["order_item_id"])
        if item is None or item["order_id"] != refund["order_id"]:
            raise AssertionError("退款出现不匹配的订单商品复合外键")
        if refund["refund_amount"] > item["unit_price"] * item["quantity"] - item["discount_amount"]:
            raise AssertionError("退款金额超过商品行成交金额")
    dates = [item["order_date"] for item in orders.values()]
    if min(dates) != START or max(dates) != END:
        raise AssertionError("订单数据没有覆盖要求的 2025 全年日期范围")


def calculate_expected(rows: dict[str, list[dict]]) -> dict:
    orders = {row["order_id"]: row for row in rows["orders"]}
    valid = {key for key, order in orders.items() if order["order_status"] in {"paid", "shipped", "completed", "partially_refunded", "refunded"}}
    refunds: dict[str, Decimal] = {}
    for refund in rows["refunds"]:
        if refund["refund_status"] == "succeeded":
            refunds[refund["order_item_id"]] = refunds.get(refund["order_item_id"], Decimal("0.00")) + refund["refund_amount"]
    products = {item["product_id"]: item for item in rows["products"]}
    sales = Decimal("0.00")
    refund_total = Decimal("0.00")
    cost_total = Decimal("0.00")
    platform = Decimal("0.00")
    fulfillment = Decimal("0.00")
    marketing = Decimal("0.00")
    region_sales: dict[str, Decimal] = {}
    for item in rows["order_items"]:
        if item["order_id"] not in valid:
            continue
        line_sales = item["unit_price"] * item["quantity"] - item["discount_amount"]
        line_refund = refunds.get(item["order_item_id"], Decimal("0.00"))
        order = orders[item["order_id"]]
        sales += line_sales
        refund_total += line_refund
        cost_total += item["unit_cost_at_sale"] * item["quantity"]
        platform += item["platform_fee"]
        fulfillment += item["fulfillment_cost"]
        marketing += item["marketing_cost"]
        region_sales[order["sales_region"]] = region_sales.get(order["sales_region"], Decimal("0.00")) + line_sales - line_refund
    net_sales = sales - refund_total
    profit = net_sales - cost_total - platform - fulfillment - marketing
    return {
        "release": VERSION,
        "seed": SEED,
        "date_range": f"{START} to {END}",
        "rows": {name: len(values) for name, values in rows.items()},
        "valid_order_count": len(valid),
        "sales_amount_cny": str(money(sales)),
        "confirmed_refund_amount_cny": str(money(refund_total)),
        "net_sales_amount_cny": str(money(net_sales)),
        "average_order_value_cny": str(money(net_sales / len(valid))),
        "contribution_profit_cny": str(money(profit)),
        "net_sales_by_region_cny": {key: str(money(value)) for key, value in sorted(region_sales.items())},
    }


if __name__ == "__main__":
    try:
        load_root_env()
        parser = argparse.ArgumentParser(description="Initialize or inspect the deterministic e-commerce SQL demo data.")
        parser.add_argument("--dry-run", action="store_true", help="Generate expected sample results locally without connecting to or modifying a database.")
        args = parser.parse_args()
        dry_run() if args.dry_run else initialize()
    except Exception as exc:
        print(f"初始化失败（敏感连接细节已省略）：{type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from None
