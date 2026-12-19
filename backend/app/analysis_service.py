from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.business_semantics import (
    CATALOG_VERSION,
    DIMENSION_LABELS,
    DIMENSION_SEMANTICS,
    METRIC_LABELS,
    METRIC_SEMANTICS,
    SQL_DEMO_PROFILE,
    resolve_business_clarification,
    retrieve_business_context,
)
from app.models import Conversation, ManagedPostgresSource, QueryTurn, UserSession, utc_now
from app.prompts import load_prompt
from app.demo_business import get_demo_business_source
from app.user_semantics import get_semantic_override, semantic_aliases, semantic_ambiguities, semantic_labels
from app.custom_metrics import custom_metric_profile
from app.sql_query_service import (SQLQueryError, prepare_plan_query,
    execute_readonly, validate_sql, execute_reference_query,
    count_matching_rows, rows_equal, _assemble_query_result, _profile as default_sql_profile,
    run_plan as run_database_plan)


class AnalysisFailure(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _apply_semantic_display_labels(result: dict[str, Any], config: dict) -> None:
    """Apply editable presentation labels only; IDs, formulas and SQL stay fixed."""
    labels = semantic_labels(config or {"metrics": {}, "dimensions": {}})
    for key, value in (result.get("metrics") or {}).items():
        if key in labels and labels[key].get("label"):
            value["label"] = labels[key]["label"]
    for item in result.get("filters") or []:
        key = item.get("dimension_id")
        if key in labels and labels[key].get("label"):
            item["label"] = labels[key]["label"]
    chart = result.get("chart") or {}
    dimension_id = chart.get("x_key")
    if dimension_id in labels and labels[dimension_id].get("label"):
        chart["x_label"] = labels[dimension_id]["label"]
    for series in chart.get("series") or []:
        key = series.get("metric_id")
        if key in labels and labels[key].get("label"):
            series["label"] = labels[key]["label"]
    if not chart.get("x_key") and len(chart.get("series") or []) == 1:
        metric_id = chart["series"][0].get("metric_id")
        if metric_id in labels and chart.get("data"):
            chart["data"][0]["label"] = labels[metric_id]["label"]


class TimeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["all", "last_n_days", "custom"]
    days: int | None = Field(default=None, ge=1, le=3650)
    start: str | None = None
    end: str | None = None


class QueryFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dimension_id: str = Field(min_length=1, max_length=40)
    operator: Literal["eq", "in"]
    value: str | int | float | bool | list[str | int | float | bool]


class QuerySort(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_id: str = Field(min_length=1, max_length=40)
    direction: Literal["asc", "desc"]


class QueryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["query", "clarify", "unsupported"]
    metric_ids: list[str] = Field(default_factory=list, max_length=3)
    time_range: TimeRange | None = None
    comparison: Literal["none", "previous_period", "previous_year"] = "none"
    filters: list[QueryFilter] = Field(default_factory=list, max_length=8)
    group_by: list[str] = Field(default_factory=list, max_length=2)
    sort: QuerySort | None = None
    limit: int = Field(default=10, ge=1, le=366)
    request_detail: bool = False
    chart_type: Literal["line", "bar", "table", "metric", "none"] = "metric"
    clarifying_question: str | None = Field(default=None, max_length=400)
    reason: str | None = Field(default=None, max_length=800)

    @model_validator(mode="after")
    def check_status_fields(self):
        if self.status == "query" and not self.metric_ids:
            raise ValueError("query plan must include at least one metric")
        if self.status == "clarify" and not self.clarifying_question:
            raise ValueError("clarify plan must include a question")
        if self.status == "unsupported" and not self.reason:
            raise ValueError("unsupported plan must include a reason")
        if len(set(self.metric_ids)) != len(self.metric_ids) or len(set(self.group_by)) != len(self.group_by):
            raise ValueError("duplicate metric or dimension")
        return self


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conclusion: str = Field(max_length=800)
    key_changes: list[str] = Field(default_factory=list, max_length=5)
    drivers: list[str] = Field(default_factory=list, max_length=5)
    trend_evidence: list[str] = Field(default_factory=list, max_length=5)
    limitations: list[str] = Field(default_factory=list, max_length=5)
    follow_up_questions: list[str] = Field(default_factory=list, max_length=3)


DIMENSION_METRIC_KEYS = set(DIMENSION_LABELS) - {"date", "order_status"}
CANCEL_MARKERS = ("取消", "作废", "关闭", "cancel", "void")
NUMERIC_RE = re.compile(r"(?<![\w])[-+]?\d[\d,]*(?:\.\d+)?%?")
QUERY_INTENT_RE = re.compile(r"(?:多少|几(?:个|笔|单|件|元|块)?|查询|查一下|查查|查看|看看|统计|分析|趋势|变化|对比|比较|排名|排行|分布|最高|最低|增长|下降|是多少|有多少|能否|请问)", re.I)
EXPLICIT_TIME_SCOPE_RE = re.compile(
    r"(?:最近|近|过去|前)\s*\d+\s*(?:天|日|周|星期|个月|月|季度|年)"
    r"|(?:最近|近|过去)(?:一|一个|两|二|三|四|五|六|七|八|九|十)?(?:天|日|周|星期|个月|月|季度|年)"
    r"|(?:本周|上周|这周|本月|上月|这个月|上个月|本季度|上季度|今年|去年|本年|昨天|今日|今天)"
    r"|(?:全部时间|全部历史|所有时间|不限时间|历史以来|全部数据|全量数据)"
    r"|\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b"
)


def _has_explicit_time_scope(question: str) -> bool:
    return bool(EXPLICIT_TIME_SCOPE_RE.search(question))


def _requested_day_count(question: str) -> int | None:
    match = re.search(r"(?:最近|近|过去|前)\s*(\d+)\s*天", question)
    if not match:
        return None
    return int(match.group(1))


def _previous_explicit_time_range(previous_turns: list[QueryTurn]) -> TimeRange | None:
    """Only inherit a period the user explicitly requested in this conversation."""
    for turn in reversed(previous_turns):
        if turn.status != "query" or not _has_explicit_time_scope(turn.question):
            continue
        raw_range = (turn.plan or {}).get("time_range")
        if raw_range:
            try:
                return TimeRange.model_validate(raw_range)
            except ValidationError:
                continue
    return None


def _call_model(system_prompt: str, user_content: dict[str, Any], *, json_mode: bool = True) -> str:
    if not settings.deepseek_api_key or not settings.deepseek_model.strip():
        raise AnalysisFailure("model_not_configured", "智能问数暂不可用：请在服务端配置 DEEPSEEK_API_KEY 和 DEEPSEEK_MODEL。提问已保存。")
    payload: dict[str, Any] = {
        "model": settings.deepseek_model.strip(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_content, ensure_ascii=False, separators=(",", ":"))},
        ],
        "temperature": 0,
        "max_tokens": settings.deepseek_max_tokens,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    request = urllib.request.Request(
        f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {settings.deepseek_api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        for attempt in range(2):
            with urllib.request.urlopen(request, timeout=settings.deepseek_timeout_seconds) as response:
                response_data = json.loads(response.read())
            content = response_data["choices"][0]["message"].get("content")
            if isinstance(content, str) and content.strip():
                return content
            if attempt == 0:
                continue
        raise AnalysisFailure("model_empty_response", "AI 模型连续返回空内容，本次未生成分析结果。请稍后重试；提问已保存。")
    except AnalysisFailure:
        raise
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            message = "DeepSeek API 密钥无效或无权限，请检查服务端配置。提问已保存。"
        elif error.code == 429:
            message = "DeepSeek API 当前请求较多或额度受限，请稍后重试。提问已保存。"
        else:
            message = f"DeepSeek API 暂时返回错误（HTTP {error.code}），请稍后重试。提问已保存。"
        raise AnalysisFailure("model_http_error", message) from error
    except TimeoutError as error:
        raise AnalysisFailure("model_timeout", "DeepSeek API 响应超时，请稍后重试。提问已保存。") from error
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", None)
        if isinstance(reason, TimeoutError):
            raise AnalysisFailure("model_timeout", "DeepSeek API 响应超时，请稍后重试。提问已保存。") from error
        raise AnalysisFailure("model_network_error", "暂时无法连接 DeepSeek API，请检查网络和服务端地址。提问已保存。") from error
    except (KeyError, IndexError, json.JSONDecodeError, TypeError) as error:
        raise AnalysisFailure("model_bad_response", "DeepSeek API 响应格式异常，请检查模型配置后重试。提问已保存。") from error


def _json_object(content: str, label: str) -> dict[str, Any]:
    try:
        value = json.loads(content)
    except json.JSONDecodeError as error:
        raise AnalysisFailure("invalid_model_json", f"{label}返回的 JSON 无法解析；本次没有执行未校验的计划。") from error
    if not isinstance(value, dict):
        raise AnalysisFailure("invalid_model_json", f"{label}必须返回 JSON 对象。")
    return value


def _make_plan(
    question: str,
    dataset: Any,
    mappings: dict[str, dict[str, Any]],
    dimensions: dict[str, Any],
    previous_turns: list[QueryTurn],
    *,
    account_aliases: dict[str, list[str]] | None = None,
    account_ambiguities: list[dict] | None = None,
    semantic_overrides: dict | None = None,
    question_vocabulary: dict[str, Any] | None = None,
    sql_mode: bool = False,
    sql_source_profile: dict[str, Any] | None = None,
    on_attempt=None,
) -> QueryPlan:
    if not sql_mode:
        raise AnalysisFailure("unsupported_data_mode", "当前问数只支持 PostgreSQL 数据源。")
    metric_profile = (sql_source_profile or SQL_DEMO_PROFILE).get("metrics", SQL_DEMO_PROFILE["metrics"])
    dimension_profile = (sql_source_profile or SQL_DEMO_PROFILE).get("dimensions", SQL_DEMO_PROFILE["dimensions"])
    supported_metrics = list(metric_profile)
    supported_dimensions = list(dimension_profile)
    unavailable_metrics = (sql_source_profile or SQL_DEMO_PROFILE).get("unavailable_metrics", {})
    profile_name = (sql_source_profile or SQL_DEMO_PROFILE).get("name", SQL_DEMO_PROFILE["name"])
    profile_id = (sql_source_profile or SQL_DEMO_PROFILE).get("source_type", (sql_source_profile or SQL_DEMO_PROFILE).get("id", "business_demo_postgresql"))
    semantic_labels_by_id = semantic_labels(semantic_overrides or {"metrics": {}, "dimensions": {}})
    context = {
        "dataset": {"name": profile_name, "source_type": profile_id, "simulated": bool((sql_source_profile or SQL_DEMO_PROFILE).get("simulated", True))},
        "metrics": [{"id": key, "label": semantic_labels_by_id.get(key, {}).get("label") or metric_profile[key].get("label") or METRIC_LABELS.get(key, key), "english_name": semantic_labels_by_id.get(key, {}).get("english_name", ""), "aliases": [*semantic_labels_by_id.get(key, {}).get("aliases", []), *([semantic_labels_by_id[key].get("label")] if semantic_labels_by_id.get(key, {}).get("label") else [])], "definition": semantic_labels_by_id.get(key, {}).get("definition", "") or metric_profile[key].get("definition", ""), "english_definition": semantic_labels_by_id.get(key, {}).get("english_definition", ""), "available": True, "formula": metric_profile[key]["formula"], "unit": metric_profile[key].get("unit", ""), "scope": semantic_labels_by_id.get(key, {}).get("scope") or metric_profile[key].get("scope", ""), "grain": semantic_labels_by_id.get(key, {}).get("grain") or metric_profile[key].get("grain"), "aggregation_rule": semantic_labels_by_id.get(key, {}).get("aggregation_rule") or metric_profile[key].get("aggregation_rule"), "fixed_filters": metric_profile[key].get("parameters", {})} for key in supported_metrics],
        "dimensions": [{"id": key, "label": semantic_labels_by_id.get(key, {}).get("label", DIMENSION_LABELS.get(key, key)), "english_name": semantic_labels_by_id.get(key, {}).get("english_name", ""), "definition": semantic_labels_by_id.get(key, {}).get("definition", ""), "english_definition": semantic_labels_by_id.get(key, {}).get("english_definition", ""), "field": dimension_profile[key]["column"], "type": "date" if key == "date" else "text"} for key in supported_dimensions],
        "filterable_ids": [key for key, item in dimension_profile.items() if "filter" in item["operations"]],
        "unavailable_metrics": unavailable_metrics,
        "confirmed_mapping_only": bool(sql_source_profile and not sql_source_profile.get("simulated")),
        "order_status_rules": {"valid": SQL_DEMO_PROFILE.get("valid_order_statuses", []), "excluded": SQL_DEMO_PROFILE.get("excluded_order_statuses", []), "refund_policy": SQL_DEMO_PROFILE.get("refund_order_policy", "")},
    }
    vocabulary = question_vocabulary or retrieve_business_context(question, account_aliases=account_aliases, account_ambiguities=account_ambiguities)
    for semantic_id, item in semantic_labels_by_id.items():
        if semantic_id in vocabulary.get("matched_definitions", {}):
            vocabulary["matched_definitions"][semantic_id] = {
                **vocabulary["matched_definitions"][semantic_id],
                "definition": item.get("definition") or vocabulary["matched_definitions"][semantic_id].get("definition"),
                "display_label": item.get("label"),
                "english_name": item.get("english_name", ""),
                "english_definition": item.get("english_definition", ""),
            }
    for custom_metric in (semantic_overrides or {}).get("custom_metrics", []):
        semantic_id = custom_metric.get("id")
        if semantic_id in vocabulary.get("matched_definitions", {}):
            vocabulary["matched_definitions"][semantic_id].update({
                "display_label": custom_metric.get("label"),
                "formula": metric_profile.get(semantic_id, {}).get("formula", ""),
                "unit": custom_metric.get("unit", ""),
                "scope": custom_metric.get("scope", ""),
                "grain": custom_metric.get("grain"),
                "aggregation_rule": custom_metric.get("aggregation_rule"),
            })
    context["question_vocabulary"] = vocabulary

    # Deterministic guardrails run before the model. Business shorthand must not
    # silently resolve to a metric whose meaning is unclear or unsupported.
    if vocabulary.get("unsupported_term_reason"):
        return QueryPlan(status="unsupported", reason=vocabulary["unsupported_term_reason"])
    if vocabulary.get("ambiguities"):
        return QueryPlan(status="clarify", clarifying_question=vocabulary["ambiguities"][0]["clarifying_question"])
    if vocabulary.get("alias_collisions"):
        collision = vocabulary["alias_collisions"][0]
        overrides_by_id = semantic_labels(semantic_overrides or {"metrics": {}, "dimensions": {}})
        labels = [overrides_by_id.get(key, {}).get("label") or METRIC_LABELS.get(key) or DIMENSION_LABELS.get(key) or key for key in collision["concept_ids"]]
        return QueryPlan(
            status="clarify",
            clarifying_question=f"你设置的别名“{collision['term']}”对应多个口径（{'、'.join(labels)}），请明确想查询哪一个。",
        )
    unavailable = (sql_source_profile or SQL_DEMO_PROFILE).get("unavailable_metrics", {})
    for metric_id in vocabulary.get("matched_concept_ids", []):
        if metric_id in unavailable:
            return QueryPlan(
                status="unsupported",
                reason=f"{unavailable[metric_id]}可以改问净销售额、有效订单数或其他已支持指标。",
            )
    semantic_answer = _semantic_definition_answer(question, vocabulary, semantic_overrides, sql_source_profile or SQL_DEMO_PROFILE)
    if semantic_answer:
        # Keep the existing response contract; the response_kind in the turn
        # context lets the UI label this as a definition instead of a refusal.
        return QueryPlan(status="unsupported", reason=semantic_answer)
    if not QUERY_INTENT_RE.search(question):
        return QueryPlan(
            status="clarify",
            clarifying_question="你想了解这个说法的含义，还是要查询它对应指标的数值？如需问数，请说明要查的时间范围。",
        )
    # Reuse an earlier validated plan for an identical question in this dataset-bound
    # conversation. The semantic checks below still run on every turn.
    normalized_question = re.sub(r"\s+", "", question).casefold()
    prior_identical = next((turn for turn in reversed(previous_turns) if re.sub(r"\s+", "", turn.question).casefold() == normalized_question and turn.status in {"query", "clarify", "unsupported"} and turn.plan), None)
    if prior_identical:
        try:
            plan = QueryPlan.model_validate(prior_identical.plan)
        except ValidationError:
            prior_identical = None
    if not prior_identical:
        history = [{"question": turn.question, "plan": turn.plan} for turn in previous_turns[-6:]]
        if on_attempt: on_attempt(1)
        raw = _call_model(load_prompt("query_planner_system.txt"), {
        "question": question,
        "dataset_and_allowed_semantics": context,
        "previous_turns_same_conversation": history,
        "required_json_schema": load_prompt("query_plan.schema.json", raw=True),
        })
        try:
            plan = QueryPlan.model_validate(_json_object(raw, "查询规划器"))
        except (ValidationError, AnalysisFailure) as error:
            if isinstance(error, AnalysisFailure) and error.code != "invalid_model_json":
                raise
            # A single constrained retry addresses transient truncation/format drift.
            try:
                if on_attempt: on_attempt(2)
                raw = _call_model(load_prompt("query_planner_system.txt") + "\n\n重试要求：上次输出无效。现在只返回一个完整、合法且符合 schema 的 JSON 对象。", {
                    "question": question,
                    "dataset_and_allowed_semantics": context,
                    "previous_turns_same_conversation": history,
                    "required_json_schema": load_prompt("query_plan.schema.json", raw=True),
                })
                plan = QueryPlan.model_validate(_json_object(raw, "查询规划器重试"))
            except (ValidationError, AnalysisFailure) as retry_error:
                raise AnalysisFailure("invalid_query_plan", "查询规划器连续两次未返回有效计划；没有执行查询。提问已保存，请稍后重试或简化问题。") from retry_error
    if plan.status != "query":
        return plan
    # Never let the planner invent a default reporting period. A prior explicit
    # period may carry into a follow-up in the same conversation; otherwise ask.
    if not _has_explicit_time_scope(question):
        inherited_range = _previous_explicit_time_range(previous_turns)
        if inherited_range is not None:
            plan.time_range = inherited_range
        else:
            return QueryPlan(
                status="clarify",
                clarifying_question="你想查询哪个时间范围？请说明最近多少天、全部历史，或给出起止日期。确认后我再执行查询。",
            )
    elif plan.time_range is None:
        return QueryPlan(
            status="clarify",
            clarifying_question="我识别到你提到了时间范围，但没能确认具体区间。请说明最近多少天、全部历史，或给出起止日期。",
        )
    requested_days = _requested_day_count(question)
    if requested_days is not None and (plan.time_range.kind != "last_n_days" or plan.time_range.days != requested_days):
        return QueryPlan(
            status="clarify",
            clarifying_question=f"你指定的是最近{requested_days}天，但计划中的时间范围与之不一致。请确认是否按最近{requested_days}天查询。",
        )
    if re.search(r"(?:全部时间|全部历史|所有时间|不限时间|历史以来|全部数据|全量数据)", question) and plan.time_range.kind != "all":
        return QueryPlan(
            status="clarify",
            clarifying_question="你指定了全部历史数据，但计划时间范围与之不一致。请确认是否按全部历史查询。",
        )
    return _validate_plan_for_dataset(plan, dataset, mappings, dimensions, sql_mode=sql_mode, sql_source_profile=sql_source_profile)


def _validate_plan_for_dataset(
    plan: QueryPlan,
    dataset: Any,
    mappings: dict[str, dict[str, Any]],
    dimensions: dict[str, Any],
    *,
    sql_mode: bool = False,
    sql_source_profile: dict[str, Any] | None = None,
) -> QueryPlan:
    """Apply server authorization and resource rules to a parsed plan."""
    if plan.status != "query":
        return plan
    if not sql_mode:
        raise AnalysisFailure("unsupported_data_mode", "当前问数只支持 PostgreSQL 数据源。")
    if plan.time_range is None:
        return QueryPlan(
            status="clarify",
            clarifying_question="请先说明要查询的时间范围：最近多少天、全部历史，或自定义起止日期。",
        )
    if plan.group_by == ["date"]:
        if plan.time_range and plan.time_range.kind == "last_n_days":
            plan.limit = min(plan.time_range.days or 30, 366)
        elif plan.time_range and plan.time_range.kind == "custom":
            try:
                count = (date.fromisoformat(plan.time_range.end or "") - date.fromisoformat(plan.time_range.start or "")).days + 1
                plan.limit = min(count, 366)
            except ValueError:
                pass
        else:
            plan.limit = 366
    profile = sql_source_profile or SQL_DEMO_PROFILE
    allowed_metrics = set(profile["metrics"])
    if set(plan.metric_ids) - allowed_metrics:
        raise AnalysisFailure("unavailable_metric", "查询计划引用了当前数据集不可用的指标；没有执行查询。")
    allowed_dimensions = set(dimensions)
    if set(plan.group_by) - allowed_dimensions:
        raise AnalysisFailure("unknown_dimension", "查询计划引用了当前数据集未确认的维度；没有执行查询。")
    if any(item.dimension_id not in allowed_dimensions - {"date"} for item in plan.filters):
        raise AnalysisFailure("unknown_filter", "查询计划包含当前数据集不支持的筛选字段；没有执行查询。")
    if set(plan.group_by) - set(profile["dimensions"]) or any(item.dimension_id not in profile["dimensions"] for item in plan.filters):
        raise AnalysisFailure("unknown_dimension", "查询计划包含当前数据源未开放的维度；没有执行查询。")
    if plan.sort and plan.sort.metric_id not in allowed_metrics:
        raise AnalysisFailure("invalid_sort", "排序指标未确认或不可用；没有执行查询。")
    if plan.limit > 20 and plan.group_by != ["date"]:
        raise AnalysisFailure("query_limit_exceeded", "非日期分组最多返回 20 组；没有执行查询。")
    if plan.time_range and plan.time_range.kind != "all" and "date" not in dimensions:
        return QueryPlan(status="unsupported", reason="当前数据集没有已确认的日期字段，不能按日期筛选或进行趋势/周期对比。你可以改问全部数据的汇总结果。")
    if plan.group_by.count("date") and "date" not in dimensions:
        return QueryPlan(status="unsupported", reason="当前数据集没有已确认的日期字段，不能进行趋势分析。")
    if plan.comparison != "none" and "date" not in dimensions:
        return QueryPlan(status="unsupported", reason="当前数据集没有已确认的日期字段，不能进行周期对比。")
    if plan.comparison != "none" and plan.time_range and plan.time_range.kind == "all":
        return QueryPlan(status="unsupported", reason="全部历史数据没有可定义的上一周期；请指定最近天数或自定义日期范围再比较。")
    if plan.time_range and plan.time_range.kind == "custom":
        try:
            start, end = date.fromisoformat(plan.time_range.start or ""), date.fromisoformat(plan.time_range.end or "")
        except ValueError as error:
            raise AnalysisFailure("invalid_date_range", "自定义日期必须使用 YYYY-MM-DD 格式。") from error
        if end < start or (end - start).days > 3650:
            raise AnalysisFailure("invalid_date_range", "自定义日期范围无效或超过 10 年。")
    for filter_item in plan.filters:
        values = filter_item.value if isinstance(filter_item.value, list) else [filter_item.value]
        if not values or len(values) > 20 or any(isinstance(value, str) and len(value) > 120 for value in values):
            raise AnalysisFailure("invalid_filter_value", "筛选值数量或长度超过安全限制。")
    return plan


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value), 4)


def _resolved_semantic_context(
    plan: QueryPlan | None,
    context_snapshot: dict[str, Any],
    semantic_overrides: dict[str, Any] | None,
    source_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the authoritative semantic context shared with result interpretation."""
    if plan is None:
        return {}
    labels = semantic_labels(semantic_overrides or {})
    metric_ids = list(plan.metric_ids)
    dimension_ids = list(plan.group_by)
    resolved_ids = set(metric_ids) | set(dimension_ids) | {item.dimension_id for item in plan.filters}
    matched_terms = [
        item for item in context_snapshot.get("matched_business_terms", [])
        if item.get("concept_id") in resolved_ids
    ]
    metric_profiles = (source_profile or {}).get("metrics", {})
    resolved_metrics = []
    for key in metric_ids:
        configured = labels.get(key, {})
        compiled = metric_profiles.get(key, {})
        resolved_metrics.append({
            "id": key,
            "label": configured.get("label") or compiled.get("label") or METRIC_LABELS.get(key, key),
            "english_name": configured.get("english_name", ""),
            "definition": configured.get("definition", ""),
            "english_definition": configured.get("english_definition", ""),
            "formula": compiled.get("formula", ""),
            "unit": compiled.get("unit", ""),
            "scope": configured.get("scope") or compiled.get("scope", ""),
            "grain": configured.get("grain") or compiled.get("grain"),
            "aggregation_rule": configured.get("aggregation_rule") or compiled.get("aggregation_rule"),
            "source_view": configured.get("source_view") or compiled.get("source_view", ""),
            "fixed_filters": configured.get("filters") or compiled.get("parameters", {}),
        })
    return {
        "metric_ids": metric_ids,
        "metrics": resolved_metrics,
        "dimension_ids": dimension_ids,
        "matched_terms": matched_terms,
    }


DEFINITION_INTENT_RE = re.compile(r"(?:什么是|是什么|什么意思|什么含义|含义|定义|口径|计算方式|怎么计算|如何计算|怎么算|代表什么|解释一下|介绍一下)")


def _semantic_definition_answer(
    question: str,
    vocabulary: dict[str, Any],
    semantic_overrides: dict[str, Any] | None,
    source_profile: dict[str, Any],
) -> str | None:
    """Answer recognized metric/dimension meaning questions without running SQL."""
    if not DEFINITION_INTENT_RE.search(question):
        return None
    labels = semantic_labels(semantic_overrides or {})
    profile_metrics = source_profile.get("metrics", {})
    profile_dimensions = source_profile.get("dimensions", {})
    matched_ids = vocabulary.get("matched_concept_ids", [])
    supported_ids = [key for key in matched_ids if key in profile_metrics or key in profile_dimensions]
    if not supported_ids:
        return None

    matched_terms = vocabulary.get("matched_terms", [])
    explanations: list[str] = []
    for semantic_id in supported_ids:
        is_metric = semantic_id in profile_metrics
        label = labels.get(semantic_id, {}).get("label") or (METRIC_LABELS if is_metric else DIMENSION_LABELS).get(semantic_id, semantic_id)
        custom = labels.get(semantic_id, {})
        catalog = (METRIC_SEMANTICS if is_metric else DIMENSION_SEMANTICS).get(semantic_id, profile_metrics.get(semantic_id, {}))
        definition = custom.get("definition") or catalog.get("definition")
        terms = [item for item in matched_terms if item.get("concept_id") == semantic_id]
        account_terms = [item.get("term", "") for item in terms if item.get("source") == "account_alias"]
        built_in_terms = [item.get("term", "") for item in terms if item.get("source") != "account_alias"]
        if account_terms:
            lead = f"按当前账户配置，“{'、'.join(dict.fromkeys(account_terms))}”是“{label}”的自定义别名。"
        elif built_in_terms:
            lead = f"“{'、'.join(dict.fromkeys(built_in_terms))}”对应“{label}”。"
        else:
            lead = f"“{label}”"
        formula = catalog.get("formula") if catalog.get("custom") else None
        unit = custom.get("unit") or catalog.get("unit")
        scope = custom.get("scope") or catalog.get("scope")
        extra = [f"计算方式：{formula}" for formula in [formula] if formula]
        extra.extend([f"单位：{unit}" for unit in [unit] if unit])
        extra.extend([f"适用范围：{scope}" for scope in [scope] if scope])
        suffix = " ".join([*([f"业务口径：{definition}"] if definition else []), *extra])
        explanations.append(f"{lead}{f' {suffix}' if suffix else ''}")

    answer = " ".join(explanations) + " 这是语义口径说明，本轮没有执行数据查询。需要查看数值时，请明确询问指标和范围，例如“最近30天的 GP 是多少”。"
    return answer if len(answer) <= 800 else answer[:799].rstrip() + "…"


def _explain(
    question: str,
    result: dict[str, Any],
    semantic_context: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str | None]:
    # Detail records are never placed in model context.
    factual = {key: value for key, value in result.items() if key not in {"details", "query_trace"}}
    try:
        raw = _call_model(load_prompt("result_interpreter_system.txt"), {
            "question": question,
            "resolved_semantics": semantic_context or {},
            "verified_result": factual,
        })
        explanation = Explanation.model_validate(_json_object(raw, "结果解释器")).model_dump()
        text = json.dumps(explanation, ensure_ascii=False)
        if NUMERIC_RE.search(text):
            raise ValueError("interpreter included unverified numeric text")
        # No number is needed in narrative; numerical facts remain in the verified result panel.
        if not explanation["conclusion"]:
            raise ValueError("empty conclusion")
        return explanation, None
    except Exception:
        # Interpretation is an optional presentation step. Preserve the already
        # verified result for provider, transport, payload and schema failures.
        warning = "AI 文字解读暂不可用；下方展示的数值和图表来自已完成的服务端计算。"
        return {
            "conclusion": "查询已由服务端完成。请查看下方指标卡、对比表和明细；暂未生成 AI 文字解读。",
            "key_changes": [], "drivers": [], "trend_evidence": [],
            "limitations": list(dict.fromkeys([*result.get("limitations", []), warning])), "follow_up_questions": [],
        }, warning


def _principal_scope(session: UserSession) -> dict[str, Any]:
    return {"mode": session.mode, "owner_user_id": session.user_id, "session_id": session.id if session.mode == "demo" else None}


def _active_sql_profile(sql_source_profile: dict[str, Any] | None) -> dict[str, Any]:
    """Return a mutable runtime profile without dropping the demo DB connection."""
    profile = dict(sql_source_profile or default_sql_profile())
    profile["metrics"] = dict(profile.get("metrics", {}))
    return profile


def _conversation_query(session: UserSession):
    query = select(Conversation).options(selectinload(Conversation.turns))
    if session.mode == "demo":
        return query.where(Conversation.mode == "demo", Conversation.session_id == session.id)
    return query.where(Conversation.mode == "user", Conversation.owner_user_id == session.user_id)


def serialize_conversation(conversation: Conversation, *, include_turns: bool = False) -> dict[str, Any]:
    value = {
        "id": str(conversation.id),
        "title": conversation.title,
        "dataset_id": str(conversation.dataset_id) if conversation.dataset_id else None,
        "data_source_id": conversation.data_source_id,
        "dataset_name": conversation.dataset_name_snapshot,
        "mode": conversation.mode,
        "created_at": conversation.created_at.isoformat(),
        "updated_at": conversation.updated_at.isoformat(),
        "turn_count": len(conversation.turns),
        "last_question": conversation.turns[-1].question if conversation.turns else None,
        "has_favorites": any(turn.is_favorite for turn in conversation.turns),
    }
    if include_turns:
        value["turns"] = [{
            "id": str(turn.id), "sequence": turn.sequence, "question": turn.question,
            "status": turn.status, "plan": turn.plan, "result": turn.result_snapshot,
            "is_favorite": turn.is_favorite,
            "answer": json.loads(turn.answer) if turn.answer.startswith("{") else turn.answer,
            "context": turn.context_snapshot, "created_at": turn.created_at.isoformat(),
        } for turn in conversation.turns]
    return value


def list_conversations(db: Session, session: UserSession, search: str = "", favorites_only: bool = False) -> list[dict[str, Any]]:
    items = db.scalars(_conversation_query(session).order_by(Conversation.updated_at.desc()).limit(200)).all()
    needle = search.strip().casefold()
    output = []
    for item in items:
        serialized = serialize_conversation(item)
        if favorites_only and not serialized["has_favorites"]:
            continue
        if needle and needle not in item.title.casefold() and not any(needle in turn.question.casefold() for turn in item.turns):
            continue
        output.append(serialized)
    return output


def get_conversation(db: Session, session: UserSession, conversation_id) -> Conversation | None:
    return db.scalar(_conversation_query(session).where(Conversation.id == conversation_id))


def _persist_error_turn(db: Session, conversation: Conversation, question: str, error: AnalysisFailure, context_snapshot: dict[str, Any]) -> dict[str, Any]:
    turn = QueryTurn(
        conversation_id=conversation.id,
        sequence=len(conversation.turns) + 1,
        question=question,
        status="error",
        plan={},
        result_snapshot={},
        answer=json.dumps({"conclusion": error.message, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": [], "error": error.code}, ensure_ascii=False),
        context_snapshot=context_snapshot,
    )
    db.add(turn)
    conversation.updated_at = utc_now()
    db.commit()
    db.refresh(conversation)
    return {"conversation": serialize_conversation(conversation), "turn": serialize_conversation(conversation, include_turns=True)["turns"][-1]}


def _ask_with_langgraph(
    db: Session,
    session: UserSession,
    conversation: Conversation,
    previous_turns: list[QueryTurn],
    question: str,
    plan_builder,
    context_snapshot: dict[str, Any],
    dataset: Any,
    mappings: dict[str, dict[str, Any]],
    dimensions: dict[str, Any],
    sql_source_profile: dict[str, Any] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    semantic_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from app.analysis_workflow import run_ask_graph

    workflow_trace: list[dict[str, Any]] = []
    plan: QueryPlan | None = None
    plan_attempt_count = 0
    prepared: dict[str, Any] | None = None
    result: dict[str, Any] = {}
    answer: dict[str, Any] = {}
    warning: str | None = None

    def load_context(_state):
        return {"context": context_snapshot, "previous_turn_count": len(previous_turns)}

    def plan_question(_state):
        nonlocal plan, plan_attempt_count
        def mark_attempt(attempt):
            nonlocal plan_attempt_count
            plan_attempt_count = attempt
        try:
            plan = plan_builder(mark_attempt)
        except AnalysisFailure as error:
            error.attempts = plan_attempt_count
            raise
        return {"plan": plan.model_dump(mode="json"), "plan_attempts": plan_attempt_count or 0, "status": plan.status}

    def validate_plan(_state):
        nonlocal plan
        plan = QueryPlan.model_validate(plan.model_dump(mode="json"))
        plan = _validate_plan_for_dataset(plan, dataset, mappings, dimensions, sql_mode=True, sql_source_profile=sql_source_profile)
        return {"plan": plan.model_dump(mode="json"), "status": plan.status}

    def clarification_response(_state):
        nonlocal answer
        answer = {"conclusion": plan.clarifying_question, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": []}
        return {"answer": answer, "status": "clarify"}

    def unsupported_response(_state):
        nonlocal answer
        answer = {"conclusion": plan.reason, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": []}
        return {"answer": answer, "status": "unsupported"}

    def compile_baseline(_state):
        nonlocal prepared
        if plan.time_range is None:
            raise SQLQueryError("time_range_required", "没有确认查询时间范围，未执行查询。请先补充时间范围。")
        prepared = prepare_plan_query(plan, sql_source_profile)
        return {"plan": plan.model_dump(mode="json"), "prepared": prepared, "candidate_attempts": 0, "candidate_valid": False}

    def generate_candidate_sql(state):
        attempt = int(state.get("candidate_attempts", 0)) + 1
        prompt = dict(prepared["prompt"])
        error_info = state.get("candidate_error")
        if error_info:
            prompt["repair_feedback"] = {**error_info, "instruction": "修复上次 SQL 的安全/结构问题；只返回要求的 JSON。"}
        try:
            raw = _call_model(load_prompt("sql_generator_system.txt"), prompt)
            payload = _json_object(raw, "SQL 生成器")
            return {"candidate_sql": payload, "candidate_attempts": attempt, "candidate_error": None, "fallback_reason": None}
        except AnalysisFailure as error:
            if error.code == "invalid_model_json":
                return {"candidate_sql": None, "candidate_attempts": attempt, "candidate_error": {"code": error.code, "message": error.message}, "_trace_status": "retrying", "_trace_error_code": error.code}
            return {"candidate_sql": None, "candidate_attempts": attempt, "candidate_error": None, "fallback_reason": "model_unavailable", "_trace_status": "fallback", "_trace_error_code": error.code}
        except Exception:
            return {"candidate_sql": None, "candidate_attempts": attempt, "candidate_error": None, "fallback_reason": "model_unavailable", "_trace_status": "fallback", "_trace_error_code": "model_unavailable"}

    def validate_candidate_sql(state):
        payload = state.get("candidate_sql")
        if not payload:
            return {"candidate_valid": False, "candidate_error": state.get("candidate_error"), "fallback_reason": state.get("fallback_reason") or "model_unavailable", **({"_trace_status": "retrying", "_trace_error_code": state["candidate_error"]["code"]} if state.get("candidate_error") else {})}
        try:
            summary = validate_sql(payload.get("summary_sql", ""), sql_source_profile)
            groups = validate_sql(payload.get("group_sql", ""), sql_source_profile)
            return {"candidate_sql": {"summary_sql": summary, "group_sql": groups}, "candidate_valid": True, "candidate_error": None}
        except SQLQueryError as error:
            return {"candidate_valid": False, "candidate_error": {"code": error.code, "message": error.message}, "fallback_reason": "candidate_sql_rejected", "_trace_status": "retrying" if state.get("candidate_attempts", 0) < 2 else "fallback", "_trace_error_code": error.code}

    def execute_candidate_sql(state):
        payload = state["candidate_sql"]
        try:
            candidate = {"summary": execute_readonly(payload["summary_sql"], prepared["params"], row_limit=1, source_profile=sql_source_profile), "groups": execute_readonly(payload["group_sql"], prepared["group_params"], source_profile=sql_source_profile)}
            return {"candidate_execution": candidate, "candidate_valid": True}
        except SQLQueryError as error:
            # Execution failures are not retried; take the deterministic path.
            return {"candidate_execution": None, "candidate_valid": False, "fallback_reason": "candidate_execution_failed", "candidate_error": {"code": error.code, "message": error.message}, "_trace_status": "fallback", "_trace_error_code": error.code}

    def execute_reference_sql(_state):
        reference = execute_reference_query(prepared, sql_source_profile)
        return {"reference_execution": reference, "matching_rows": count_matching_rows(plan, prepared, sql_source_profile)}

    def verify_candidate_results(state):
        candidate = state.get("candidate_execution")
        reference = state["reference_execution"]
        verified = bool(candidate and rows_equal(candidate["summary"], reference["summary"]) and rows_equal(candidate["groups"], reference["groups"]))
        fallback = state.get("fallback_reason")
        if candidate and not verified:
            fallback = "result_mismatch"
        return {"verified": verified, "fallback_reason": fallback, "result": {"summary": reference["summary"], "groups": reference["groups"]}, **({"_trace_status": "fallback", "_trace_error_code": "result_mismatch"} if candidate and not verified else {})}

    def assemble_results(state):
        nonlocal result
        accepted = bool(state.get("candidate_execution") and state.get("verified"))
        chosen = state["result"] if accepted else state["reference_execution"]
        result = _assemble_query_result(plan, prepared, chosen["summary"], chosen["groups"], state["matching_rows"], accepted,
            sql_attempts=state.get("candidate_attempts", 0), mismatch=bool(state.get("candidate_execution") and not state.get("verified")),
            fallback_reason=state.get("fallback_reason"), sql_generator=True, source_profile=sql_source_profile)
        _apply_semantic_display_labels(result, semantic_overrides)
        if accepted:
            result["query_trace"]["summary_sql"] = state["candidate_sql"]["summary_sql"]
            result["query_trace"]["group_sql"] = state["candidate_sql"]["group_sql"]
        return {"result": result}

    def explain_result(_state):
        nonlocal answer, warning
        answer, warning = _explain(question, result, _resolved_semantic_context(plan, context_snapshot, semantic_overrides, sql_source_profile))
        return {"answer": answer}

    def persist_turn(state):
        nonlocal answer
        if state.get("error"):
            error_data = state["error"]
            error = AnalysisFailure(error_data["code"], error_data["message"])
            context_snapshot["workflow"] = {"engine": "langgraph", "trace": state.get("trace", []) + workflow_trace}
            saved = _persist_error_turn(db, conversation, question, error, context_snapshot)
            return {"response": {"status": "error", **saved, "result": {}, "answer": {"conclusion": error.message, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": [], "error": error.code}}}
        status = plan.status
        context_snapshot["workflow"] = {"engine": "langgraph", "trace": state.get("trace", []) + workflow_trace}
        if status == "clarify":
            now = utc_now()
            context_snapshot["workflow"]["clarification"] = {"status": "pending", "expires_at": (now + timedelta(minutes=30)).isoformat()}
        turn = QueryTurn(conversation_id=conversation.id, sequence=len(previous_turns) + 1, question=question, status=status, plan=plan.model_dump(mode="json"), result_snapshot=result, answer=json.dumps(answer, ensure_ascii=False), context_snapshot=context_snapshot)
        db.add(turn)
        db.flush()
        if status == "clarify":
            context_snapshot["workflow"]["clarification"]["turn_id"] = str(turn.id)
            turn.context_snapshot = context_snapshot
        conversation.updated_at = utc_now()
        db.commit()
        db.refresh(conversation)
        turn_data = serialize_conversation(conversation, include_turns=True)["turns"][-1]
        return {"response": {"status": status, "conversation": serialize_conversation(conversation), "turn": turn_data, "result": result, "answer": answer, "interpretation_warning": warning}}

    callbacks = {"load_context": load_context, "plan_question": plan_question, "validate_plan": validate_plan, "clarify": clarification_response, "refuse": unsupported_response, "compile_baseline_sql": compile_baseline, "generate_candidate_sql": generate_candidate_sql, "validate_candidate_sql": validate_candidate_sql, "execute_candidate_sql": execute_candidate_sql, "execute_reference_sql": execute_reference_sql, "verify_candidate_results": verify_candidate_results, "assemble_results": assemble_results, "explain_result": explain_result, "persist_turn": persist_turn}
    final = run_ask_graph({"question": question, "conversation_id": str(conversation.id), "context": context_snapshot, "previous_turn_count": len(previous_turns), "trace": [], "callbacks": callbacks, "progress_callback": progress_callback})
    return final["response"]


def _pending_clarification(previous_turns: list[QueryTurn], turn_id, now: datetime | None = None) -> tuple[QueryTurn, dict[str, Any]]:
    target_id = str(turn_id)
    target = next((turn for turn in previous_turns if str(turn.id) == target_id), None)
    clarification = ((target.context_snapshot or {}).get("workflow") or {}).get("clarification") if target else None
    if target is None or not previous_turns or target is not previous_turns[-1] or target.status != "clarify" or not clarification or clarification.get("status") != "pending":
        raise AnalysisFailure("clarification_not_pending", "这条澄清已处理、已取消或不属于当前对话，请新建问题。")
    try:
        expires_at = datetime.fromisoformat(clarification["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=(now or utc_now()).tzinfo)
    except (KeyError, ValueError, TypeError):
        raise AnalysisFailure("clarification_expired", "这条澄清状态已过期，请重新提问。")
    if expires_at <= (now or utc_now()):
        raise AnalysisFailure("clarification_expired", "这条澄清已超过 30 分钟有效期，请重新提问。")
    return target, clarification


def ask(db: Session, session: UserSession, question: str, conversation_id=None, clarification_turn_id=None, data_source_id: str | None = None, progress_callback: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    question = question.strip()
    if not question:
        raise AnalysisFailure("empty_question", "请先输入一个经营问题。")
    if len(question) > 2000:
        raise AnalysisFailure("question_too_long", "问题最多 2,000 个字符，请精简后重试。")
    if clarification_turn_id is not None and conversation_id is None:
        raise AnalysisFailure("clarification_not_pending", "回答澄清时必须沿用原对话。")
    if progress_callback:
        progress_callback({"node": "load_context", "status": "running"})
    from app.managed_postgres import ManagedSourceError, source_profile as managed_source_profile, source_url as managed_source_url, validate_readonly_relation
    if conversation_id:
        conversation = get_conversation(db, session, conversation_id)
        if conversation is None:
            raise AnalysisFailure("conversation_not_found", "找不到此对话或当前账户无权访问。")
        bound_source_id = conversation.data_source_id or "ecommerce-sql-demo-v1"
        if data_source_id and data_source_id != bound_source_id:
            raise AnalysisFailure("dataset_context_changed", "对话已绑定原数据源，不能中途切换；请新建对话后选择其他数据源。")
        data_source_id = bound_source_id
    data_source_id = data_source_id or "ecommerce-sql-demo-v1"
    sql_source_profile = None
    source = None
    if data_source_id != "ecommerce-sql-demo-v1":
        if session.mode != "user" or not session.user_id:
            raise AnalysisFailure("data_source_forbidden", "真实 PostgreSQL 数据源仅对已登录用户开放，演示身份只能查询演示库。")
        source = db.get(ManagedPostgresSource, data_source_id)
        if source is None or source.owner_user_id != session.user_id:
            raise AnalysisFailure("data_source_forbidden", "数据源不存在或当前账户无权访问。")
        try:
            sql_source_profile = managed_source_profile(source)
            validate_readonly_relation(managed_source_url(source), source.schema_name, source.approved_relation)
        except ManagedSourceError as error:
            raise AnalysisFailure(error.code, error.message) from error
        source_state = {"status": "connected", "name": sql_source_profile["name"], "schema": sql_source_profile["schema"], "relation": sql_source_profile["relation"], "semantic_version": source.updated_at.isoformat() if source.updated_at else "unversioned"}
    elif data_source_id == "ecommerce-sql-demo-v1":
        source_state = get_demo_business_source()
        if source_state.get("status") != "connected":
            raise AnalysisFailure("database_unavailable", source_state.get("message") or "电商 SQL 演示库当前不可用。")
    else:
        raise AnalysisFailure("unknown_data_source", "所选数据源不存在或当前不可用。")
    if progress_callback:
        progress_callback({"node": "load_context", "status": "completed"})
    # SQL question planning uses the database semantic catalog directly; it
    # does not initialize or read the legacy CSV/Parquet dataset.
    dataset = None
    mappings: dict[str, dict[str, Any]] = {}
    # Use the runtime default profile so the demo database URL and engine ID
    # remain attached when passing the merged profile through the full workflow.
    active_profile = _active_sql_profile(sql_source_profile)
    dimensions: dict[str, Any] = {key: key for key in active_profile["dimensions"]}
    semantic_model = get_semantic_override(db, session, data_source_id)
    semantic_overrides = semantic_model.get("config", {})
    configured_custom_metrics = semantic_overrides.get("custom_metrics", [])
    custom_metrics = []
    for custom_metric in configured_custom_metrics:
        if sql_source_profile and custom_metric.get("source_view") != active_profile.get("relation"):
            continue
        if not sql_source_profile and custom_metric.get("source_view") not in {"v_valid_order_financials", "v_valid_item_financials"}:
            continue
        custom_metrics.append(custom_metric)
        active_profile["metrics"][custom_metric["id"]] = custom_metric_profile(custom_metric)
        if sql_source_profile:
            referenced = [custom_metric.get("field"), custom_metric.get("numerator_field"), custom_metric.get("denominator_field")]
            referenced.extend(item.get("field") for item in custom_metric.get("filters", []))
            active_profile["authorized_columns"] = set(active_profile.get("authorized_columns", set())) | {item for item in referenced if item}
    active_semantics = {**semantic_overrides, "custom_metrics": custom_metrics}
    account_aliases = semantic_aliases(active_semantics)
    account_ambiguities = semantic_ambiguities(active_semantics)
    source_state["semantic_version"] = f"{source_state.get('semantic_version', 'unversioned')}:semantic-{semantic_model.get('version', 1)}"
    question_vocabulary = retrieve_business_context(question, account_aliases=account_aliases, account_ambiguities=account_ambiguities, custom_metrics=custom_metrics)

    if conversation_id:
        source_bound = any((turn.context_snapshot or {}).get("data_source_id") == "ecommerce-sql-demo-v1" or (turn.context_snapshot or {}).get("source_type") == "managed_postgresql" for turn in conversation.turns)
        if conversation.dataset_id is not None or (conversation.turns and not source_bound):
            raise AnalysisFailure("dataset_context_changed", "此历史对话绑定的是旧文件数据集，不能切换成 SQL 数据库继续追问。请新建数据库问数对话。")
        previous_turns = conversation.turns
        if source is not None and previous_turns:
            prior_version = (previous_turns[-1].context_snapshot or {}).get("data_source_version")
            current_version = source_state.get("semantic_version")
            if prior_version and prior_version != current_version:
                raise AnalysisFailure("data_source_semantics_changed", "该数据源的字段或指标口径已更新。为避免同一对话混用口径，请新建对话后继续提问。")
    else:
        scope = _principal_scope(session)
        conversation = Conversation(
            owner_user_id=scope["owner_user_id"], session_id=scope["session_id"], mode=session.mode,
            dataset_id=None, data_source_id=data_source_id, dataset_name_snapshot=source_state.get("name", "电商 SQL 演示库"), title=question[:120],
        )
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
        previous_turns = []
    clarification_source = None
    clarification_reply = None
    if clarification_turn_id is not None:
        try:
            clarification_source, clarification = _pending_clarification(previous_turns, clarification_turn_id)
        except AnalysisFailure as error:
            target = next((turn for turn in previous_turns if str(turn.id) == str(clarification_turn_id)), None)
            if target and error.code == "clarification_expired":
                current = ((target.context_snapshot or {}).get("workflow") or {}).get("clarification") or {}
                target.context_snapshot = {**(target.context_snapshot or {}), "workflow": {**((target.context_snapshot or {}).get("workflow") or {}), "clarification": {**current, "status": "expired"}}}
                db.commit()
            raise
        clarification_reply = question
        question = f"{clarification_source.question}\n用户澄清补充：{clarification_reply}"
        if len(question) > 2000:
            raise AnalysisFailure("question_too_long", "原问题和澄清补充合计最多 2,000 个字符，请精简后重试。")
        clarification = {**clarification, "status": "answered", "answered_at": utc_now().isoformat()}
        clarification_source.context_snapshot = {**(clarification_source.context_snapshot or {}), "workflow": {**((clarification_source.context_snapshot or {}).get("workflow") or {}), "clarification": clarification}}
        db.commit()
    else:
        # A newly submitted question explicitly supersedes any unanswered clarification.
        for old_turn in reversed(previous_turns):
            old_state = ((old_turn.context_snapshot or {}).get("workflow") or {}).get("clarification")
            if old_turn.status == "clarify" and old_state and old_state.get("status") == "pending":
                old_state = {**old_state, "status": "superseded", "superseded_at": utc_now().isoformat()}
                old_turn.context_snapshot = {**(old_turn.context_snapshot or {}), "workflow": {**((old_turn.context_snapshot or {}).get("workflow") or {}), "clarification": old_state}}
                db.commit()
                break
    # Re-resolve aliases using the full prompt, while carrying the user's
    # explicit choice forward so the original ambiguity is not re-raised.
    resolved_clarifications: dict[str, str] = {}
    if clarification_source is not None and clarification_reply is not None:
        prior_context = clarification_source.context_snapshot or {}
        # A clarification may take several turns (choose an ambiguous metric,
        # then provide a date range). Keep earlier choices while resolving the
        # next question so the alias does not become ambiguous again.
        for item in prior_context.get("resolved_clarifications", []):
            term, concept_id = item.get("term"), item.get("concept_id")
            if term and concept_id:
                resolved_clarifications[str(term)] = str(concept_id)
        prior_ambiguities = prior_context.get("business_ambiguities")
        prior_collisions = prior_context.get("business_alias_collisions")
        if prior_ambiguities is None or prior_collisions is None:
            prior_vocabulary = retrieve_business_context(
                clarification_source.question,
                account_aliases=account_aliases,
                account_ambiguities=account_ambiguities,
            )
            prior_ambiguities = prior_vocabulary.get("ambiguities", [])
            prior_collisions = prior_vocabulary.get("alias_collisions", [])
        newly_resolved = resolve_business_clarification(
            prior_ambiguities, prior_collisions, clarification_reply,
            account_aliases=account_aliases,
        )
        resolved_clarifications.update(newly_resolved)
    question_vocabulary = retrieve_business_context(
        question,
        account_aliases=account_aliases,
        account_ambiguities=account_ambiguities,
        resolved_terms=resolved_clarifications,
        custom_metrics=custom_metrics,
    )
    context_snapshot = {
        "dataset_id": data_source_id, "data_source_id": data_source_id,
        "dataset_name": source_state.get("name", "电商 SQL 演示库"), "source_type": (sql_source_profile or SQL_DEMO_PROFILE).get("source_type", "business_demo_postgresql"), "simulated": bool((sql_source_profile or SQL_DEMO_PROFILE).get("simulated", True)),
        "data_source_version": source_state.get("semantic_version"),
        "row_count": source_state.get("row_counts", {}).get("orders"), "available_metrics": list(active_profile["metrics"]),
        "allowed_dimensions": list(dimensions),
        "business_catalog_version": CATALOG_VERSION,
        "matched_business_terms": question_vocabulary.get("matched_terms", []),
        "business_ambiguities": question_vocabulary.get("ambiguities", []),
        "business_alias_collisions": question_vocabulary.get("alias_collisions", []),
        "resolved_clarifications": [{"term": term, "concept_id": key} for term, key in resolved_clarifications.items()],
    }
    if _semantic_definition_answer(question, question_vocabulary, semantic_overrides, active_profile):
        context_snapshot["response_kind"] = "semantic_explanation"
    if settings.ask_workflow_engine == "langgraph":
        try:
            return _ask_with_langgraph(db, session, conversation, previous_turns, question,
                lambda on_attempt: _make_plan(question, dataset, mappings, dimensions, previous_turns,
                    account_aliases=account_aliases, account_ambiguities=account_ambiguities, semantic_overrides=semantic_overrides, question_vocabulary=question_vocabulary, sql_mode=True, sql_source_profile=active_profile,
                    on_attempt=on_attempt), context_snapshot, dataset, mappings, dimensions, active_profile, progress_callback, semantic_overrides)
        except SQLQueryError as error:
            failure = AnalysisFailure(error.code, error.message)
            context_snapshot["workflow"] = {"engine": "langgraph", "trace": [{"node": "workflow", "status": "failed", "error_code": error.code}]}
            return {"status": "error", **_persist_error_turn(db, conversation, question, failure, context_snapshot), "result": {}, "answer": {"conclusion": error.message, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": [], "error": error.code}}
    if progress_callback:
        progress_callback({"node": "plan_question", "status": "running"})
    try:
        plan = _make_plan(
            question, dataset, mappings, dimensions, previous_turns,
            account_aliases=account_aliases, account_ambiguities=account_ambiguities, semantic_overrides=semantic_overrides, question_vocabulary=question_vocabulary, sql_mode=True, sql_source_profile=active_profile,
        )
    except AnalysisFailure as error:
        if progress_callback:
            progress_callback({"node": "plan_question", "status": "failed", "error_code": error.code})
        return {"status": "error", **_persist_error_turn(db, conversation, question, error, context_snapshot)}
    if progress_callback:
        progress_callback({"node": "plan_question", "status": "completed"})

    normalized_plan = plan.model_dump(mode="json")
    result: dict[str, Any] = {}
    answer: dict[str, Any]
    interpretation_warning = None
    if plan.status == "clarify":
        if progress_callback:
            progress_callback({"node": "clarify", "status": "running"})
        answer = {"conclusion": plan.clarifying_question, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": []}
        if progress_callback:
            progress_callback({"node": "clarify", "status": "completed"})
    elif plan.status == "unsupported":
        if progress_callback:
            progress_callback({"node": "refuse", "status": "running"})
        answer = {"conclusion": plan.reason, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": []}
        if progress_callback:
            progress_callback({"node": "refuse", "status": "completed"})
    else:
        current_stage = "compile_baseline_sql"
        try:
            if plan.time_range is None:
                raise SQLQueryError("time_range_required", "没有确认查询时间范围，未执行查询。请先补充时间范围。")
            def generate_sql(sql_context: dict[str, Any]) -> dict[str, Any]:
                raw_sql = _call_model(load_prompt("sql_generator_system.txt"), sql_context)
                return _json_object(raw_sql, "SQL 生成器")
            stage_nodes = {
                "baseline_compile": "compile_baseline_sql",
                "candidate_sql_generation": "generate_candidate_sql",
                "candidate_sql_validation": "validate_candidate_sql",
                "candidate_sql_execution": "execute_candidate_sql",
                "reference_sql_execution": "execute_reference_sql",
                "candidate_result_verification": "verify_candidate_results",
                "result_assembly": "assemble_results",
            }
            def report_stage(name: str, status: str, error_code: str | None = None):
                nonlocal current_stage
                current_stage = stage_nodes.get(name, name)
                if progress_callback:
                    progress_callback({"node": current_stage, "status": status, "error_code": error_code})
            result = run_database_plan(plan, generate_sql, source_profile=active_profile, on_stage=report_stage)
            _apply_semantic_display_labels(result, semantic_overrides)
            if progress_callback:
                progress_callback({"node": "explain_result", "status": "running"})
            answer, interpretation_warning = _explain(question, result, _resolved_semantic_context(plan, context_snapshot, semantic_overrides, active_profile))
            if progress_callback:
                progress_callback({"node": "explain_result", "status": "completed"})
            if interpretation_warning:
                answer["limitations"] = list(dict.fromkeys([*answer.get("limitations", []), interpretation_warning]))
        except SQLQueryError as error:
            if progress_callback:
                progress_callback({"node": current_stage, "status": "failed", "error_code": error.code})
            failure = AnalysisFailure(error.code, error.message)
            return {"status": "error", **_persist_error_turn(db, conversation, question, failure, context_snapshot)}
        except AnalysisFailure as error:
            if progress_callback:
                progress_callback({"node": "explain_result", "status": "failed", "error_code": error.code})
            return {"status": "error", **_persist_error_turn(db, conversation, question, error, context_snapshot)}

    if progress_callback:
        progress_callback({"node": "persist_turn", "status": "running"})
    turn = QueryTurn(
        conversation_id=conversation.id,
        sequence=len(previous_turns) + 1,
        question=question,
        status=plan.status,
        plan=normalized_plan,
        result_snapshot=result,
        answer=json.dumps(answer, ensure_ascii=False),
        context_snapshot=context_snapshot,
    )
    db.add(turn)
    conversation.updated_at = utc_now()
    db.commit()
    db.refresh(conversation)
    turn_data = serialize_conversation(conversation, include_turns=True)["turns"][-1]
    if progress_callback:
        progress_callback({"node": "persist_turn", "status": "completed"})
    return {
        "status": plan.status,
        "conversation": serialize_conversation(conversation),
        "turn": turn_data,
        "result": result,
        "answer": answer,
        "interpretation_warning": interpretation_warning,
    }

