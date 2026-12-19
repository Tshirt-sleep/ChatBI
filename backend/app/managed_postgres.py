"""Administrator-managed, single-schema PostgreSQL source utilities.

Only a single approved semantic relation is exposed to NL2SQL. Its URL is
encrypted in the application database and is never returned by any API.
"""
from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import ipaddress
import re
import socket
import time
from functools import lru_cache
from typing import Any
from uuid import uuid4

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ManagedPostgresSource, UserSession

MANAGED_SOURCE_ID = "admin-postgresql-v1"
MAX_USER_SOURCES = 3
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
WRITE_PRIVILEGES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
_MANAGED_ENGINES: set[Engine] = set()
_SCHEMA_METADATA_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SCHEMA_METADATA_CACHE_TTL_SECONDS = 180


class ManagedSourceError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


def _fernet():
    secret = (settings.data_source_encryption_secret or "").strip()
    if len(secret) < 32:
        raise ManagedSourceError("encryption_not_configured", "服务端尚未设置 DATA_SOURCE_ENCRYPTION_SECRET（至少 32 个字符），无法安全保存数据库凭据。")
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise ManagedSourceError("encryption_dependency_missing", "服务端缺少凭据加密依赖，请安装 backend/requirements.txt 并重启 API。") from exc
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest()))


def encrypt_url(url: str) -> str:
    return _fernet().encrypt(url.encode("utf-8")).decode("ascii")


def decrypt_url(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except ManagedSourceError:
        raise
    except Exception as exc:
        raise ManagedSourceError("credential_decryption_failed", "数据库凭据无法解密，请核对服务端加密密钥配置。") from exc


def build_database_url(host: str, port: int, database: str, username: str, password: str) -> str:
    if not host.strip() or not database.strip() or not username.strip():
        raise ManagedSourceError("invalid_connection_config", "请填写数据库主机、数据库名和只读用户名。")
    url = URL.create("postgresql+psycopg", username=username, password=password, host=host.strip(), port=port, database=database.strip(), query={"sslmode": "require"}).render_as_string(hide_password=False)
    return validate_database_url_host(url)


def validate_database_host(host: str) -> str:
    """Reject local/private destinations in production to reduce database SSRF."""
    normalized = host.strip().strip("[]").rstrip(".").lower()
    if normalized in {"localhost", "localhost.localdomain"}:
        if settings.app_env.strip().lower() == "production":
            raise ManagedSourceError("database_host_not_allowed", "生产环境不能连接 localhost 或本机数据库地址。")
        return ""
    try:
        literal = ipaddress.ip_address(normalized)
        addresses = [literal]
    except ValueError:
        try:
            answers = socket.getaddrinfo(normalized, None, type=socket.SOCK_STREAM)
            addresses = list({ipaddress.ip_address(answer[4][0].split("%", 1)[0]) for answer in answers})
        except (OSError, ValueError) as exc:
            raise ManagedSourceError("database_host_unresolved", "数据库主机名无法解析，请检查主机地址。") from exc
    if not addresses:
        raise ManagedSourceError("database_host_unresolved", "数据库主机名没有可用地址。")
    if settings.app_env.strip().lower() == "production" and any(not address.is_global for address in addresses):
        raise ManagedSourceError("database_host_not_allowed", "生产环境仅允许解析到公网地址的数据库主机；请使用受信任的公网 PostgreSQL TLS 地址。")
    return addresses[0].compressed


def validate_database_url_host(url: str) -> str:
    try:
        parsed = make_url(url)
        host = parsed.host
    except Exception as exc:
        raise ManagedSourceError("invalid_connection_config", "数据库连接配置格式无效。") from exc
    if not host:
        raise ManagedSourceError("invalid_connection_config", "数据库连接配置缺少主机地址。")
    # Saved connection URLs already contain the address pinned at setup time.
    # Re-resolving the hostname on every page visit adds latency and can cause
    # transient status changes when the DNS resolver is slow or unavailable.
    pinned = parsed.query.get("hostaddr")
    if pinned:
        try:
            address = ipaddress.ip_address(str(pinned))
        except ValueError as exc:
            raise ManagedSourceError("invalid_connection_config", "数据库连接中的固定地址无效，请重新保存连接。") from exc
        if settings.app_env.strip().lower() == "production" and not address.is_global:
            raise ManagedSourceError("database_host_not_allowed", "生产环境仅允许解析到公网地址的数据库主机；请使用受信任的公网 PostgreSQL TLS 地址。")
        return url
    address = validate_database_host(host)
    # Preserve the hostname for PostgreSQL TLS name handling while pinning the
    # resolved address to prevent DNS rebinding between validation and connect.
    if address and not _is_ip_literal(host):
        return parsed.update_query_dict({"hostaddr": address}).render_as_string(hide_password=False)
    return url


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip().strip("[]"))
        return True
    except ValueError:
        return False


def validate_identifier(value: str, label: str) -> str:
    if not IDENTIFIER.fullmatch(value or ""):
        raise ManagedSourceError("invalid_identifier", f"{label}仅支持常规 PostgreSQL 标识符（字母、数字和下划线）。")
    return value


@lru_cache(maxsize=4)
def _engine(url: str) -> Engine:
    engine = create_engine(url, pool_pre_ping=True, pool_size=1, max_overflow=0, pool_timeout=3,
        connect_args={"connect_timeout": 3, "options": "-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000", "application_name": "chatbi_managed_readonly"})
    _MANAGED_ENGINES.add(engine)
    return engine


def clear_connection_pools() -> None:
    for engine in tuple(_MANAGED_ENGINES):
        engine.dispose()
    _MANAGED_ENGINES.clear()
    _engine.cache_clear()
    _SCHEMA_METADATA_CACHE.clear()
    try:
        from app.sql_query_service import clear_managed_engine_cache
        clear_managed_engine_cache()
    except ImportError:
        pass


def _check_readonly_identity(connection, schema: str, relation: str | None = None) -> None:
    state = connection.execute(text("""SELECT current_setting('transaction_read_only') = 'on' AS read_only,
      r.rolsuper, r.rolcreatedb, r.rolcreaterole,
      has_database_privilege(current_user, current_database(), 'CREATE') AS can_create_db,
      has_schema_privilege(current_user, :schema, 'CREATE') AS can_create_schema
      FROM pg_roles r WHERE r.rolname = current_user"""), {"schema": schema}).mappings().first()
    if not state or not state["read_only"]:
        raise ManagedSourceError("readonly_transaction_required", "数据库未进入只读事务，连接检查未通过。")
    if any(bool(state[key]) for key in ("rolsuper", "rolcreatedb", "rolcreaterole", "can_create_db", "can_create_schema")):
        raise ManagedSourceError("readonly_role_required", "该账号拥有数据库或 schema 写入管理权限；请改用专用只读账号。")
    if relation:
        qname = f'"{schema}"."{relation}"'
        grants = connection.execute(text("SELECT " + ",".join(f"has_table_privilege(current_user, :relation, '{priv}') AS p{idx}" for idx, priv in enumerate(WRITE_PRIVILEGES))), {"relation": qname}).mappings().first()
        if grants and any(bool(value) for value in grants.values()):
            raise ManagedSourceError("readonly_role_required", "只读账号对选中的数据对象仍有写入授权，请先撤销写入权限。")


def inspect_schema(url: str, schema: str) -> dict[str, Any]:
    schema = validate_identifier(schema, "Schema 名称")
    url = validate_database_url_host(url)
    try:
        with _engine(url).connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            connection.execute(text("SET LOCAL statement_timeout = 5000"))
            _check_readonly_identity(connection, schema)
            inspector = inspect(connection)
            objects = []
            for kind, names in (("table", inspector.get_table_names(schema=schema)), ("view", inspector.get_view_names(schema=schema))):
                for name in sorted(set(names)):
                    if not IDENTIFIER.fullmatch(name):
                        continue
                    columns = [{"name": item["name"], "data_type": str(item["type"]), "nullable": bool(item.get("nullable", True))} for item in inspector.get_columns(name, schema=schema)]
                    objects.append({"name": name, "kind": kind, "columns": columns, "primary_key": inspector.get_pk_constraint(name, schema=schema).get("constrained_columns") or [], "foreign_keys": [{"columns": fk.get("constrained_columns") or [], "references": f"{fk.get('referred_schema') or schema}.{fk.get('referred_table')}", "referenced_columns": fk.get("referred_columns") or []} for fk in inspector.get_foreign_keys(name, schema=schema)]})
            if not objects:
                raise ManagedSourceError("schema_empty", "指定 schema 中没有可用的表或视图。")
            return {"database_name": connection.execute(text("SELECT current_database()")).scalar_one(), "schema": schema, "current_user": connection.execute(text("SELECT current_user")).scalar_one(), "objects": objects}
    except ManagedSourceError:
        raise
    except SQLAlchemyError as exc:
        raise ManagedSourceError("connection_failed", "无法连接该 PostgreSQL 数据源或读取指定 schema；请核对地址、网络、权限和 schema。") from exc


def inspect_schema_cached(url: str, schema: str, *, force: bool = False) -> dict[str, Any]:
    """Reuse schema metadata between page visits; explicit refreshes bypass the cache."""
    cache_key = hashlib.sha256(f"{url}\0{schema}".encode("utf-8")).hexdigest()
    cached = _SCHEMA_METADATA_CACHE.get(cache_key)
    now = time.monotonic()
    if not force and cached and cached[0] > now:
        return deepcopy(cached[1])
    result = inspect_schema(url, schema)
    _SCHEMA_METADATA_CACHE[cache_key] = (now + _SCHEMA_METADATA_CACHE_TTL_SECONDS, deepcopy(result))
    if len(_SCHEMA_METADATA_CACHE) > 32:
        oldest = min(_SCHEMA_METADATA_CACHE, key=lambda key: _SCHEMA_METADATA_CACHE[key][0])
        _SCHEMA_METADATA_CACHE.pop(oldest, None)
    return deepcopy(result)


def test_connection(url: str, schema: str) -> dict[str, Any]:
    try:
        parsed = make_url(url)
    except Exception as exc:
        raise ManagedSourceError("invalid_connection_config", "数据库连接配置格式无效。") from exc
    if not parsed.drivername.startswith("postgresql"):
        raise ManagedSourceError("postgresql_only", "首版仅支持 PostgreSQL。")
    return inspect_schema(url, schema)


def validate_readonly_relation(url: str, schema: str, relation: str) -> None:
    schema = validate_identifier(schema, "Schema 名称")
    relation = validate_identifier(relation, "查询视图")
    url = validate_database_url_host(url)
    try:
        with _engine(url).connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            connection.execute(text("SET LOCAL statement_timeout = 5000"))
            _check_readonly_identity(connection, schema, relation)
            relation_name = f'"{schema}"."{relation}"'
            allowed = connection.execute(text("SELECT has_table_privilege(current_user, :relation, 'SELECT')"), {"relation": relation_name}).scalar_one()
            if not allowed:
                raise ManagedSourceError("select_permission_required", "只读账号没有该视图的 SELECT 权限。")
            connection.execute(text(f"SELECT 1 FROM {relation_name} LIMIT 0"))
    except ManagedSourceError:
        raise
    except SQLAlchemyError as exc:
        raise ManagedSourceError("relation_unavailable", "无法读取所选语义视图，请确认对象名称和 SELECT 授权。") from exc


def save_source(db: Session, session: UserSession, *, name: str, schema: str, url: str, owner_user_id=None, source_id: str | None = None) -> ManagedPostgresSource:
    schema = validate_identifier(schema, "Schema 名称")
    test_connection(url, schema)
    if owner_user_id is None:
        owner_user_id = session.user_id
    if owner_user_id is None:
        raise ManagedSourceError("authentication_required", "请登录后添加个人数据库。")
    source_id = source_id or str(uuid4())
    source = db.get(ManagedPostgresSource, source_id)
    if source is None:
        count = db.query(ManagedPostgresSource.id).filter(ManagedPostgresSource.owner_user_id == owner_user_id).count()
        if count >= MAX_USER_SOURCES:
            raise ManagedSourceError("source_limit_reached", f"每个账户最多添加 {MAX_USER_SOURCES} 个 PostgreSQL 数据源。")
        source = ManagedPostgresSource(id=source_id, name=name.strip()[:120] or "我的 PostgreSQL 数据源", schema_name=schema, connection_ciphertext=encrypt_url(url), created_by_user_id=session.user_id, owner_user_id=owner_user_id)
        db.add(source)
    else:
        if source.owner_user_id != owner_user_id:
            raise ManagedSourceError("source_forbidden", "无权修改该数据源。")
        source.name, source.schema_name, source.connection_ciphertext = name.strip()[:120] or source.name, schema, encrypt_url(url)
        source.approved_relation = None
        source.semantic_mapping = {}
        source.mapping_confirmed = False
        source.query_enabled = False
    db.commit()
    db.refresh(source)
    return source


def source_url(source: ManagedPostgresSource) -> str:
    url = decrypt_url(source.connection_ciphertext)
    return validate_database_url_host(url)


def source_profile(source: ManagedPostgresSource, *, require_enabled: bool = True) -> dict[str, Any]:
    if not source.approved_relation or not source.mapping_confirmed or (require_enabled and not source.query_enabled):
        raise ManagedSourceError("semantic_mapping_required", "尚未确认语义视图、字段映射和指标口径，此数据源还不能执行问数。")
    mapping = source.semantic_mapping or {}
    if not mapping.get("business_view_semantics_confirmed"):
        raise ManagedSourceError("business_semantics_not_confirmed", "尚未确认语义视图的有效订单、退款、数据粒度和金额可加总口径。")
    metrics = mapping.get("metrics") or {}
    dimensions = mapping.get("dimensions") or {}
    order_id = mapping.get("order_id")
    order_id = validate_identifier(order_id, "订单编号字段") if order_id else None
    metrics_out = {}
    for key, item in metrics.items():
        if not item.get("confirmed"):
            continue
        column = validate_identifier(item.get("column", ""), f"{key} 字段")
        expression = f'SUM("{column}")'
        metrics_out[key] = {"unit": "count" if key == "order_count" else "CNY", "order_expression": f'COUNT(DISTINCT "{order_id}")' if key == "order_count" else expression, "item_expression": f'COUNT(DISTINCT "{order_id}")' if key == "order_count" else expression, "formula": item.get("definition") or "用户确认的源字段口径", "column": column}
    if "average_order_value" in (mapping.get("requested_metrics") or []) and "net_sales_amount" in metrics_out and order_id:
        order_id = validate_identifier(order_id, "订单编号字段")
        metrics_out["average_order_value"] = {"unit": "CNY", "order_expression": f'SUM("{metrics_out["net_sales_amount"]["column"]}") / NULLIF(COUNT(DISTINCT "{order_id}"), 0)', "item_expression": f'SUM("{metrics_out["net_sales_amount"]["column"]}") / NULLIF(COUNT(DISTINCT "{order_id}"), 0)', "formula": "净销售额 ÷ 去重订单数（用户确认字段映射）"}
    dims_out = {}
    for key, item in dimensions.items():
        if item.get("confirmed"):
            dims_out[key] = {"column": validate_identifier(item.get("column", ""), f"{key} 字段"), "operations": ["filter", "group", "drill"], **({"grain": "item"} if item.get("grain") == "item" else {})}
    if "date" in dims_out:
        dims_out["date"]["operations"] = ["time_filter", "trend", "comparison", "group"]
    allowed_columns = {item["column"] for item in metrics_out.values() if item.get("column")}
    allowed_columns.update(item["column"] for item in dims_out.values())
    if order_id:
        allowed_columns.add(order_id)
    allowed_columns.update(metrics_out)
    allowed_columns.update(dims_out)
    return {"id": source.id, "name": source.name, "source_type": "managed_postgresql", "simulated": False, "schema": source.schema_name, "relation": validate_identifier(source.approved_relation, "查询视图"), "metrics": metrics_out, "dimensions": dims_out, "unavailable_metrics": {"visitor_count": "当前授权语义视图未确认访客指标。", "conversion_rate": "当前授权语义视图未确认访客数与转化率口径。"}, "order_id_column": order_id, "authorized_columns": allowed_columns, "database_url": source_url(source)}


def public_source_status(db: Session, source: ManagedPostgresSource | None, is_owner: bool = True, *, refresh_status: bool = False) -> dict[str, Any]:
    if source is None:
        return {"id": None, "name": "", "status": "not_configured", "is_owner": False, "schema": None, "relation": None, "mapping_confirmed": False, "business_view_semantics_confirmed": False, "query_enabled": False, "order_id_column": None, "grain": None, "metrics": [], "dimensions": [], "tables": [], "message": "数据源不存在或无权访问。"}
    status = "ready" if source.mapping_confirmed and source.approved_relation and source.query_enabled else "validation_required" if source.mapping_confirmed and source.approved_relation else "mapping_required"
    metadata = {}
    try:
        if is_owner:
            metadata = inspect_schema_cached(source_url(source), source.schema_name, force=refresh_status)
        elif status == "ready":
            metadata = inspect_schema_cached(source_url(source), source.schema_name, force=refresh_status)
            metadata["objects"] = [item for item in metadata["objects"] if item["name"] == source.approved_relation]
    except ManagedSourceError as exc:
        status, message = "unavailable", exc.message
    else:
        message = "连接正常；仅展示并查询你批准的语义对象。" if status == "ready" else "字段口径已保存。完成真实只读 SQL、权限和结果核对后，才可开放问数。" if status == "validation_required" else "连接已配置，等待确认语义视图与字段口径。"
    mapping = source.semantic_mapping or {}
    return {"id": source.id, "name": source.name, "status": status, "is_owner": is_owner, "schema": source.schema_name, "relation": source.approved_relation, "mapping_confirmed": source.mapping_confirmed, "business_view_semantics_confirmed": bool(mapping.get("business_view_semantics_confirmed")), "query_enabled": source.query_enabled, "order_id_column": mapping.get("order_id"), "grain": mapping.get("grain"), "metrics": [{"id": key, **item} for key, item in (mapping.get("metrics") or {}).items()], "dimensions": [{"id": key, **item} for key, item in (mapping.get("dimensions") or {}).items()], "tables": metadata.get("objects", []) if is_owner or status == "ready" else [], "database_name": metadata.get("database_name"), "message": message}


