"""Validated, account-scoped custom metric definitions.

Users choose identifiers and operations from a constrained form. This module
never accepts or evaluates user-provided SQL/formula text.
"""
from __future__ import annotations

import re
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
AGGREGATIONS = {"sum", "avg", "count", "count_distinct", "min", "max"}
UNITS = {"CNY", "count", "percent", "days", "items", "other"}
RULES = {"additive", "semi_additive", "non_additive"}


def _validate_identifier(value: Any, label: str) -> str:
    value = str(value or "")
    if not IDENTIFIER.fullmatch(value):
        raise HTTPException(status_code=422, detail=f"{label}未通过字段名校验。")
    return value


def _aggregate(operation: str, field: str, predicate: str | None) -> str:
    quoted = f'"{field}"'
    if not predicate:
        return {
            "sum": f"SUM({quoted})", "avg": f"AVG({quoted})",
            "count": f"COUNT({quoted})", "count_distinct": f"COUNT(DISTINCT {quoted})",
            "min": f"MIN({quoted})", "max": f"MAX({quoted})",
        }[operation]
    value = "0" if operation == "sum" else "NULL"
    case = f"CASE WHEN {predicate} THEN {quoted} ELSE {value} END"
    return f"COUNT(DISTINCT {case})" if operation == "count_distinct" else f"{operation.upper()}({case})"


def validate_custom_metric(raw: dict[str, Any], available_views: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Validate and normalize one new metric against the active source view."""
    if not isinstance(raw, dict):
        raise HTTPException(status_code=422, detail="自定义指标格式无效。")
    allowed = {"id", "label", "english_name", "definition", "english_definition", "source_view", "field", "operation", "numerator_field", "numerator_operation", "denominator_field", "denominator_operation", "grain", "aggregation_rule", "unit", "scope", "filters", "aliases", "ambiguity_terms"}
    if set(raw) - allowed:
        raise HTTPException(status_code=422, detail="自定义指标包含不支持的字段；不能提交 SQL 或自由公式。")
    label = str(raw.get("label", "")).strip()
    definition = str(raw.get("definition", "")).strip()
    if not label or len(label) > 120 or not definition or len(definition) > 1000:
        raise HTTPException(status_code=422, detail="指标名称和业务定义必填，且定义最多 1,000 字。")
    view = _validate_identifier(raw.get("source_view"), "授权视图")
    view_meta = available_views.get(view)
    if not view_meta:
        raise HTTPException(status_code=422, detail="只能选择当前数据源已授权的语义视图。")
    fields = view_meta.get("columns") or {}
    grain = raw.get("grain")
    if grain not in {"order", "item"} or grain != view_meta.get("grain"):
        raise HTTPException(status_code=422, detail="指标粒度必须与所选授权视图的已确认粒度一致。")
    operation = raw.get("operation")
    if operation not in {*AGGREGATIONS, "ratio"}:
        raise HTTPException(status_code=422, detail="请选择受支持的聚合计算方式。")
    numeric_tokens = ("int", "numeric", "decimal", "real", "double", "float", "money")

    def field(name, op, required=True):
        if not name and not required:
            return ""
        value = _validate_identifier(name, "计算字段")
        if value not in fields:
            raise HTTPException(status_code=422, detail=f"字段 {value} 不属于当前授权视图。")
        if op in {"sum", "avg", "min", "max"} and not any(token in str(fields[value]).lower() for token in numeric_tokens):
            raise HTTPException(status_code=422, detail=f"字段 {value} 不是适用于该计算方式的数值字段。")
        return value

    normalized = {
        "operation": operation,
        "field": "",
        "numerator_field": "", "numerator_operation": "",
        "denominator_field": "", "denominator_operation": "",
    }
    if operation == "ratio":
        numerator_operation = raw.get("numerator_operation")
        denominator_operation = raw.get("denominator_operation")
        if numerator_operation not in AGGREGATIONS or denominator_operation not in AGGREGATIONS:
            raise HTTPException(status_code=422, detail="比率指标需要为分子和分母分别选择聚合方式。")
        numerator_field = field(raw.get("numerator_field"), numerator_operation)
        denominator_field = field(raw.get("denominator_field"), denominator_operation)
        normalized.update({"numerator_operation": numerator_operation, "numerator_field": numerator_field, "denominator_operation": denominator_operation, "denominator_field": denominator_field})
    else:
        calc_field = field(raw.get("field"), operation)
        normalized["field"] = calc_field

    filters = raw.get("filters") or []
    if not isinstance(filters, list) or len(filters) > 8:
        raise HTTPException(status_code=422, detail="指标过滤条件最多 8 项。")
    clean_filters = []
    for item in filters:
        if not isinstance(item, dict) or set(item) - {"field", "operator", "value"}:
            raise HTTPException(status_code=422, detail="过滤条件格式无效。")
        filter_field = _validate_identifier(item.get("field"), "过滤字段")
        operator = item.get("operator")
        value = item.get("value")
        if filter_field not in fields or operator not in {"eq", "in"}:
            raise HTTPException(status_code=422, detail="过滤条件只能使用授权视图字段和等于/包含操作。")
        if operator == "in":
            if not isinstance(value, list) or not 1 <= len(value) <= 20:
                raise HTTPException(status_code=422, detail="包含过滤需提供 1 至 20 个值。")
        elif isinstance(value, (dict, list)) or value is None:
            raise HTTPException(status_code=422, detail="等于过滤值必须是文本、数字或布尔值。")
        data_type = str(fields[filter_field]).lower()
        def cast_filter_value(item_value):
            if any(token in data_type for token in numeric_tokens):
                try:
                    number = float(item_value)
                except (TypeError, ValueError) as error:
                    raise HTTPException(status_code=422, detail=f"字段 {filter_field} 的过滤值必须是数字。") from error
                return int(number) if any(token in data_type for token in ("int", "serial")) and number.is_integer() else number
            if "bool" in data_type:
                if isinstance(item_value, bool): return item_value
                if str(item_value).strip().lower() in {"true", "1", "是"}: return True
                if str(item_value).strip().lower() in {"false", "0", "否"}: return False
                raise HTTPException(status_code=422, detail=f"字段 {filter_field} 的过滤值必须是布尔值。")
            return str(item_value)
        value = [cast_filter_value(item_value) for item_value in value] if operator == "in" else cast_filter_value(value)
        clean_filters.append({"field": filter_field, "operator": operator, "value": value})

    metric_id = str(raw.get("id") or f"custom_{uuid4().hex[:16]}")
    if not re.fullmatch(r"custom_[a-f0-9]{16}", metric_id):
        raise HTTPException(status_code=422, detail="自定义指标 ID 格式无效。")
    aliases = _clean_terms(raw.get("aliases", []), "常用说法")
    ambiguity_terms = _clean_terms(raw.get("ambiguity_terms", []), "歧义词")
    unit = raw.get("unit", "other")
    aggregation_rule = raw.get("aggregation_rule", "additive" if operation == "sum" else "non_additive")
    if unit not in UNITS or aggregation_rule not in RULES:
        raise HTTPException(status_code=422, detail="单位或可聚合规则无效。")
    scope = str(raw.get("scope", "")).strip()
    if not scope or len(scope) > 500:
        raise HTTPException(status_code=422, detail="请填写指标适用范围，最多 500 字。")
    return {
        "id": metric_id, "label": label,
        "english_name": str(raw.get("english_name", "")).strip()[:120],
        "definition": definition,
        "english_definition": str(raw.get("english_definition", "")).strip()[:1000],
        "source_view": view, "grain": grain, **normalized,
        "aggregation_rule": aggregation_rule, "unit": unit, "scope": scope,
        "filters": clean_filters, "aliases": aliases,
        "ambiguity_terms": ambiguity_terms,
    }


def _clean_terms(raw: Any, label: str) -> list[str]:
    if not isinstance(raw, list) or len(raw) > 40:
        raise HTTPException(status_code=422, detail=f"{label}数量最多 40 项。")
    output, seen = [], set()
    for value in raw:
        term = str(value).strip()
        key = re.sub(r"[\W_]+", "", term.casefold())
        if not term or len(term) > 80 or len(key) < 2:
            raise HTTPException(status_code=422, detail=f"{label}需至少 2 个有效字符且不超过 80 字。")
        if key not in seen:
            output.append(term)
            seen.add(key)
    return output


def custom_metric_profile(metric: dict[str, Any]) -> dict[str, Any]:
    """Compile a normalized metric definition into safe aggregate expressions."""
    predicate_parts = []
    parameters: dict[str, Any] = {}
    for index, item in enumerate(metric.get("filters", [])):
        name = f"cm_{metric['id']}_{index}"
        if item["operator"] == "eq":
            predicate_parts.append(f'"{item["field"]}" = :{name}')
            parameters[name] = item["value"]
        else:
            refs = []
            for value_index, value in enumerate(item["value"]):
                value_name = f"{name}_{value_index}"
                refs.append(f":{value_name}")
                parameters[value_name] = value
            predicate_parts.append(f'"{item["field"]}" IN ({", ".join(refs)})')
    predicate = " AND ".join(predicate_parts) or None
    if metric["operation"] == "ratio":
        numerator = _aggregate(metric["numerator_operation"], metric["numerator_field"], predicate)
        denominator = _aggregate(metric["denominator_operation"], metric["denominator_field"], predicate)
        expression = f"({numerator}) / NULLIF(({denominator}), 0)"
        formula_text = f'{metric["numerator_operation"].upper()}({metric["numerator_field"]}) / NULLIF({metric["denominator_operation"].upper()}({metric["denominator_field"]}), 0)'
    else:
        expression = _aggregate(metric["operation"], metric["field"], predicate)
        formula_text = f'{metric["operation"].upper()}({metric["field"]})'
    if metric.get("filters"):
        formula_text += "（已应用固定过滤条件）"
    return {
        "unit": metric["unit"], "order_expression": expression,
        "item_expression": expression, "formula": formula_text,
        "label": metric["label"], "grain": metric["grain"],
        "source_view": metric["source_view"], "parameters": parameters,
        "custom": True, "aggregation_rule": metric["aggregation_rule"],
        "scope": metric["scope"],
    }
