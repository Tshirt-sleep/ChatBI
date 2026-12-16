import unittest
import re
from types import SimpleNamespace
from unittest.mock import patch

from app.business_semantics import (
    DIMENSION_LABELS,
    METRIC_LABELS,
    SQL_DEMO_PROFILE,
    retrieve_business_context,
)
from app.analysis_service import _make_plan
from app.sql_query_service import DIMENSION_COLUMNS, METRIC_EXPRESSIONS, VIEW_COLUMNS


class BusinessVocabularyAcceptanceTests(unittest.TestCase):
    def test_common_ecommerce_aliases_normalize_to_metric_ids(self):
        cases = {
            "最近30天 GMV 按渠道看趋势": {"sales_amount", "channel", "date"},
            "看各区域净销额": {"net_sales_amount", "region"},
            "AOV 和有效订单量": {"average_order_value", "order_count"},
            "退款额按商品类别拆分": {"refund_amount", "category"},
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                result = retrieve_business_context(question)
                self.assertTrue(expected.issubset(set(result["matched_concept_ids"])))

    def test_ambiguous_business_terms_require_clarification(self):
        for question in ("本月成交额是多少", "本月成交金额是多少", "各渠道业绩排名", "销售额和业绩趋势"):
            with self.subTest(question=question):
                result = retrieve_business_context(question)
                self.assertTrue(result["ambiguities"])

    def test_explicit_metric_suppresses_ambiguous_shortcut(self):
        result = retrieve_business_context("本月净成交额是多少")
        self.assertFalse(result["ambiguities"])
        self.assertIn("net_sales_amount", result["matched_concept_ids"])

    def test_other_metric_mentioned_elsewhere_does_not_resolve_ambiguity(self):
        result = retrieve_business_context("成交额和净销售额分别是多少")
        self.assertTrue(result["ambiguities"])

    def test_missing_quantity_metric_is_not_rewritten_as_orders(self):
        result = retrieve_business_context("各品类销量是多少")
        self.assertIn("商品件数", result["unsupported_term_reason"])
        self.assertNotIn("order_count", result["matched_concept_ids"])

    def test_user_aliases_are_scoped_to_explicit_account_context(self):
        question = "北极星指标按渠道"
        without_account = retrieve_business_context(question)
        with_account = retrieve_business_context(question, account_aliases={"net_sales_amount": ["北极星指标"]})
        self.assertNotIn("net_sales_amount", without_account["matched_concept_ids"])
        self.assertIn("net_sales_amount", with_account["matched_concept_ids"])
        self.assertIn("account_alias", {item["source"] for item in with_account["matched_terms"]})

    def test_conflicting_user_aliases_are_detected(self):
        result = retrieve_business_context(
            "核心指标是多少",
            account_aliases={"sales_amount": ["核心指标"], "profit": ["核心指标"]},
        )
        self.assertEqual(result["alias_collisions"][0]["concept_ids"], ["profit", "sales_amount"])

    def test_planner_clarifies_or_rejects_before_calling_model(self):
        dataset = SimpleNamespace(name="acceptance", source_type="upload", row_count=10, fields=[], metric_mappings=[])
        with patch("app.analysis_service._call_model") as model_call:
            ambiguous = _make_plan("本月成交额", dataset, {}, {}, [])
            unsupported = _make_plan("各品类销量", dataset, {}, {}, [])
        self.assertEqual(ambiguous.status, "clarify")
        self.assertEqual(unsupported.status, "unsupported")
        model_call.assert_not_called()

    def test_sql_demo_profile_uses_semantic_ids_and_schema_columns(self):
        profile_metrics = SQL_DEMO_PROFILE["metrics"]
        profile_dimensions = SQL_DEMO_PROFILE["dimensions"]
        self.assertEqual(set(profile_metrics), set(METRIC_EXPRESSIONS))
        self.assertEqual(set(profile_dimensions), set(DIMENSION_COLUMNS))

        # These names intentionally differ: contract IDs remain stable while
        # PostgreSQL view aliases describe the source's physical implementation.
        self.assertEqual(profile_metrics["order_count"]["order_expression"], "COUNT(DISTINCT order_id)")
        self.assertEqual(profile_metrics["profit"]["order_expression"], "SUM(contribution_profit)")
        self.assertNotIn("valid_order_count", profile_metrics)
        self.assertNotIn("contribution_profit", profile_metrics)

        functions_and_keywords = {"SUM", "COUNT", "DISTINCT", "NULLIF"}
        for dimension_id, binding in profile_dimensions.items():
            self.assertEqual(DIMENSION_COLUMNS[dimension_id], binding["column"])
            view = "v_valid_item_financials" if binding.get("grain") == "item" else "v_valid_order_financials"
            self.assertIn(binding["column"], VIEW_COLUMNS[view])

        for metric_id, binding in profile_metrics.items():
            self.assertTrue(METRIC_LABELS.get(metric_id), f"missing canonical label: {metric_id}")
            for grain, view in (("order_expression", "v_valid_order_financials"), ("item_expression", "v_valid_item_financials")):
                identifiers = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", binding[grain])) - functions_and_keywords
                self.assertTrue(identifiers.issubset(VIEW_COLUMNS[view]), f"{metric_id}/{grain}: {identifiers - VIEW_COLUMNS[view]}")

        self.assertEqual(SQL_DEMO_PROFILE["unavailable_metrics"]["conversion_rate"], "演示库没有与订单统计范围可可靠关联的访客/流量分母，不提供转化率。")
        self.assertNotIn("conversion_rate", profile_metrics)
        self.assertEqual(DIMENSION_LABELS["region"], "区域（大区）")

    def test_sql_demo_unavailable_metrics_are_not_advertised_as_available(self):
        available = set(SQL_DEMO_PROFILE["metrics"])
        unavailable = set(SQL_DEMO_PROFILE["unavailable_metrics"])
        self.assertTrue(available.isdisjoint(unavailable))
        self.assertIn("visitor_count", unavailable)
        self.assertIn("conversion_rate", unavailable)

    def test_sql_demo_unavailable_metrics_are_rejected_before_model_call(self):
        dimensions = {key: key for key in SQL_DEMO_PROFILE["dimensions"]}
        with patch("app.analysis_service._call_model") as model_call:
            visitor_plan = _make_plan("访客数是多少", None, {}, dimensions, [], sql_mode=True)
            conversion_plan = _make_plan("转化率是多少", None, {}, dimensions, [], sql_mode=True)
        self.assertEqual(visitor_plan.status, "unsupported")
        self.assertIn("没有访客/流量表", visitor_plan.reason)
        self.assertEqual(conversion_plan.status, "unsupported")
        self.assertIn("不提供转化率", conversion_plan.reason)
        model_call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
