from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.demo_business import get_demo_business_source
from app.config import settings
from app.demo_business import DEMO_SCHEMA
from app.db import get_db
from app.dependencies import require_csrf, require_session
from app.managed_postgres import (
    MAX_USER_SOURCES,
    ManagedSourceError,
    build_database_url,
    clear_connection_pools,
    decrypt_url,
    source_url,
    inspect_schema,
    inspect_schema_cached,
    public_source_status,
    save_source,
    source_profile as managed_source_profile,
    validate_identifier,
    validate_readonly_relation,
)
from app.models import ManagedPostgresSource, UserSession
from app.sql_query_service import SQLQueryError, execute_readonly
from app.schemas import ManagedPostgresConnectionRequest, ManagedPostgresEnableRequest, ManagedPostgresSemanticRequest
from app.user_semantics import get_semantic_override, save_semantic_override
from app.custom_metrics import custom_metric_profile, validate_custom_metric
from app.demo_business import QUERYABLE_VIEWS


router = APIRouter(prefix="/api/data-sources", tags=["data-sources"])


@router.get("/ecommerce-demo")
def ecommerce_demo_source(_session: UserSession = Depends(require_session)):
    return get_demo_business_source()


def _require_user(session: UserSession) -> None:
    if session.mode != "user" or not session.user_id:
        raise HTTPException(status_code=403, detail="请登录个人账户后管理自己的 PostgreSQL 数据源。")


def _owned_source(db: Session, session: UserSession, source_id: str) -> ManagedPostgresSource:
    _require_user(session)
    source = db.get(ManagedPostgresSource, source_id)
    if source is None or source.owner_user_id != session.user_id:
        # Return the same response for missing and other users' sources.
        raise HTTPException(status_code=404, detail="数据源不存在或当前账户无权访问。")
    return source


def _check_semantic_source(db: Session, session: UserSession, source_id: str) -> None:
    if source_id == "ecommerce-sql-demo-v1":
        return
    _owned_source(db, session, source_id)


def _custom_metric_views(db: Session, session: UserSession, source_id: str, *, force_refresh: bool = False) -> tuple[dict, dict]:
    """Return view metadata and a read-only execution profile for metric validation."""
    if source_id == "ecommerce-sql-demo-v1":
        state = get_demo_business_source()
        if state.get("status") != "connected":
            raise HTTPException(status_code=409, detail=state.get("message") or "演示数据库当前不可用，无法验证新指标。")
        views = {}
        for item in state.get("tables", []):
            name = item.get("name")
            if item.get("kind") != "view" or name not in QUERYABLE_VIEWS:
                continue
            views[name] = {
                "columns": {col["name"]: col["data_type"] for col in item.get("columns", [])},
                "grain": "item" if "item" in name else "order",
            }
        return views, {"id": source_id, "name": "电商 SQL 演示库", "source_type": "business_demo_postgresql", "simulated": True, "schema": DEMO_SCHEMA, "database_url": settings.demo_business_database_url}
    source = _owned_source(db, session, source_id)
    if not source.mapping_confirmed or not source.approved_relation:
        raise HTTPException(status_code=409, detail="请先完成数据源授权视图和字段映射确认。")
    try:
        metadata = inspect_schema_cached(source_url(source), source.schema_name, force=force_refresh)
        relation = next((item for item in metadata.get("objects", []) if item.get("name") == source.approved_relation and item.get("kind") == "view"), None)
        if relation is None:
            raise HTTPException(status_code=409, detail="已批准的语义视图不可用；请重新确认数据源映射。")
        columns = {col["name"]: col["data_type"] for col in relation.get("columns", [])}
        if not columns:
            raise HTTPException(status_code=409, detail="已批准的视图没有读取到字段。请刷新数据源结构，并确认只读账号对该视图有 SELECT 权限。")
        validate_readonly_relation(source_url(source), source.schema_name, source.approved_relation)
        views = {source.approved_relation: {
            "columns": columns,
            "grain": (source.semantic_mapping or {}).get("grain", "order"),
        }}
        profile = {"id": source.id, "name": source.name, "source_type": "managed_postgresql", "simulated": False, "schema": source.schema_name, "relation": source.approved_relation, "database_url": source_url(source)}
        return views, profile
    except ManagedSourceError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error


def _execute_custom_metric_validation(raw: dict, views: dict, base_profile: dict) -> dict:
    metric = validate_custom_metric(raw, views)
    query_profile = dict(base_profile)
    query_profile.update({
        "relation": metric["source_view"],
        "authorized_columns": list(views[metric["source_view"]]["columns"]),
        "metrics": {}, "dimensions": {}, "unavailable_metrics": {},
    })
    compiled = custom_metric_profile(metric)
    expression = compiled["order_expression"]
    sql = f'SELECT {expression} AS "{metric["id"]}" FROM "{query_profile["schema"]}"."{metric["source_view"]}"'
    try:
        execute_readonly(sql, compiled["parameters"], row_limit=1, source_profile=query_profile)
    except SQLQueryError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": f"指标验证失败：{error.message}"}) from error
    return {"metric": metric, "formula_preview": compiled["formula"], "valid": True}


@router.get("/semantic-model/{source_id}")
def semantic_model(source_id: str, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    _check_semantic_source(db, session, source_id)
    result = get_semantic_override(db, session, source_id)
    views_error = None
    try:
        views, _ = _custom_metric_views(db, session, source_id)
    except HTTPException as error:
        views = {}
        detail = error.detail
        views_error = detail.get("message") if isinstance(detail, dict) else str(detail)
    result["available_views"] = views
    result["available_views_error"] = views_error
    return result


@router.put("/semantic-model/{source_id}")
def update_semantic_model(source_id: str, body: dict, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    _check_semantic_source(db, session, source_id)
    # Metric creation already performed a live read-only execution check.
    # Reuse the short-lived schema cache during save instead of forcing a
    # second metadata scan of the user's PostgreSQL schema.
    views, profile = _custom_metric_views(db, session, source_id)
    for metric in body.get("custom_metrics", []):
        _execute_custom_metric_validation(metric, views, profile)
    return save_semantic_override(db, session, source_id, body, views)


@router.post("/semantic-model/{source_id}/validate-custom-metric")
def validate_custom_metric_endpoint(source_id: str, body: dict, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    require_csrf(request, session)
    _check_semantic_source(db, session, source_id)
    views, profile = _custom_metric_views(db, session, source_id, force_refresh=True)
    return _execute_custom_metric_validation(body, views, profile)


@router.get("/managed-postgresql")
def managed_postgres_sources(refresh_status: bool = Query(False), session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    if session.mode != "user" or not session.user_id:
        return {"sources": [], "limit": MAX_USER_SOURCES, "message": "演示身份不能添加或读取个人数据库。"}
    sources = db.query(ManagedPostgresSource).filter(ManagedPostgresSource.owner_user_id == session.user_id).order_by(ManagedPostgresSource.created_at.desc()).all()
    return {"sources": [public_source_status(db, source, refresh_status=refresh_status) for source in sources], "limit": MAX_USER_SOURCES}


@router.get("/managed-postgresql/{source_id}")
def managed_postgres_source(source_id: str, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    source = _owned_source(db, session, source_id)
    return public_source_status(db, source)


@router.post("/managed-postgresql/test")
def test_managed_postgres(body: ManagedPostgresConnectionRequest, request: Request, session: UserSession = Depends(require_session)):
    _require_user(session)
    require_csrf(request, session)
    try:
        url = build_database_url(body.host, body.port, body.database, body.username, body.password)
        return {"status": "connected", **inspect_schema(url, body.schema_name)}
    except ManagedSourceError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error


@router.post("/managed-postgresql")
def create_managed_postgres(body: ManagedPostgresConnectionRequest, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    _require_user(session)
    require_csrf(request, session)
    try:
        url = build_database_url(body.host, body.port, body.database, body.username, body.password)
        source = save_source(db, session, name=body.name, schema=body.schema_name, url=url, owner_user_id=session.user_id)
        clear_connection_pools()
        return {"ok": True, "id": source.id, "name": source.name, "schema": source.schema_name, "mapping_confirmed": False, "message": "连接已通过只读检查并加密保存。请选择语义视图并确认字段口径。"}
    except ManagedSourceError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error


@router.put("/managed-postgresql/{source_id}")
def update_managed_postgres(source_id: str, body: ManagedPostgresConnectionRequest, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    source = _owned_source(db, session, source_id)
    require_csrf(request, session)
    try:
        url = build_database_url(body.host, body.port, body.database, body.username, body.password)
        updated = save_source(db, session, name=body.name, schema=body.schema_name, url=url, owner_user_id=session.user_id, source_id=source.id)
        clear_connection_pools()
        return {"ok": True, "id": updated.id, "name": updated.name, "schema": updated.schema_name, "mapping_confirmed": False, "message": "连接已更新；原字段映射和问数授权已撤销，请重新确认。"}
    except ManagedSourceError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error


@router.put("/managed-postgresql/{source_id}/semantics")
def configure_managed_semantics(source_id: str, body: ManagedPostgresSemanticRequest, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    source = _owned_source(db, session, source_id)
    require_csrf(request, session)
    try:
        if not body.business_view_semantics_confirmed:
            raise ManagedSourceError("business_semantics_not_confirmed", "请确认所选视图已按所选粒度正确处理取消/关闭订单、退款和可加总金额，避免重复汇总。")
        relation = validate_identifier(body.relation, "查询视图")
        order_column = validate_identifier(body.order_id_column, "订单编号字段")
        url = decrypt_url(source.connection_ciphertext)
        metadata = inspect_schema_cached(url, source.schema_name, force=True)
        relation_info = next((item for item in metadata["objects"] if item["name"] == relation and item["kind"] == "view"), None)
        if relation_info is None:
            raise ManagedSourceError("semantic_view_required", "只允许选择当前 schema 中的已授权视图；请先建立只读语义视图。")
        validate_readonly_relation(url, source.schema_name, relation)
        columns = {item["name"]: item["data_type"].lower() for item in relation_info["columns"]}
        if order_column not in columns:
            raise ManagedSourceError("invalid_order_id", "订单编号映射不属于选中视图。")
        additive_metric_ids = {"sales_amount", "net_sales_amount", "refund_amount", "profit"}
        metric_ids = additive_metric_ids | {"order_count", "average_order_value"}
        dimension_ids = {"date", "region", "channel", "category", "product"}
        if set(body.metric_columns) - metric_ids or set(body.dimension_columns) - dimension_ids:
            raise ManagedSourceError("invalid_semantic_mapping", "提交了未开放的指标或维度。")
        if len(set(body.confirm_metric_ids)) != len(body.confirm_metric_ids) or len(set(body.confirm_dimension_ids)) != len(body.confirm_dimension_ids):
            raise ManagedSourceError("duplicate_semantic_mapping", "指标或维度不能重复确认。")
        numeric_tokens = ("int", "numeric", "decimal", "real", "double", "float", "money")
        metrics = {}
        for key in body.confirm_metric_ids:
            if key not in metric_ids:
                raise ManagedSourceError("invalid_semantic_mapping", f"指标 {key} 未开放。")
            if key in additive_metric_ids:
                if key not in body.metric_columns:
                    raise ManagedSourceError("metric_dependency_missing", f"指标 {key} 未映射必要的数值字段。")
                column = validate_identifier(body.metric_columns[key], f"{key} 字段")
                if column not in columns or not any(token in columns[column] for token in numeric_tokens):
                    raise ManagedSourceError("metric_field_type_mismatch", f"指标 {key} 必须映射到该视图中的数值字段。")
                definition = {"sales_amount": "用户确认的有效订单销售额金额字段加总", "net_sales_amount": "用户确认的有效订单净销售额金额字段加总", "refund_amount": "用户确认的退款金额字段加总", "profit": "用户确认的贡献利润金额字段加总"}[key]
                metrics[key] = {"column": column, "confirmed": True, "definition": definition}
            elif key == "order_count":
                metrics[key] = {"column": order_column, "confirmed": True, "definition": "所选视图已排除无效订单后，按订单编号去重计数"}
        if "average_order_value" in body.confirm_metric_ids:
            if "net_sales_amount" not in metrics:
                raise ManagedSourceError("metric_dependency_missing", "客单价依赖已确认的净销售额字段。")
            metrics["order_count"] = {"column": order_column, "confirmed": True, "definition": "所选视图已排除无效订单后，按订单编号去重计数"}
            metrics["average_order_value"] = {"column": metrics["net_sales_amount"]["column"], "confirmed": True, "definition": "净销售额 ÷ 去重订单数"}
        dimensions = {}
        for key in body.confirm_dimension_ids:
            if key not in dimension_ids or key not in body.dimension_columns:
                raise ManagedSourceError("dimension_dependency_missing", f"维度 {key} 未映射字段。")
            column = validate_identifier(body.dimension_columns[key], f"{key} 字段")
            if column not in columns:
                raise ManagedSourceError("dimension_field_missing", f"维度 {key} 映射的字段不属于选中视图。")
            if key == "date" and not any(token in columns[column] for token in ("date", "time")):
                raise ManagedSourceError("dimension_field_type_mismatch", "日期维度必须映射到日期或时间字段。")
            dimensions[key] = {"column": column, "confirmed": True, "grain": body.grain if key in {"category", "product"} else "order"}
        if not metrics or not dimensions:
            raise ManagedSourceError("semantic_mapping_required", "至少确认一项指标和一个分析维度后才能启用问数。")
        source.approved_relation = relation
        source.semantic_mapping = {"order_id": order_column, "grain": body.grain, "business_view_semantics_confirmed": True, "metrics": metrics, "dimensions": dimensions, "requested_metrics": body.confirm_metric_ids}
        source.mapping_confirmed = True
        source.query_enabled = False
        db.commit()
        return {"ok": True, "mapping_confirmed": True, "relation": relation, "metrics": list(metrics), "dimensions": list(dimensions), "message": "字段和指标口径已保存；完成真实只读权限和独立结果核验后，才可开放问数。"}
    except ManagedSourceError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error


@router.post("/managed-postgresql/{source_id}/enable")
def enable_managed_postgres(source_id: str, body: ManagedPostgresEnableRequest, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    source = _owned_source(db, session, source_id)
    require_csrf(request, session)
    if not source.mapping_confirmed or not source.approved_relation:
        raise HTTPException(status_code=409, detail="请先确认字段与指标口径。")
    # Explicit request attestations are required; the server also runs a safe read-only probe.
    if not (body.readonly_permissions_verified and body.query_results_verified and body.source_isolation_verified):
        raise HTTPException(status_code=409, detail="请先完成只读权限、独立结果和账户隔离验收。")
    try:
        validate_readonly_relation(decrypt_url(source.connection_ciphertext), source.schema_name, source.approved_relation)
        profile = managed_source_profile(source, require_enabled=False)
        projections = ['COUNT(*) AS "source_rows"']
        for metric_id, metric in profile["metrics"].items():
            projections.append(f'{metric["order_expression"]} AS "{metric_id}"')
        sql = f'SELECT {", ".join(projections)} FROM "{profile["schema"]}"."{profile["relation"]}"'
        verification = execute_readonly(sql, row_limit=1, source_profile=profile)["rows"]
        if not verification:
            raise ManagedSourceError("verification_query_empty", "只读验收查询未返回结果，未开放问数。")
    except ManagedSourceError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error
    except SQLQueryError as error:
        raise HTTPException(status_code=422, detail={"code": error.code, "message": error.message}) from error
    source.query_enabled = True
    db.commit()
    return {"ok": True, "query_enabled": True, "message": "只读连接及语义视图检查通过；数据源已对当前账户开放。"}


@router.delete("/managed-postgresql/{source_id}")
def delete_managed_postgres(source_id: str, request: Request, session: UserSession = Depends(require_session), db: Session = Depends(get_db)):
    source = _owned_source(db, session, source_id)
    require_csrf(request, session)
    db.delete(source)
    db.commit()
    clear_connection_pools()
    return {"ok": True}
