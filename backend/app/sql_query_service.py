"""Read-only query primitives for the fixed ecommerce demonstration database.

This module intentionally exposes only an allow-listed set of semantic views;
callers cannot submit a connection URL, schema, table name, or arbitrary query.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import re
from typing import Any
from time import perf_counter

import sqlglot
from sqlglot import exp
from sqlalchemy import text
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from functools import lru_cache

from app.demo_business import DEMO_SCHEMA, _engine
from app.config import settings
from app.business_semantics import DIMENSION_LABELS, METRIC_LABELS, SQL_DEMO_PROFILE

ALLOWED_VIEWS = {
    "v_valid_order_financials",
    "v_valid_item_financials",
    "v_order_financials",
    "v_item_financials",
    "v_daily_business_metrics",
}
VIEW_COLUMNS = {
    "v_valid_order_financials": {"order_id", "order_date", "sales_channel", "sales_region", "sales_amount", "refund_amount", "net_sales_amount", "contribution_profit"},
    "v_order_financials": {"order_id", "order_date", "sales_channel", "sales_region", "sales_amount", "refund_amount", "net_sales_amount", "contribution_profit"},
    "v_valid_item_financials": {"order_id", "order_date", "sales_channel", "sales_region", "product_name", "category", "line_amount", "confirmed_refund_amount", "net_sales_amount", "contribution_profit"},
    "v_item_financials": {"order_id", "order_date", "sales_channel", "sales_region", "product_name", "category", "line_amount", "confirmed_refund_amount", "net_sales_amount", "contribution_profit"},
    "v_daily_business_metrics": {"order_date", "sales_channel", "sales_region", "valid_order_count", "sales_amount", "refund_amount", "net_sales_amount", "contribution_profit"},
}
ALLOWED_FUNCTIONS = {"COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE", "NULLIF", "ROUND", "CAST", "DATE_TRUNC", "TIMESTAMP_TRUNC", "EXTRACT", "LOWER", "UPPER", "CASE", "IF"}
_SOURCE_ENGINES = set()
DIMENSION_COLUMNS = {key: item["column"] for key, item in SQL_DEMO_PROFILE["dimensions"].items()}
METRIC_EXPRESSIONS = {
    key: item["order_expression"] for key, item in SQL_DEMO_PROFILE["metrics"].items()
}
METRIC_FORMULAS = {key: item["formula"] for key, item in SQL_DEMO_PROFILE["metrics"].items()}


class SQLQueryError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


def _profile(source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    if source_profile:
        return source_profile
    return {"id": "ecommerce-sql-demo-v1", "name": SQL_DEMO_PROFILE["name"], "source_type": SQL_DEMO_PROFILE["id"], "simulated": True, "schema": DEMO_SCHEMA, "relation": None, "metrics": SQL_DEMO_PROFILE["metrics"], "dimensions": SQL_DEMO_PROFILE["dimensions"], "unavailable_metrics": SQL_DEMO_PROFILE["unavailable_metrics"], "database_url": settings.demo_business_database_url}


@lru_cache(maxsize=4)
def _managed_engine(url: str):
    engine = create_engine(url, pool_pre_ping=True, pool_size=1, max_overflow=0, pool_timeout=3,
        connect_args={"connect_timeout": 3, "options": "-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000", "application_name": "chatbi_query_readonly"})
    _SOURCE_ENGINES.add(engine)
    return engine


def clear_managed_engine_cache() -> None:
    for engine in tuple(_SOURCE_ENGINES):
        engine.dispose()
    _SOURCE_ENGINES.clear()
    _managed_engine.cache_clear()


def _query_object(profile: dict[str, Any]) -> tuple[str, str]:
    source = _profile(profile)
    if source.get("relation"):
        return source["schema"], source["relation"]
    return DEMO_SCHEMA, "v_valid_order_financials"


def _metric_label(key: str) -> str:
    return METRIC_LABELS.get(key, key)


def _dimension_label(key: str) -> str:
    return DIMENSION_LABELS.get(key, key)


def validate_sql(sql: str, source_profile: dict[str, Any] | None = None) -> str:
    """Fail closed unless SQL is a simple SELECT over one approved view.

    Deliberately reject CTEs, subqueries, joins and set operations: resolving
    nested identifier scopes safely is unnecessary for the fixed query plans.
    """
    candidate = (sql or "").strip()
    if not candidate or len(candidate) > 12000:
        raise SQLQueryError("invalid_sql", "SQL 查询为空或超出长度限制。")
    try:
        statements = sqlglot.parse(candidate, read="postgres")
    except sqlglot.errors.ParseError as exc:
        raise SQLQueryError("invalid_sql", "生成的 SQL 语法无效，未执行。") from exc
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        raise SQLQueryError("unsafe_sql", "仅允许单条只读 SELECT 查询。")
    statement = statements[0]
    if statement.args.get("with") or statement.find(exp.Subquery) or statement.find(exp.SetOperation):
        raise SQLQueryError("unsafe_sql", "不允许 CTE、嵌套子查询或集合运算。")
    if statement.find(exp.Join):
        raise SQLQueryError("unsafe_sql", "查询只允许读取一个授权视图，不允许 JOIN。")
    tables = list(statement.find_all(exp.Table))
    if len(tables) != 1:
        raise SQLQueryError("unsafe_sql", "查询必须且只能读取一个授权经营语义视图。")
    table = tables[0]
    profile = _profile(source_profile)
    if profile.get("relation"):
        schema, name = profile["schema"], profile["relation"]
        allowed_objects = {(schema, name)}
        valid_columns = {str(column).lower() for column in (profile.get("authorized_columns") or ())}
    else:
        schema, name = table.db or DEMO_SCHEMA, table.name
        allowed_objects = {(DEMO_SCHEMA, view) for view in ALLOWED_VIEWS}
        valid_columns = {column.lower() for column in VIEW_COLUMNS.get(name, set())}
    if table.catalog or table.db != schema or (schema, table.name) not in allowed_objects:
        raise SQLQueryError("unsafe_sql", "查询引用了未授权对象。")
    if table.alias:
        raise SQLQueryError("unsafe_sql", "查询不允许重命名授权视图。")
    if any(not isinstance(node.parent, exp.Count) for node in statement.find_all(exp.Star)):
        raise SQLQueryError("unsafe_sql", "不允许 SELECT *；请明确列出所需字段。")
    select_aliases = {
        projection.alias.lower()
        for projection in statement.expressions
        if isinstance(projection, exp.Alias) and projection.alias
    }
    order_alias_nodes: set[int] = set()
    order = statement.args.get("order")
    if order:
        for ordered in order.expressions:
            order_expression = ordered.this if isinstance(ordered, exp.Ordered) else ordered
            if (
                isinstance(order_expression, exp.Column)
                and not order_expression.table
                and not order_expression.db
                and not order_expression.catalog
                and order_expression.name.lower() in select_aliases
            ):
                order_alias_nodes.add(id(order_expression))
    for column in statement.find_all(exp.Column):
        if column.is_star:
            # COUNT(*) is required by the server-side matching-row check.
            # Keep the exemption narrow: qualified stars and every other use
            # (including SELECT *) remain rejected by the checks above.
            if isinstance(column.parent, exp.Count) and not column.table and not column.db and not column.catalog:
                continue
            raise SQLQueryError("unsafe_sql", "不允许 SELECT *；请明确列出所需字段。")
        if id(column) in order_alias_nodes:
            continue
        if column.catalog or (column.db and column.db.lower() != schema.lower()) or (column.table and column.table.lower() != name.lower()):
            raise SQLQueryError("unsafe_sql", "查询引用了未授权的表别名。")
        if column.name.lower() not in valid_columns:
            raise SQLQueryError("unsafe_sql", "查询引用了未授权表或视图字段。")
    for fn in statement.find_all(exp.Func):
        if isinstance(fn, (exp.And, exp.Or, exp.Not, exp.Predicate)):
            continue
        name = fn.sql_name().upper()
        if name not in ALLOWED_FUNCTIONS:
            raise SQLQueryError("unsafe_sql", "查询使用了未允许的数据库函数。")
    return candidate.rstrip(";")


def _uses_item_grain(plan: Any, source_profile: dict[str, Any] | None = None) -> bool:
    dimensions = _profile(source_profile)["dimensions"]
    metric_profiles = _profile(source_profile)["metrics"]
    if any(metric_profiles.get(key, {}).get("grain") == "item" for key in plan.metric_ids):
        return True
    item_dimensions = {
        key for key, value in dimensions.items()
        if value.get("grain") == "item"
    }
    return any(dimension in item_dimensions for dimension in plan.group_by) or any(
        item.dimension_id in item_dimensions for item in plan.filters
    )


def execute_readonly(sql: str, params: dict[str, Any] | None = None, *, row_limit: int = 500, source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    profile = _profile(source_profile)
    checked = validate_sql(sql, profile)
    url = (profile.get("database_url") or "").strip()
    if not url:
        label = profile.get("name") or "数据库"
        raise SQLQueryError("database_unavailable", f"{label}尚未配置服务端 PostgreSQL 只读连接。")
    try:
        engine = _engine(url) if profile.get("id") == "ecommerce-sql-demo-v1" else _managed_engine(url)
        with engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            connection.execute(text("SET LOCAL statement_timeout = 5000"))
            result = connection.execute(text(checked), params or {})
            columns = list(result.keys())
            rows = [dict(row._mapping) for row in result.fetchmany(row_limit + 1)]
            truncated = len(rows) > row_limit
            return {"columns": columns, "rows": rows[:row_limit], "row_count": min(len(rows), row_limit), "truncated": truncated, "sql": checked}
    except SQLQueryError:
        raise
    except SQLAlchemyError as exc:
        # Do not echo driver exceptions: they can disclose schema or connection data.
        raise SQLQueryError("query_failed", "数据库查询失败，请检查查询口径或稍后重试。") from exc


def _read_for_profile(sql: str, params: dict[str, Any] | None = None, *, row_limit: int = 500, source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Keep the original default-source call shape for existing integrations/tests."""
    if source_profile is None:
        return execute_readonly(sql, params, row_limit=row_limit)
    return execute_readonly(sql, params, row_limit=row_limit, source_profile=source_profile)


def compile_plan_sql(plan: Any, start_date: str | None, end_date: str | None, source_profile: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], str, dict[str, Any]]:
    """Compile the already validated intent into parameterized SQL.

    The model does not choose identifiers, joins, formulas, or SQL text. This
    keeps SQL execution deterministic and prevents a planner response from
    changing the business definition. The plan itself still comes from A's LLM
    intent stage; templates can replace this compiler in a future iteration.
    """
    profile = _profile(source_profile)
    metric_profiles = profile["metrics"]
    dimension_profiles = profile["dimensions"]
    metrics = list(plan.metric_ids)
    if not metrics or any(metric not in metric_profiles for metric in metrics):
        raise SQLQueryError("unsupported_metric", "当前数据源未确认计划中的指标口径。")
    dimensions = list(plan.group_by)
    if len(dimensions) > 2 or any(dimension not in dimension_profiles for dimension in dimensions):
        raise SQLQueryError("unsupported_dimension", "当前数据源未确认计划中的分组维度。")
    uses_item_grain = _uses_item_grain(plan, profile)
    custom_grains = {metric_profiles[key].get("grain") for key in metrics if metric_profiles[key].get("custom")}
    if len(custom_grains) > 1:
        raise SQLQueryError("incompatible_metric_grains", "不能在同一条查询中合并订单粒度和商品明细粒度的自定义指标。请分开查询。")
    params: dict[str, Any] = {}
    for key in metrics:
        params.update(metric_profiles[key].get("parameters", {}))
    if profile.get("relation"):
        schema, source = profile["schema"], profile["relation"]
    else:
        schema = DEMO_SCHEMA
        source = "v_valid_item_financials" if uses_item_grain else "v_valid_order_financials"
    table_ref = f'{schema}.{source}'
    clauses: list[str] = []
    if start_date and end_date:
        date_column = dimension_profiles.get("date", {}).get("column")
        if not date_column:
            raise SQLQueryError("unsupported_date_filter", "当前数据源未确认日期字段。")
        clauses.append(f'"{date_column}" BETWEEN :date_start AND :date_end')
        params.update(date_start=start_date, date_end=end_date)
    for index, item in enumerate(plan.filters):
        dimension = item.dimension_id
        if dimension not in dimension_profiles or dimension == "date":
            raise SQLQueryError("unsupported_filter", "当前数据源未确认该筛选字段。")
        column = dimension_profiles[dimension]["column"]
        values = item.value if isinstance(item.value, list) else [item.value]
        if not values or len(values) > 20 or any(not isinstance(value, (str, int, float, bool)) for value in values):
            raise SQLQueryError("invalid_filter", "筛选条件无效。")
        names = []
        for value_index, value in enumerate(values):
            name = f"f_{index}_{value_index}"
            names.append(f":{name}")
            params[name] = value
        joined_names = ", ".join(names)
        clauses.append(f'"{column}" = {names[0]}' if item.operator == "eq" else f'"{column}" IN ({joined_names})')
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    group_cols = []
    select_dims = []
    for dimension in dimensions:
        column = dimension_profiles[dimension]["column"]
        if dimension == "date":
            grain = "month" if start_date and end_date and (date.fromisoformat(end_date) - date.fromisoformat(start_date)).days > 120 else "day"
            select_dims.append(f'DATE_TRUNC(\'{grain}\', "{column}")::date AS "{dimension}"')
            group_cols.append(f'DATE_TRUNC(\'{grain}\', "{column}")::date')
        else:
            select_dims.append(f'"{column}" AS "{dimension}"')
            group_cols.append(f'"{column}"')
    def metric_expression(key: str) -> str:
        item = metric_profiles[key]
        return item["item_expression" if uses_item_grain else "order_expression"]
    projections = [f'{metric_expression(key)} AS "{key}"' for key in metrics]
    select_list = [*select_dims, *projections]
    group_query = f"SELECT {', '.join(select_list)} FROM {table_ref}{where}"
    if group_cols:
        group_query += " GROUP BY " + ", ".join(group_cols)
        if plan.sort and plan.sort.metric_id in metrics:
            group_query += f" ORDER BY \"{plan.sort.metric_id}\" {'ASC' if plan.sort.direction == 'asc' else 'DESC'}"
        elif dimensions == ["date"]:
            group_query += " ORDER BY \"date\" ASC"
        else:
            group_query += f" ORDER BY \"{metrics[0]}\" DESC NULLS LAST"
        group_query += " LIMIT :result_limit"
    else:
        group_query = f"SELECT {', '.join(projections)} FROM {table_ref}{where}"
    group_params = {**params, "result_limit": min(max(int(plan.limit), 1), 366)}
    total_projections = [f'{metric_expression(key)} AS "{key}"' for key in metrics]
    total_query = f"SELECT {', '.join(total_projections)} FROM {table_ref}{where}"
    return total_query, params, group_query, group_params


def _date_bounds(plan: Any, source_profile: dict[str, Any] | None = None) -> tuple[str | None, str | None, date | None, date | None]:
    profile = _profile(source_profile)
    date_column = profile["dimensions"].get("date", {}).get("column")
    if not date_column:
        if plan.time_range and plan.time_range.kind != "all":
            raise SQLQueryError("unsupported_date_filter", "当前数据源未确认日期字段，不能按日期筛选。")
        return None, None, None, None
    if profile.get("relation"):
        schema, relation = profile["schema"], profile["relation"]
    else:
        schema, relation = DEMO_SCHEMA, "v_valid_order_financials"
    range_row = _read_for_profile(f'SELECT MIN("{date_column}") AS min_date, MAX("{date_column}") AS max_date FROM "{schema}"."{relation}"', source_profile=source_profile)["rows"]
    if not range_row or range_row[0]["max_date"] is None:
        return None, None, None, None
    min_date, max_date = range_row[0]["min_date"], range_row[0]["max_date"]
    min_date = min_date.date() if isinstance(min_date, datetime) else min_date
    max_date = max_date.date() if isinstance(max_date, datetime) else max_date
    selected = plan.time_range
    if selected is None or selected.kind == "all":
        return min_date.isoformat(), max_date.isoformat(), min_date, max_date
    if selected.kind == "last_n_days":
        end = max_date
        start = max(min_date, end - timedelta(days=(selected.days or 30) - 1))
        return start.isoformat(), end.isoformat(), start, end
    try:
        start, end = date.fromisoformat(selected.start or ""), date.fromisoformat(selected.end or "")
    except ValueError as exc:
        raise SQLQueryError("invalid_date_range", "请选择有效的开始和结束日期。") from exc
    if start > end:
        raise SQLQueryError("invalid_date_range", "开始日期不能晚于结束日期。")
    return start.isoformat(), end.isoformat(), start, end


def prepare_plan_query(plan: Any, source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve the date scope and compile the deterministic reference SQL."""
    profile = _profile(source_profile)
    start_text, end_text, start, end = _date_bounds(plan, profile)
    canonical_total, params, canonical_group, group_params = compile_plan_sql(plan, start_text, end_text, profile)
    prompt = {
        "plan": plan.model_dump(mode="json"), "date_start": start_text, "date_end": end_text,
        "allowed_schema": profile.get("schema", DEMO_SCHEMA),
        "allowed_view": f'{profile.get("schema", DEMO_SCHEMA)}.{profile.get("relation")}' if profile.get("relation") else "ecommerce_demo.v_valid_order_financials or ecommerce_demo.v_valid_item_financials (use item view for category/product groups)",
        "metric_expressions": {key: profile["metrics"][key]["item_expression" if _uses_item_grain(plan, profile) else "order_expression"] for key in plan.metric_ids},
        "dimension_columns": {key: profile["dimensions"][key]["column"] for key in plan.group_by},
        "filters": [{"dimension": item.dimension_id, "operator": item.operator, "value": item.value} for item in plan.filters],
        "required_output_aliases": {"summary": plan.metric_ids, "groups": [*plan.group_by, *plan.metric_ids]},
        "parameter_names": sorted(params),
        "requirements": ["Return JSON with summary_sql and group_sql strings only.", "Use exactly one SELECT for each SQL string, no comments, no semicolon, no DDL/DML.", "Use only the one approved semantic view and required output aliases.", "Date values and filter values must use named bind parameters; never inline values.", "Use exactly the supplied business metric expressions and do not alter their formulas."],
    }
    return {"start_text": start_text, "end_text": end_text, "start": start, "end": end,
            "canonical_total": canonical_total, "params": params, "canonical_group": canonical_group,
            "group_params": group_params, "prompt": prompt}


def count_matching_rows(plan: Any, prepared: dict[str, Any], source_profile: dict[str, Any] | None = None) -> int:
    profile = _profile(source_profile)
    start_text, end_text, params = prepared["start_text"], prepared["end_text"], dict(prepared["params"])
    if profile.get("relation"):
        schema, source_view = profile["schema"], profile["relation"]
    else:
        schema = DEMO_SCHEMA
        source_view = "v_valid_item_financials" if _uses_item_grain(plan, profile) else "v_valid_order_financials"
    clauses = []
    if start_text and end_text:
        clauses.append(f'"{profile["dimensions"]["date"]["column"]}" BETWEEN :date_start AND :date_end')
    for index, item in enumerate(plan.filters):
        column = profile["dimensions"][item.dimension_id]["column"]
        values = item.value if isinstance(item.value, list) else [item.value]
        refs = [f":f_{index}_{value_index}" for value_index in range(len(values))]
        joined_refs = ", ".join(refs)
        clauses.append(f'"{column}" = {refs[0]}' if item.operator == "eq" else f'"{column}" IN ({joined_refs})')
    sql = f"SELECT COUNT(*) AS matching_rows FROM {schema}.{source_view}" + (" WHERE " + " AND ".join(clauses) if clauses else "")
    return int(_read_for_profile(sql, params, row_limit=1, source_profile=source_profile)["rows"][0]["matching_rows"])


def execute_reference_query(prepared: dict[str, Any], source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "summary": _read_for_profile(prepared["canonical_total"], prepared["params"], row_limit=1, source_profile=source_profile),
        "groups": _read_for_profile(prepared["canonical_group"], prepared["group_params"], source_profile=source_profile),
    }


def rows_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Compare result sets independent of row order, but never incomplete data."""
    from decimal import Decimal, InvalidOperation

    if left.get("truncated") or right.get("truncated"):
        return False
    if set(left.get("columns", [])) != set(right.get("columns", [])):
        return False

    def normalize_cell(value: Any):
        if value is None:
            return ("null", None)
        if isinstance(value, bool):
            return ("bool", value)
        if isinstance(value, (int, float, Decimal)):
            try:
                number = Decimal(str(value))
                return ("number", number.normalize())
            except (InvalidOperation, ValueError):
                return ("invalid_number", str(value))
        if hasattr(value, "isoformat"):
            return (type(value).__name__, value.isoformat())
        return ("text", str(value))

    def normalize_rows(result):
        return sorted(
            tuple((key, normalize_cell(row.get(key))) for key in sorted(result.get("columns", [])))
            for row in result.get("rows", [])
        )

    return normalize_rows(left) == normalize_rows(right)


def execute_prepared_plan(plan: Any, prepared: dict[str, Any], sql_generator=None, *, on_stage=None, max_sql_attempts: int = 2, source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute the model candidate only after AST validation and compare it to canonical SQL."""
    def stage(name: str, status: str, error_code: str | None = None):
        if on_stage:
            on_stage(name, status, error_code)
    start_text, end_text, start, end = prepared["start_text"], prepared["end_text"], prepared["start"], prepared["end"]
    canonical_total, params = prepared["canonical_total"], prepared["params"]
    canonical_group, group_params = prepared["canonical_group"], prepared["group_params"]
    prompt = prepared["prompt"]
    stage("baseline_compile", "completed")
    candidate_total, candidate_group = canonical_total, canonical_group
    generated = False
    validation_error = None
    sql_attempts = 0
    fallback_reason = None
    if sql_generator is not None:
        for attempt in range(1, max_sql_attempts + 1):
            sql_attempts = attempt
            try:
                stage("candidate_sql_generation", "running")
                attempt_prompt = dict(prompt)
                if validation_error:
                    attempt_prompt["repair_feedback"] = {"code": validation_error.code, "message": validation_error.message, "instruction": "修复上次 SQL 的安全/结构问题；只返回要求的 JSON。"}
                payload = sql_generator(attempt_prompt)
                stage("candidate_sql_generation", "completed")
                if not isinstance(payload, dict) or not isinstance(payload.get("summary_sql"), str) or not isinstance(payload.get("group_sql"), str):
                    raise SQLQueryError("invalid_sql", "SQL 生成器必须返回摘要和分组 SQL。")
                stage("candidate_sql_validation", "running")
                candidate_total = validate_sql(payload["summary_sql"], source_profile)
                candidate_group = validate_sql(payload["group_sql"], source_profile)
                generated = True
                stage("candidate_sql_validation", "completed")
                break
            except SQLQueryError as error:
                validation_error = error
                stage("candidate_sql_validation", "failed", error.code)
                if attempt >= max_sql_attempts:
                    candidate_total, candidate_group = canonical_total, canonical_group
                    fallback_reason = "candidate_sql_rejected"
            except Exception as error:
                if getattr(error, "code", None) == "invalid_model_json":
                    validation_error = SQLQueryError("invalid_sql", "SQL 生成器返回格式无法解析。")
                    stage("candidate_sql_validation", "failed", validation_error.code, attempt)
                    if attempt < max_sql_attempts:
                        continue
                    fallback_reason = "candidate_sql_rejected"
                    candidate_total, candidate_group = canonical_total, canonical_group
                    break
                # Model transport/JSON failures are not SQL repairs; use the server compiler.
                stage("candidate_sql_generation", "failed", "model_unavailable")
                candidate_total, candidate_group, generated = canonical_total, canonical_group, False
                fallback_reason = "model_unavailable"
                break
    else:
        sql_attempts = 0
    validated_candidate_sql = (candidate_total, candidate_group) if generated else None
    candidate_summary = candidate_groups = None
    if generated:
        try:
            stage("candidate_sql_execution", "running")
            candidate_summary = _read_for_profile(candidate_total, params, row_limit=1, source_profile=source_profile)
            candidate_groups = _read_for_profile(candidate_group, group_params, source_profile=source_profile)
            stage("candidate_sql_execution", "completed")
        except SQLQueryError as error:
            stage("candidate_sql_execution", "failed", error.code)
            # A database error is not retried; deterministic SQL is the bounded safe fallback.
            candidate_total, candidate_group, generated = canonical_total, canonical_group, False
            fallback_reason = "candidate_execution_failed"
    if not generated:
        candidate_summary = _read_for_profile(canonical_total, params, row_limit=1, source_profile=source_profile)
        candidate_groups = _read_for_profile(canonical_group, group_params, source_profile=source_profile)
    stage("reference_sql_execution", "running")
    reference_summary = _read_for_profile(canonical_total, params, row_limit=1, source_profile=source_profile)
    reference_groups = _read_for_profile(canonical_group, group_params, source_profile=source_profile)
    stage("reference_sql_execution", "completed")
    matching_rows = count_matching_rows(plan, prepared, source_profile)
    def normalize_rows(query_result):
        rows = [{key: str(value) if value is not None else None for key, value in row.items()} for row in query_result["rows"]]
        return sorted(rows, key=lambda row: tuple(sorted((key, value or "") for key, value in row.items())))
    mismatch = normalize_rows(candidate_summary) != normalize_rows(reference_summary) or normalize_rows(candidate_groups) != normalize_rows(reference_groups)
    if mismatch:
        candidate_summary, candidate_groups = reference_summary, reference_groups
        candidate_total, candidate_group, generated = canonical_total, canonical_group, False
        stage("candidate_result_verification", "failed", "result_mismatch")
        fallback_reason = "result_mismatch"
    else:
        # Stable order from deterministic baseline, whether or not candidate is accepted.
        candidate_summary, candidate_groups = reference_summary, reference_groups
        stage("candidate_result_verification", "completed")
    if plan.comparison != "none" and start and end:
        # Keep recursive comparison path on the stable public service.
        stage("result_assembly", "running")
    else:
        stage("result_assembly", "running")
    result = _assemble_query_result(plan, prepared, candidate_summary, candidate_groups, matching_rows, generated,
                                    sql_attempts=sql_attempts, mismatch=mismatch, fallback_reason=fallback_reason,
                                    candidate_sql=validated_candidate_sql, sql_generator=sql_generator, source_profile=source_profile)
    stage("result_assembly", "completed")
    return result


def _assemble_query_result(plan: Any, prepared: dict[str, Any], candidate_summary: dict[str, Any], candidate_groups: dict[str, Any], matching_rows: int, generated: bool, *, sql_attempts: int, mismatch: bool, fallback_reason: str | None, candidate_sql: tuple[str, str] | None = None, sql_generator=None, source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    profile = _profile(source_profile)
    start_text, end_text, start, end = prepared["start_text"], prepared["end_text"], prepared["start"], prepared["end"]
    params = prepared["params"]
    candidate_total = prepared["canonical_total"] if not generated else candidate_summary.get("sql", prepared["canonical_total"])
    candidate_group = prepared["canonical_group"] if not generated else candidate_groups.get("sql", prepared["canonical_group"])
    if generated and candidate_sql:
        candidate_total, candidate_group = candidate_sql
    # Ensure trace records accepted SQL; candidate result objects expose the validated statement.
    summary = candidate_summary["rows"][0] if candidate_summary["rows"] else {}
    metrics = {key: float(summary[key]) if summary.get(key) is not None else None for key in plan.metric_ids}
    dimension_labels = {"date": "日期", "region": "区域（大区）", "channel": "销售渠道", "category": "商品品类", "product": "商品名称"}
    dimension_labels.update({key: _dimension_label(key) for key in profile["dimensions"]})
    groups = []
    for row in candidate_groups["rows"]:
        dimension_values = {dimension_labels[dimension]: (row.get(dimension).isoformat() if hasattr(row.get(dimension), "isoformat") else str(row.get(dimension))) for dimension in plan.group_by}
        groups.append({"dimensions": dimension_values, "metrics": {key: float(row[key]) if row.get(key) is not None else None for key in plan.metric_ids}, "previous_metrics": None, "changes": {}, "row_count": None})
    previous_start = previous_end = None
    previous_result = None
    if plan.comparison != "none" and start and end:
        if plan.comparison == "previous_period":
            width = (end - start).days + 1
            previous_start, previous_end = start - timedelta(days=width), start - timedelta(days=1)
        else:
            def year_back(value: date) -> date:
                try: return value.replace(year=value.year - 1)
                except ValueError: return value.replace(year=value.year - 1, day=28)
            previous_start, previous_end = year_back(start), year_back(end)
        previous_plan = plan.model_copy(deep=True)
        previous_plan.time_range = type(plan.time_range)(kind="custom", start=previous_start.isoformat(), end=previous_end.isoformat())
        previous_plan.comparison = "none"
        previous_result = run_plan(previous_plan, source_profile=profile)
    comparison_values = {}
    if previous_result:
        for key, metric in {key: value["value"] for key, value in previous_result["metrics"].items()}.items():
            current_value, previous_value = metrics.get(key), metric
            comparison_values[key] = {"current": current_value, "previous": previous_value, "delta": round(current_value - previous_value, 4) if current_value is not None and previous_value is not None else None, "change_pct": round((current_value - previous_value) / abs(previous_value) * 100, 2) if current_value is not None and previous_value not in (None, 0) else None}
        previous_groups = {tuple(group["dimensions"].values()): group for group in previous_result["groups"]}
        for group in groups:
            previous_group = previous_groups.get(tuple(group["dimensions"].values()))
            group["previous_metrics"] = previous_group["metrics"] if previous_group else None
            group["changes"] = {}
            for key, current_value in group["metrics"].items():
                old = (previous_group or {}).get("metrics", {}).get(key)
                group["changes"][key] = {"current": current_value, "previous": old, "delta": round(current_value - old, 4) if current_value is not None and old is not None else None, "change_pct": round((current_value - old) / abs(old) * 100, 2) if current_value is not None and old not in (None, 0) else None}
    period_kind = plan.time_range.kind if plan.time_range else "last_n_days"
    limitations = ["日期范围按演示库中最新业务日期计算；演示数据为模拟数据。"] if profile.get("simulated") else ["结果按当前账户批准的 PostgreSQL 语义视图与已确认字段口径计算。"]
    if not generated and sql_generator is not None: limitations.append("模型 SQL 未通过结果等价核对或暂不可用；已回退到服务端确定性 SQL，数值口径保持一致。")
    if plan.request_detail: limitations.append("数据库问数首版仅返回聚合结果，明细查询暂不可用。")
    if not groups and plan.group_by: limitations.append("当前筛选和时间范围内没有匹配记录。")
    chart_type = plan.chart_type
    if plan.group_by and chart_type in {"none", "metric"}: chart_type = "bar"
    metric_labels = {key: profile["metrics"][key].get("label") or METRIC_LABELS.get(key, key) for key in plan.metric_ids}
    chart = None if chart_type in {"none", "table"} else {"type": chart_type, "x_key": plan.group_by[0] if plan.group_by else None, "x_label": dimension_labels.get(plan.group_by[0], "") if plan.group_by else "", "series": [{"metric_id": key, "label": metric_labels[key]} for key in plan.metric_ids], "data": [{"label": " / ".join(str(value) for value in group["dimensions"].values()) if group["dimensions"] else metric_labels[plan.metric_ids[0]], **group["metrics"]} for group in groups]}
    return {"dataset": {"id": profile["id"], "name": profile["name"], "mode": profile["source_type"]}, "period": {"start": start.isoformat() if start else None, "end": end.isoformat() if end else None, "kind": period_kind}, "previous_period": {"start": previous_start.isoformat(), "end": previous_end.isoformat(), "comparison": plan.comparison, "matching_rows": previous_result["sample_scope"]["matching_rows"]} if previous_result else None, "filters": [{"dimension_id": item.dimension_id, "label": dimension_labels.get(item.dimension_id, item.dimension_id), "operator": item.operator, "value": item.value} for item in plan.filters], "metrics": {key: {"label": metric_labels[key], "value": metrics[key], "unit": profile["metrics"][key]["unit"], "formula": profile["metrics"][key]["formula"]} for key in plan.metric_ids}, "comparison": comparison_values, "groups": groups, "drivers": groups[:5], "chart": chart, "details": None, "sample_scope": {"matching_rows": int(matching_rows), "dataset_rows": None, "date_field": profile["dimensions"].get("date", {}).get("column")}, "limitations": limitations, "available_metric_ids": list(profile["metrics"]), "query_trace": {"sql_generated_by_model": generated, "summary_sql": candidate_total, "group_sql": candidate_group, "parameters": params, "candidate_attempts": sql_attempts, "candidate_result_verified": generated and not mismatch, "fallback_reason": fallback_reason}}


def run_plan(plan: Any, sql_generator=None, *, source_profile: dict[str, Any] | None = None, on_stage=None) -> dict[str, Any]:
    """Compatibility entrypoint for dashboard and the legacy ask flow."""
    if on_stage:
        on_stage("baseline_compile", "running", None)
    prepared = prepare_plan_query(plan, source_profile)
    return execute_prepared_plan(plan, prepared, sql_generator, source_profile=source_profile, on_stage=on_stage)

def dashboard_data(requested_range: str, start: str | None, end: str | None, filters: dict[str, str], source_profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the fixed overview from the same PostgreSQL source as NL questions."""
    from app.analysis_service import QueryFilter, QueryPlan, TimeRange

    if requested_range not in {"last_n_days", "all", "custom"}:
        raise SQLQueryError("invalid_date_range", "日期范围选项无效。")
    if requested_range == "custom":
        time_range = TimeRange(kind="custom", start=start, end=end)
    elif requested_range == "all":
        time_range = TimeRange(kind="all")
    else:
        time_range = TimeRange(kind="last_n_days", days=30)
    profile = _profile(source_profile)
    supported = {
        key for key, item in profile["dimensions"].items()
        if "filter" in item["operations"]
    }
    supported_order = tuple(
        key for key in profile["dimensions"]
        if key in supported
    )
    chosen = []
    for key, value in filters.items():
        if value and key not in supported:
            raise SQLQueryError("invalid_dashboard_filter", "该筛选维度在当前数据源中不可用，请清除后重试。")
        if value:
            chosen.append(QueryFilter(dimension_id=key, operator="eq", value=value))
    metric_ids = list(profile["metrics"])
    comparison = "previous_period" if requested_range != "all" else "none"
    def plan(metrics, group_by=(), limit=100):
        return QueryPlan.model_construct(status="query", metric_ids=metrics, time_range=time_range, comparison=comparison if not group_by else "none", filters=chosen, group_by=list(group_by), sort=None, limit=limit, request_detail=False, chart_type="line" if group_by == ("date",) else "bar" if group_by else "metric", clarifying_question=None, reason=None)
    summary = run_plan(plan(metric_ids), source_profile=source_profile)
    # Reuse the full source-approved metric profile so the dashboard can show
    # refund and contribution-profit trends with the same verified semantics.
    trend = run_plan(plan(metric_ids, ("date",), 366), source_profile=source_profile) if "date" in profile["dimensions"] else None
    breakdowns, options = {}, {}
    for key in supported_order:
        column = profile["dimensions"][key]["column"]
        view = profile["relation"] if profile.get("relation") else ("v_valid_item_financials" if profile["dimensions"][key].get("grain") == "item" else "v_valid_order_financials")
        schema = profile["schema"]
        options[key] = {"label": DIMENSION_LABELS.get(key, key), "values": [row["value"] for row in _read_for_profile(f'SELECT DISTINCT "{column}" AS value FROM "{schema}"."{view}" WHERE "{column}" IS NOT NULL ORDER BY "{column}"', source_profile=source_profile)["rows"]]}
        if key not in filters or not filters[key]:
            # Each breakdown is still executed and checked by the same query
            # pipeline; item-grain dimensions use item-level expressions.
            breakdowns[key] = run_plan(plan(metric_ids, (key,), 20), source_profile=source_profile)
    available = [{"key": key, "label": METRIC_LABELS.get(key, key), "formula": profile["metrics"][key]["formula"]} for key in metric_ids]
    return {"dataset": summary["dataset"], "period": summary["period"], "metrics": summary["metrics"], "comparison": summary["comparison"], "available_metrics": available, "unavailable_metrics": [], "conversion_hidden_reason": profile.get("unavailable_metrics", {}).get("conversion_rate"), "filters": filters, "filter_options": options, "trend": trend, "breakdowns": breakdowns, "limitations": summary["limitations"]}
