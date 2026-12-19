"""Explicit LangGraph orchestration for the database-only ask path.

The graph coordinates existing business services; it does not replace their
authorization, Pydantic plan validation, SQLGlot policy, or database executor.
"""
from __future__ import annotations

import logging
from time import perf_counter
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph


logger = logging.getLogger(__name__)


class AskWorkflowState(TypedDict, total=False):
    question: str
    conversation_id: str
    context: dict[str, Any]
    previous_turn_count: int
    plan: dict[str, Any]
    plan_attempts: int
    result: dict[str, Any]
    answer: dict[str, Any]
    status: str
    error: dict[str, str] | None
    clarification: dict[str, Any] | None
    trace: list[dict[str, Any]]
    callbacks: dict[str, Callable[..., Any]]
    response: dict[str, Any]
    prepared: dict[str, Any]
    candidate_sql: dict[str, Any] | None
    candidate_attempts: int
    candidate_error: dict[str, str] | None
    candidate_valid: bool
    candidate_execution: dict[str, Any] | None
    reference_execution: dict[str, Any]
    matching_rows: int
    verified: bool
    fallback_reason: str | None
    progress_callback: Callable[[dict[str, Any]], None]


def _trace(state: AskWorkflowState, name: str, started: float, status: str, error_code: str | None = None) -> list[dict[str, Any]]:
    event = {"node": name, "status": status, "duration_ms": round((perf_counter() - started) * 1000, 2), "error_code": error_code}
    attempts = state.get("plan_attempts", 0) if name == "plan_question" else state.get("candidate_attempts", 0)
    if attempts: event["attempts"] = attempts
    return [*(state.get("trace") or []), event]


def _node(name: str, callback: str):
    def run(state: AskWorkflowState) -> dict[str, Any]:
        started = perf_counter()
        progress_callback = state.get("progress_callback")
        if progress_callback:
            progress_callback({"node": name, "status": "running"})
        try:
            output = state["callbacks"][callback](state)
            if not isinstance(output, dict):
                output = {}
            trace_status = output.pop("_trace_status", "completed")
            trace_error = output.pop("_trace_error_code", None)
            duration_ms = round((perf_counter() - started) * 1000, 2)
            if progress_callback:
                progress_callback({"node": name, "status": trace_status, "duration_ms": duration_ms, "error_code": trace_error})
            return {**output, "trace": _trace({**state, **output}, name, started, trace_status, trace_error)}
        except Exception as error:
            code = getattr(error, "code", type(error).__name__)
            logger.exception("LangGraph node %s failed (%s)", name, code)
            trace = _trace(state, name, started, "failed", code)
            if getattr(error, "attempts", None): trace[-1]["attempts"] = error.attempts
            if progress_callback:
                progress_callback({"node": name, "status": "failed", "duration_ms": trace[-1]["duration_ms"], "error_code": code})
            message = getattr(error, "message", None)
            if not message:
                message = f"问数在“{name}”阶段未完成（{code}）。请查看后端日志中的该阶段异常详情。"
            return {"error": {"code": code, "message": message}, "status": "error", "trace": trace}
    return run


def _route_plan(state: AskWorkflowState) -> str:
    if state.get("error"):
        return "persist"
    status = (state.get("plan") or {}).get("status")
    return {"clarify": "clarify", "unsupported": "refuse", "query": "compile"}.get(status, "persist")


def _route_error_or(state: AskWorkflowState, next_node: str) -> str:
    return "persist" if state.get("error") else next_node


def _route_after_compile(state: AskWorkflowState) -> str:
    return "persist" if state.get("error") else "sql_pipeline"


def _route_validation(state: AskWorkflowState) -> str:
    if state.get("candidate_valid"):
        return "execute_candidate_sql"
    if state.get("candidate_error") and state.get("candidate_attempts", 0) < 2:
        return "generate_candidate_sql"
    return "execute_reference_sql"


def _route_candidate_execution(state: AskWorkflowState) -> str:
    return "execute_reference_sql"


def build_ask_graph():
    graph = StateGraph(AskWorkflowState)
    graph.add_node("load_context", _node("load_context", "load_context"))
    graph.add_node("plan_question", _node("plan_question", "plan_question"))
    graph.add_node("validate_plan", _node("validate_plan", "validate_plan"))
    graph.add_node("clarify", _node("clarify", "clarify"))
    graph.add_node("refuse", _node("refuse", "refuse"))
    graph.add_node("compile_baseline_sql", _node("compile_baseline_sql", "compile_baseline_sql"))
    graph.add_node("generate_candidate_sql", _node("generate_candidate_sql", "generate_candidate_sql"))
    graph.add_node("validate_candidate_sql", _node("validate_candidate_sql", "validate_candidate_sql"))
    graph.add_node("execute_candidate_sql", _node("execute_candidate_sql", "execute_candidate_sql"))
    graph.add_node("execute_reference_sql", _node("execute_reference_sql", "execute_reference_sql"))
    graph.add_node("verify_candidate_results", _node("verify_candidate_results", "verify_candidate_results"))
    graph.add_node("assemble_results", _node("assemble_results", "assemble_results"))
    graph.add_node("explain_result", _node("explain_result", "explain_result"))
    graph.add_node("persist_turn", _node("persist_turn", "persist_turn"))
    graph.add_edge(START, "load_context")
    graph.add_conditional_edges("load_context", lambda state: _route_error_or(state, "plan_question"), {"persist": "persist_turn", "plan_question": "plan_question"})
    graph.add_conditional_edges("plan_question", lambda state: _route_error_or(state, "validate_plan"), {"persist": "persist_turn", "validate_plan": "validate_plan"})
    graph.add_conditional_edges("validate_plan", _route_plan, {"clarify": "clarify", "refuse": "refuse", "compile": "compile_baseline_sql", "persist": "persist_turn"})
    graph.add_edge("clarify", "persist_turn")
    graph.add_edge("refuse", "persist_turn")
    graph.add_conditional_edges("compile_baseline_sql", _route_after_compile, {"persist": "persist_turn", "sql_pipeline": "generate_candidate_sql"})
    graph.add_conditional_edges("generate_candidate_sql", lambda state: _route_error_or(state, "validate_candidate_sql"), {"persist": "persist_turn", "validate_candidate_sql": "validate_candidate_sql"})
    graph.add_conditional_edges("validate_candidate_sql", _route_validation, {"generate_candidate_sql": "generate_candidate_sql", "execute_candidate_sql": "execute_candidate_sql", "execute_reference_sql": "execute_reference_sql"})
    graph.add_conditional_edges("execute_candidate_sql", lambda state: _route_error_or(state, _route_candidate_execution(state)), {"persist": "persist_turn", "execute_reference_sql": "execute_reference_sql"})
    graph.add_conditional_edges("execute_reference_sql", lambda state: _route_error_or(state, "verify_candidate_results"), {"persist": "persist_turn", "verify_candidate_results": "verify_candidate_results"})
    graph.add_conditional_edges("verify_candidate_results", lambda state: _route_error_or(state, "assemble_results"), {"persist": "persist_turn", "assemble_results": "assemble_results"})
    graph.add_conditional_edges("assemble_results", lambda state: _route_error_or(state, "explain_result"), {"persist": "persist_turn", "explain_result": "explain_result"})
    graph.add_edge("explain_result", "persist_turn")
    graph.add_edge("persist_turn", END)
    return graph.compile()


ask_graph = build_ask_graph()


def run_ask_graph(initial: AskWorkflowState) -> AskWorkflowState:
    return ask_graph.invoke(initial, config={"recursion_limit": 20})
