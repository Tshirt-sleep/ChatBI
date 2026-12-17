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
    METRIC_LABELS,
    SQL_DEMO_PROFILE,
    retrieve_business_context,
)
from app.models import Conversation, ManagedPostgresSource, QueryTurn, UserSession, utc_now
from app.prompts import load_prompt
from app.demo_business import get_demo_business_source
from app.user_semantics import user_metric_aliases
from app.semantic_overrides import aliases_from_override, descriptions_from_override, get_override, labels_from_override
from app.sql_query_service import (SQLQueryError, prepare_plan_query,
    execute_readonly, validate_sql, execute_reference_query,
    count_matching_rows, rows_equal, _assemble_query_result, run_plan as run_database_plan)


class AnalysisFailure(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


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
    question_vocabulary: dict[str, Any] | None = None,
    sql_mode: bool = False,
    sql_source_profile: dict[str, Any] | None = None,
    semantic_labels: dict[str, dict[str, str]] | None = None,
    semantic_descriptions: dict[str, dict[str, dict[str, str]]] | None = None,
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
    context = {
        "dataset": {"name": profile_name, "source_type": profile_id, "simulated": bool((sql_source_profile or SQL_DEMO_PROFILE).get("simulated", True))},
        "metrics": [{"id": key, "label": (semantic_labels or {}).get("metrics", {}).get(key, METRIC_LABELS.get(key, key)), **(semantic_descriptions or {}).get("metrics", {}).get(key, {}), "available": True, "formula": metric_profile[key]["formula"]} for key in supported_metrics],
        "dimensions": [{"id": key, "label": (semantic_labels or {}).get("dimensions", {}).get(key, DIMENSION_LABELS.get(key, key)), **(semantic_descriptions or {}).get("dimensions", {}).get(key, {}), "field": dimension_profile[key]["column"], "type": "date" if key == "date" else "text"} for key in supported_dimensions],
        "filterable_ids": [key for key, item in dimension_profile.items() if "filter" in item["operations"]],
        "unavailable_metrics": unavailable_metrics,
        "confirmed_mapping_only": bool(sql_source_profile and not sql_source_profile.get("simulated")),
        "order_status_rules": {"valid": SQL_DEMO_PROFILE.get("valid_order_statuses", []), "excluded": SQL_DEMO_PROFILE.get("excluded_order_statuses", []), "refund_policy": SQL_DEMO_PROFILE.get("refund_order_policy", "")},
    }
    vocabulary = question_vocabulary or retrieve_business_context(question, account_aliases=account_aliases)
    context["question_vocabulary"] = vocabulary

    # Deterministic guardrails run before the model. Business shorthand must not
    # silently resolve to a metric whose meaning is unclear or unsupported.
    if vocabulary.get("unsupported_term_reason"):
        return QueryPlan(status="unsupported", reason=vocabulary["unsupported_term_reason"])
    if vocabulary.get("ambiguities"):
        return QueryPlan(status="clarify", clarifying_question=vocabulary["ambiguities"][0]["clarifying_question"])
    if vocabulary.get("alias_collisions"):
        collision = vocabulary["alias_collisions"][0]
        labels = [(semantic_labels or {}).get("metrics", {}).get(key) or (semantic_labels or {}).get("dimensions", {}).get(key) or METRIC_LABELS.get(key) or DIMENSION_LABELS.get(key) or key for key in collision["concept_ids"]]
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


def _explain(question: str, result: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    # Detail records are never placed in model context.
    factual = {key: value for key, value in result.items() if key not in {"details", "query_trace"}}
    try:
        raw = _call_model(load_prompt("result_interpreter_system.txt"), {"question": question, "verified_result": factual})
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


def _apply_semantic_labels(result: dict[str, Any], labels: dict[str, dict[str, str]]) -> None:
    """Apply account-owned display labels after deterministic query assembly."""
    metric_labels = labels.get("metrics", {})
    dimension_labels = labels.get("dimensions", {})
    for metric_id, metric in (result.get("metrics") or {}).items():
        if metric_id in metric_labels:
            metric["label"] = metric_labels[metric_id]
    for item in result.get("filters", []):
        if item.get("dimension_id") in dimension_labels:
            item["label"] = dimension_labels[item["dimension_id"]]
    display_map = {DIMENSION_LABELS[key]: label for key, label in dimension_labels.items() if key in DIMENSION_LABELS}
    for group in result.get("groups", []):
        dimensions_data = group.get("dimensions") or {}
        group["dimensions"] = {display_map.get(key, key): value for key, value in dimensions_data.items()}
    chart = result.get("chart")
    if chart:
        if chart.get("x_key") in dimension_labels:
            chart["x_label"] = dimension_labels[chart["x_key"]]
        for series in chart.get("series", []):
            if series.get("metric_id") in metric_labels:
                series["label"] = metric_labels[series["metric_id"]]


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
    semantic_labels: dict[str, dict[str, str]] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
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
            plan.time_range = TimeRange(kind="last_n_days", days=30)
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
        _apply_semantic_labels(result, semantic_labels or {})
        if accepted:
            result["query_trace"]["summary_sql"] = state["candidate_sql"]["summary_sql"]
            result["query_trace"]["group_sql"] = state["candidate_sql"]["group_sql"]
        return {"result": result}

    def explain_result(_state):
        nonlocal answer, warning
        answer, warning = _explain(question, result)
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
    active_profile = sql_source_profile or SQL_DEMO_PROFILE
    dimensions: dict[str, Any] = {key: key for key in active_profile["dimensions"]}
    override_entry = get_override(db, session, data_source_id)
    override_config = override_entry.config if override_entry else {}
    source_state["semantic_version"] = f"{source_state.get('semantic_version') or 'base'}:override-{override_entry.version if override_entry else 1}"
    account_aliases = user_metric_aliases(db, session.user_id) if session.mode == "user" and session.user_id else {}
    for semantic_id, aliases in aliases_from_override(override_config).items():
        account_aliases[semantic_id] = list(dict.fromkeys([*account_aliases.get(semantic_id, []), *aliases]))
    semantic_labels = labels_from_override(override_config)
    semantic_descriptions = descriptions_from_override(override_config)
    question_vocabulary = retrieve_business_context(question, account_aliases=account_aliases)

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
        question = f"{clarification_source.question}\n用户澄清补充：{question}"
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
    # Re-resolve aliases and ambiguity using the full clarified prompt.
    question_vocabulary = retrieve_business_context(question, account_aliases=account_aliases)
    context_snapshot = {
        "dataset_id": data_source_id, "data_source_id": data_source_id,
        "dataset_name": source_state.get("name", "电商 SQL 演示库"), "source_type": (sql_source_profile or SQL_DEMO_PROFILE).get("source_type", "business_demo_postgresql"), "simulated": bool((sql_source_profile or SQL_DEMO_PROFILE).get("simulated", True)),
        "data_source_version": source_state.get("semantic_version"),
        "row_count": source_state.get("row_counts", {}).get("orders"), "available_metrics": list(active_profile["metrics"]),
        "allowed_dimensions": list(dimensions),
        "business_catalog_version": CATALOG_VERSION,
        "matched_business_terms": question_vocabulary.get("matched_terms", []),
    }
    if settings.ask_workflow_engine == "langgraph":
        try:
            return _ask_with_langgraph(db, session, conversation, previous_turns, question,
                lambda on_attempt: _make_plan(question, dataset, mappings, dimensions, previous_turns,
                    account_aliases=account_aliases, question_vocabulary=question_vocabulary, sql_mode=True, sql_source_profile=active_profile, semantic_labels=semantic_labels, semantic_descriptions=semantic_descriptions,
                    on_attempt=on_attempt), context_snapshot, dataset, mappings, dimensions, sql_source_profile, semantic_labels, progress_callback)
        except SQLQueryError as error:
            failure = AnalysisFailure(error.code, error.message)
            context_snapshot["workflow"] = {"engine": "langgraph", "trace": [{"node": "workflow", "status": "failed", "error_code": error.code}]}
            return {"status": "error", **_persist_error_turn(db, conversation, question, failure, context_snapshot), "result": {}, "answer": {"conclusion": error.message, "key_changes": [], "drivers": [], "trend_evidence": [], "limitations": [], "follow_up_questions": [], "error": error.code}}
    if progress_callback:
        progress_callback({"node": "plan_question", "status": "running"})
    try:
        plan = _make_plan(
            question, dataset, mappings, dimensions, previous_turns,
            account_aliases=account_aliases, question_vocabulary=question_vocabulary, sql_mode=True, sql_source_profile=active_profile, semantic_labels=semantic_labels, semantic_descriptions=semantic_descriptions,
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
                plan.time_range = TimeRange(kind="last_n_days", days=30) if dimensions.get("date") else TimeRange(kind="all")
                normalized_plan = plan.model_dump(mode="json")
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
            result = run_database_plan(plan, generate_sql, source_profile=sql_source_profile, on_stage=report_stage)
            _apply_semantic_labels(result, semantic_labels)
            if progress_callback:
                progress_callback({"node": "explain_result", "status": "running"})
            answer, interpretation_warning = _explain(question, result)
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

