import unittest
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from app.analysis_workflow import run_ask_graph
from app.analysis_service import AnalysisFailure, QueryPlan, TimeRange, _explain, _make_plan, _pending_clarification, _validate_plan_for_dataset
from app.sql_query_service import SQLQueryError, execute_prepared_plan, prepare_plan_query, rows_equal, validate_sql


class LangGraphAskWorkflowTests(unittest.TestCase):
    def run_fake(self, status):
        called = []
        def node(name, result=None):
            def run(_state):
                called.append(name)
                return result or {}
            return run
        callbacks = {
            "load_context": node("load_context"),
            "plan_question": node("plan_question", {"plan": {"status": status}, "status": status}),
            "validate_plan": node("validate_plan", {"plan": {"status": status}, "status": status}),
            "clarify": node("clarify"),
            "refuse": node("refuse"),
            "compile_baseline_sql": node("compile_baseline_sql"),
            "generate_candidate_sql": node("generate_candidate_sql"),
            "validate_candidate_sql": node("validate_candidate_sql", {"candidate_valid": True}),
            "execute_candidate_sql": node("execute_candidate_sql"),
            "execute_reference_sql": node("execute_reference_sql"),
            "verify_candidate_results": node("verify_candidate_results"),
            "assemble_results": node("assemble_results"),
            "explain_result": node("explain_result"),
            "persist_turn": node("persist_turn", {"response": {"ok": True}}),
        }
        final = run_ask_graph({"question": "q", "trace": [], "callbacks": callbacks})
        return called, final

    def test_query_routes_through_sql_path_before_explanation_and_persistence(self):
        called, final = self.run_fake("query")
        self.assertEqual(called, ["load_context", "plan_question", "validate_plan", "compile_baseline_sql", "generate_candidate_sql", "validate_candidate_sql", "execute_candidate_sql", "execute_reference_sql", "verify_candidate_results", "assemble_results", "explain_result", "persist_turn"])
        self.assertEqual(final["response"], {"ok": True})
        self.assertTrue(all(event["status"] == "completed" for event in final["trace"]))

    def test_clarification_and_unsupported_do_not_compile_or_execute_sql(self):
        for status in ("clarify", "unsupported"):
            with self.subTest(status=status):
                called, _ = self.run_fake(status)
                self.assertIn("clarify" if status == "clarify" else "refuse", called)
                self.assertNotIn("compile_baseline_sql", called)
                self.assertNotIn("generate_candidate_sql", called)

    def test_compile_error_takes_persist_path(self):
        called = []
        def fail(_state):
            called.append("compile")
            raise RuntimeError("safe test error")
        callbacks = {
            "load_context": lambda _s: {}, "plan_question": lambda _s: {"plan": {"status": "query"}},
            "validate_plan": lambda _s: {"plan": {"status": "query"}}, "clarify": lambda _s: {}, "refuse": lambda _s: {},
            "compile_baseline_sql": fail,
            "generate_candidate_sql": lambda _s: self.fail("must not execute"),
            "validate_candidate_sql": lambda _s: {}, "execute_candidate_sql": lambda _s: {},
            "execute_reference_sql": lambda _s: {}, "verify_candidate_results": lambda _s: {}, "assemble_results": lambda _s: {},
            "explain_result": lambda _s: self.fail("must not explain"), "persist_turn": lambda s: {"response": {"error": s["error"]}},
        }
        final = run_ask_graph({"question": "q", "trace": [], "callbacks": callbacks})
        self.assertEqual(called, ["compile"])
        self.assertEqual(final["response"]["error"]["code"], "workflow_error")
        self.assertEqual(next(event for event in final["trace"] if event["node"] == "compile_baseline_sql")["status"], "failed")


class SQLWorkflowGuardTests(unittest.TestCase):
    def test_candidate_repair_is_limited_and_invalid_sql_never_runs(self):
        plan = QueryPlan(status="query", metric_ids=["net_sales_amount"], time_range=TimeRange(kind="all"))
        with patch("app.sql_query_service._date_bounds", return_value=("2025-01-01", "2025-01-31", date(2025, 1, 1), date(2025, 1, 31))):
            prepared = prepare_plan_query(plan)
        generated = []
        def bad_candidate(_prompt):
            generated.append(True)
            return {"summary_sql": "DELETE FROM ecommerce_demo.orders", "group_sql": "SELECT * FROM ecommerce_demo.v_valid_order_financials"}
        executed = []
        def fake_execute(sql, params=None, *, row_limit=500):
            executed.append(sql)
            if "COUNT(*)" in sql:
                return {"rows": [{"matching_rows": 4}], "sql": sql}
            return {"rows": [{"net_sales_amount": 123.0}], "sql": sql}
        with patch("app.sql_query_service.execute_readonly", side_effect=fake_execute):
            result = execute_prepared_plan(plan, prepared, bad_candidate, max_sql_attempts=2)
        self.assertEqual(len(generated), 2)
        self.assertTrue(all("DELETE" not in sql and "SELECT *" not in sql for sql in executed))
        self.assertEqual(result["query_trace"]["candidate_attempts"], 2)
        self.assertEqual(result["query_trace"]["fallback_reason"], "candidate_sql_rejected")
        self.assertFalse(result["query_trace"]["sql_generated_by_model"])
        self.assertEqual(result["metrics"]["net_sales_amount"]["value"], 123.0)

    def test_sqlglot_rejects_write_and_wildcard_sql(self):
        for sql in (
            "DELETE FROM ecommerce_demo.orders",
            "SELECT * FROM ecommerce_demo.v_valid_order_financials",
            "SELECT 1; SELECT 2",
            "SELECT order_id FROM ecommerce_demo.orders",
            "SELECT order_id FROM public.v_valid_order_financials",
            "SELECT missing_column FROM ecommerce_demo.v_valid_order_financials",
            "SELECT pg_sleep(1) FROM ecommerce_demo.v_valid_order_financials",
            "SELECT order_id FROM ecommerce_demo.v_valid_order_financials x",
            "SELECT order_id FROM ecommerce_demo.v_valid_order_financials JOIN ecommerce_demo.orders USING (order_id)",
            "SELECT order_id FROM ecommerce_demo.v_valid_order_financials UNION SELECT order_id FROM ecommerce_demo.v_order_financials",
            "WITH x AS (SELECT order_id FROM ecommerce_demo.v_valid_order_financials) SELECT order_id FROM x",
            "SELECT order_id FROM (SELECT order_id FROM ecommerce_demo.v_valid_order_financials) q",
        ):
            with self.subTest(sql=sql), self.assertRaises(SQLQueryError):
                validate_sql(sql)

    def test_sqlglot_accepts_valid_parameterized_aggregate(self):
        sql = "SELECT sales_region, SUM(net_sales_amount) AS net_sales_amount FROM ecommerce_demo.v_valid_order_financials WHERE order_date BETWEEN :date_start AND :date_end GROUP BY sales_region ORDER BY net_sales_amount DESC LIMIT 10"
        self.assertEqual(validate_sql(sql), sql)

    def test_managed_source_requires_qualified_approved_view_and_authorized_columns(self):
        profile = {
            "id": "admin-postgresql-v1", "name": "客户经营库", "source_type": "managed_postgresql", "simulated": False,
            "schema": "approved", "relation": "bi_sales", "authorized_columns": {"net_amount", "region", "net_sales_amount"},
            "metrics": {"net_sales_amount": {"order_expression": 'SUM("net_amount")', "item_expression": 'SUM("net_amount")', "formula": "管理员确认的净销售额", "unit": "CNY", "column": "net_amount"}},
            "dimensions": {"region": {"column": "region", "operations": ["filter", "group"]}},
        }
        valid = 'SELECT SUM("net_amount") AS "net_sales_amount" FROM "approved"."bi_sales"'
        self.assertEqual(validate_sql(valid, profile), valid)
        for sql in (
            'SELECT SUM("net_amount") AS "net_sales_amount" FROM "bi_sales"',
            'SELECT SUM("net_amount") AS "net_sales_amount" FROM "other"."bi_sales"',
            'SELECT SUM("net_amount") AS "net_sales_amount" FROM "approved"."private_sales"',
            'SELECT "private_col" FROM "approved"."bi_sales"',
        ):
            with self.subTest(sql=sql), self.assertRaises(SQLQueryError):
                validate_sql(sql, profile)

    def test_result_comparison_ignores_row_order_and_numeric_representation(self):
        left = {"columns": ["region", "value"], "rows": [{"region": "A", "value": Decimal("1.00")}, {"region": "B", "value": 2}], "truncated": False}
        right = {"columns": ["value", "region"], "rows": [{"region": "B", "value": 2.0}, {"region": "A", "value": 1}], "truncated": False}
        self.assertTrue(rows_equal(left, right))

    def test_result_comparison_rejects_truncated_or_changed_results(self):
        base = {"columns": ["region", "value"], "rows": [{"region": "A", "value": 1}], "truncated": False}
        self.assertFalse(rows_equal(base, {**base, "truncated": True}))
        self.assertFalse(rows_equal(base, {**base, "rows": [{"region": "A", "value": 2}]}))
        self.assertFalse(rows_equal(base, {**base, "rows": [{"region": "A", "value": 1}, {"region": "B", "value": 2}]}))


class ClarificationBindingTests(unittest.TestCase):
    def turn(self, turn_id, *, status="clarify", clarification_status="pending", expires=None):
        return SimpleNamespace(id=turn_id, status=status, context_snapshot={"workflow": {"clarification": {"status": clarification_status, "expires_at": (expires or datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()}}})

    def test_only_latest_pending_turn_can_be_resumed(self):
        old, latest = self.turn("a"), self.turn("b")
        with self.assertRaises(AnalysisFailure) as raised:
            _pending_clarification([old, latest], "a")
        self.assertEqual(raised.exception.code, "clarification_not_pending")
        bound, _ = _pending_clarification([old, latest], "b")
        self.assertIs(bound, latest)

    def test_cancelled_and_expired_turns_cannot_be_resumed(self):
        for turn in (self.turn("a", clarification_status="cancelled"), self.turn("b", expires=datetime.now(timezone.utc) - timedelta(seconds=1))):
            with self.subTest(turn=turn.id), self.assertRaises(AnalysisFailure):
                _pending_clarification([turn], turn.id)


class ExplanationFallbackTests(unittest.TestCase):
    def test_explainer_receives_authoritative_resolved_alias_context(self):
        import json
        from app import analysis_service

        model_response = json.dumps({
            "conclusion": "GP 按当前账户配置对应销售额。",
            "key_changes": [], "drivers": [], "trend_evidence": [],
            "limitations": [], "follow_up_questions": [],
        }, ensure_ascii=False)
        semantics = {
            "metric_ids": ["sales_amount"],
            "metrics": [{"id": "sales_amount", "label": "销售额"}],
            "dimension_ids": [],
            "matched_terms": [{"term": "GP", "concept_id": "sales_amount", "source": "account_alias"}],
        }
        result = {"metrics": {"sales_amount": {"value": 12.5}}, "groups": [], "limitations": []}
        with patch.object(analysis_service, "_call_model", return_value=model_response) as model_call:
            answer, warning = _explain("最近30天的GP是多少？", result, semantics)

        self.assertIsNone(warning)
        self.assertIn("销售额", answer["conclusion"])
        payload = model_call.call_args.args[1]
        self.assertEqual(payload["resolved_semantics"], semantics)
        self.assertEqual(payload["verified_result"]["metrics"]["sales_amount"]["value"], 12.5)

    def test_model_failures_preserve_verified_result_with_warning(self):
        from app import analysis_service

        result = {"metrics": {"net_sales_amount": {"value": 12.5}}, "groups": [], "limitations": []}
        failure = AnalysisFailure("model_not_configured", "not configured")
        with patch.object(analysis_service, "_call_model", side_effect=failure):
            answer, warning = _explain("净销售额是多少", result)
        self.assertIn("服务端完成", answer["conclusion"])
        self.assertIn("AI 文字解读暂不可用", warning)
        self.assertEqual(result["metrics"]["net_sales_amount"]["value"], 12.5)

    def test_empty_invalid_http_and_timeout_interpretations_degrade_safely(self):
        from app import analysis_service

        result = {"metrics": {"net_sales_amount": {"value": 12.5}}, "groups": [], "limitations": []}
        failures = [("empty", ""), ("invalid-json", "not-json"), ("timeout", TimeoutError("timeout")), ("http", RuntimeError("HTTP failure"))]
        for name, failure in failures:
            model_mock = patch.object(analysis_service, "_call_model", return_value=failure) if isinstance(failure, str) else patch.object(analysis_service, "_call_model", side_effect=failure)
            with self.subTest(failure=name), model_mock:
                answer, warning = _explain("净销售额是多少", result)
                self.assertIn("服务端完成", answer["conclusion"])
                self.assertTrue(warning)
                self.assertEqual(result["metrics"]["net_sales_amount"]["value"], 12.5)


class SQLDemoPlanBoundaryTests(unittest.TestCase):
    def test_unavailable_generic_dimensions_in_model_plan_are_rejected(self):
        dimensions = {key: key for key in ("date", "region", "channel", "category", "product")}
        forged = {"status":"query", "metric_ids":["net_sales_amount"], "time_range":{"kind":"last_n_days", "days":30}, "comparison":"none", "filters":[], "group_by":["city"], "sort":None, "limit":10, "request_detail":False, "chart_type":"bar", "clarifying_question":None, "reason":None}
        with patch("app.analysis_service._call_model", return_value=__import__("json").dumps(forged)):
            with self.assertRaises(AnalysisFailure) as raised:
                _make_plan("最近30天按城市统计净销售额", None, {}, dimensions, [], sql_mode=True, question_vocabulary={"matched_concept_ids": [], "matched_terms": []})
        self.assertEqual(raised.exception.code, "unknown_dimension")


if __name__ == "__main__":
    unittest.main()
