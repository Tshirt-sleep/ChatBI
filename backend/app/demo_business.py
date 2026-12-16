from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings


DEMO_SCHEMA = "ecommerce_demo"
READER_ROLE = "chatbi_demo_reader"
EXPECTED_TABLES = {"customers", "products", "orders", "order_items", "refunds", "demo_release"}
EXPECTED_VIEWS = {"v_item_financials", "v_valid_item_financials", "v_order_financials", "v_valid_order_financials", "v_daily_business_metrics"}


def _normalized_url(url: str) -> str:
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


@lru_cache(maxsize=1)
def _engine(url: str) -> Engine:
    return create_engine(
        _normalized_url(url),
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=0,
        pool_timeout=3,
        connect_args={
            "connect_timeout": 3,
            "options": "-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000",
            "application_name": "chatbi_demo_metadata",
        },
    )


def _status(status: str, message: str, **extra: Any) -> dict[str, Any]:
    return {
        "name": "电商 SQL 演示库",
        "source_type": "business_demo_postgresql",
        "demo": True,
        "simulated": True,
        "read_only": True,
        "status": status,
        "message": message,
        "schema": DEMO_SCHEMA,
        "tables": [],
        **extra,
    }


def _database_identity(url: str) -> tuple[str, int, str] | None:
    try:
        parsed = make_url(_normalized_url(url))
    except Exception:
        return None
    if not parsed.drivername.startswith("postgresql"):
        return None
    host = (parsed.host or "").lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        host = "loopback"
    return host, parsed.port or 5432, parsed.database or ""


def _has_privilege(connection, relation: str, privilege: str) -> bool:
    return bool(connection.execute(
        text("SELECT has_table_privilege(current_user, :relation, :privilege)"),
        {"relation": f"{DEMO_SCHEMA}.{relation}", "privilege": privilege},
    ).scalar())


def get_demo_business_source() -> dict[str, Any]:
    url = (settings.demo_business_database_url or "").strip()
    if not url:
        return _status(
            "not_configured",
            "尚未配置独立演示业务库。设置服务端 DEMO_BUSINESS_DATABASE_URL 并重启 API。",
        )
    if not url.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
        return _status("configuration_error", "演示业务库必须使用 PostgreSQL 连接配置。请检查服务端 DEMO_BUSINESS_DATABASE_URL。")
    if _database_identity(url) == _database_identity(settings.normalized_database_url):
        return _status("configuration_error", "演示业务库连接与 ChatBI 应用数据库指向同一个 PostgreSQL 数据库。请配置独立的业务数据库。")

    try:
        engine = _engine(url)
        with engine.connect() as connection:
            base = connection.execute(text("""
                SELECT current_database() AS database_name,
                       current_user AS role_name,
                       current_setting('transaction_read_only') = 'on' AS transaction_read_only,
                       to_regnamespace(:schema) IS NOT NULL AS schema_exists,
                       has_database_privilege(current_user, current_database(), 'CREATE') AS database_create,
                       has_database_privilege(current_user, current_database(), 'TEMP') AS database_temp,
                       EXISTS (SELECT 1 FROM pg_auth_members WHERE member = (SELECT oid FROM pg_roles WHERE rolname = current_user)) AS has_role_memberships,
                       EXISTS (
                           SELECT 1 FROM pg_namespace n
                           WHERE n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg_%'
                             AND has_schema_privilege(current_user, n.oid, 'CREATE')
                       ) AS has_any_user_schema_create
            """), {"schema": DEMO_SCHEMA}).mappings().one()
            if not base["schema_exists"]:
                return _status(
                    "schema_not_initialized",
                    "数据库已连接，但找不到 ecommerce_demo schema。请使用独立演示库管理员连接运行初始化/seed 脚本。",
                    database_name=base["database_name"],
                )

            schema_usage = bool(connection.execute(text("SELECT has_schema_privilege(current_user, :schema, 'USAGE')"), {"schema": DEMO_SCHEMA}).scalar())
            if not schema_usage:
                return _status("permission_error", "演示库已连接，但只读账号缺少 ecommerce_demo schema 的 USAGE 权限。请运行初始化/授权脚本。", database_name=base["database_name"])

            inspector = inspect(connection)
            table_names = set(inspector.get_table_names(schema=DEMO_SCHEMA))
            view_names = set(inspector.get_view_names(schema=DEMO_SCHEMA))
            if not EXPECTED_TABLES.issubset(table_names) or not EXPECTED_VIEWS.issubset(view_names):
                return _status(
                    "schema_not_initialized",
                    "数据库已连接，但演示 schema 或数据版本尚未完整初始化。请在独立演示库运行初始化/seed 脚本。",
                    database_name=base["database_name"],
                    tables=[],
                )

            role_name = str(base["role_name"])
            role = connection.execute(text("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = :role"), {"role": role_name}).mappings().one()
            schema_create = bool(connection.execute(text("SELECT has_schema_privilege(current_user, :schema, 'CREATE')"), {"schema": DEMO_SCHEMA}).scalar())
            objects = sorted(table_names | view_names)
            write_privileges = [priv for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")]
            writable_objects = [f"{name}:{priv.lower()}" for name in objects for priv in write_privileges if _has_privilege(connection, name, priv)]
            unreadable_objects = [name for name in objects if not _has_privilege(connection, name, "SELECT")]
            unsafe_role = (
                role_name != READER_ROLE
                or not base["transaction_read_only"]
                or bool(base["database_create"])
                or bool(base["database_temp"])
                or bool(base["has_role_memberships"])
                or bool(base["has_any_user_schema_create"])
                or schema_create
                or bool(role["rolsuper"])
                or bool(role["rolcreatedb"])
                or bool(role["rolcreaterole"])
                or bool(writable_objects)
                or bool(unreadable_objects)
            )
            if unsafe_role:
                return _status(
                    "permission_error",
                    "演示库可连接，但当前账号未通过只读权限检查。请运行授权脚本创建/修复 chatbi_demo_reader；页面不会展示未验证的连接。",
                    database_name=base["database_name"],
                )

            release = connection.execute(text("""
                SELECT dataset_version, random_seed, data_start, data_end, generated_at, row_counts, metric_definitions
                FROM ecommerce_demo.demo_release WHERE release_key = 'ecommerce_demo_v1'
            """)).mappings().first()
            if release is None:
                return _status("schema_not_initialized", "schema 已创建，但尚无演示数据版本。请运行演示数据 seed 脚本。", database_name=base["database_name"])

            tables: list[dict[str, Any]] = []
            for name in sorted(objects):
                is_view = name in view_names
                columns_info = inspector.get_columns(name, schema=DEMO_SCHEMA)
                primary = set(inspector.get_pk_constraint(name, schema=DEMO_SCHEMA).get("constrained_columns") or []) if not is_view else set()
                unique = inspector.get_unique_constraints(name, schema=DEMO_SCHEMA) if not is_view else []
                foreign_keys = inspector.get_foreign_keys(name, schema=DEMO_SCHEMA) if not is_view else []
                indexes = inspector.get_indexes(name, schema=DEMO_SCHEMA) if not is_view else []
                foreign_columns: dict[str, list[dict[str, Any]]] = {}
                for fk in foreign_keys:
                    for col, remote in zip(fk.get("constrained_columns") or [], fk.get("referred_columns") or []):
                        foreign_columns.setdefault(col, []).append({
                            "schema": fk.get("referred_schema") or DEMO_SCHEMA,
                            "table": fk.get("referred_table"),
                            "column": remote,
                        })
                columns = []
                for column in columns_info:
                    columns.append({
                        "name": column["name"],
                        "data_type": str(column["type"]),
                        "nullable": bool(column.get("nullable", True)),
                        "primary_key": column["name"] in primary,
                        "foreign_keys": foreign_columns.get(column["name"], []),
                        "comment": column.get("comment"),
                    })
                tables.append({
                    "name": name,
                    "kind": "view" if is_view else "table",
                    "comment": (inspector.get_table_comment(name, schema=DEMO_SCHEMA) or {}).get("text"),
                    "columns": columns,
                    "primary_key": sorted(primary),
                    "unique_constraints": [sorted(item.get("column_names") or []) for item in unique],
                    "foreign_keys": [{
                        "columns": item.get("constrained_columns") or [],
                        "references": f"{item.get('referred_schema') or DEMO_SCHEMA}.{item.get('referred_table')}",
                        "referenced_columns": item.get("referred_columns") or [],
                    } for item in foreign_keys],
                    "indexes": [{"name": item.get("name"), "columns": item.get("column_names") or [], "unique": bool(item.get("unique"))} for item in indexes],
                })

            return _status(
                "connected",
                "已连接到只读演示业务库。此数据为模拟数据；自然语言问数使用经校验的只读 SQL，页面展示该库的结构元信息。",
                database_name=base["database_name"],
                dataset_version=release["dataset_version"],
                random_seed=release["random_seed"],
                data_start=release["data_start"].isoformat(),
                data_end=release["data_end"].isoformat(),
                data_updated_at=release["generated_at"].isoformat(),
                row_counts=release["row_counts"],
                metric_definitions=release["metric_definitions"],
                tables=tables,
            )
    except SQLAlchemyError:
        return _status(
            "unavailable",
            "无法连接电商 SQL 演示库。请确认 PostgreSQL 正在运行、服务端连接配置有效且网络可达；敏感连接细节不会返回页面。",
        )
