import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.analysis_service import QueryPlan, TimeRange, _active_sql_profile, _validate_plan_for_dataset
from app.business_semantics import SQL_DEMO_PROFILE
from app.custom_metrics import custom_metric_profile, validate_custom_metric
from app.sql_query_service import compile_plan_sql, validate_sql


VIEWS = {
    "v_valid_order_financials": {
        "grain": "order",
        "columns": {"order_id": "integer", "sales_amount": "numeric", "status": "text"},
    },
    "v_valid_item_financials": {
        "grain": "item",
        "columns": {"order_id": "integer", "line_amount": "numeric", "category": "text"},
    },
}


def metric(**updates):
    base = {
        "label": "折扣后金额", "english_name": "Discounted Amount",
        "definition": "按已批准折扣字段计算的金额。", "english_definition": "",
        "source_view": "v_valid_order_financials", "grain": "order",
        "operation": "sum", "field": "sales_amount",
        "aggregation_rule": "additive", "unit": "CNY", "scope": "有效订单",
        "filters": [{"field": "status", "operator": "eq", "value": "paid"}],
        "aliases": ["折后金额"], "ambiguity_terms": [],
    }
    return {**base, **updates}


class CustomMetricValidationTests(unittest.TestCase):
    def test_active_demo_profile_keeps_runtime_connection_settings(self):
        with patch("app.sql_query_service.settings.demo_business_database_url", "postgresql://reader:secret@localhost/demo"):
            profile = _active_sql_profile(None)
        self.assertEqual(profile["id"], "ecommerce-sql-demo-v1")
        self.assertEqual(profile["database_url"], "postgresql://reader:secret@localhost/demo")

    def test_safe_metric_becomes_parameterized_aggregate(self):
        normalized = validate_custom_metric(metric(), VIEWS)
        profile = custom_metric_profile(normalized)
        self.assertEqual(profile["parameters"], {f"cm_{normalized['id']}_0": "paid"})
        self.assertEqual(profile["order_expression"], f'SUM(CASE WHEN "status" = :cm_{normalized["id"]}_0 THEN "sales_amount" ELSE 0 END)')
        self.assertEqual(profile["grain"], "order")
        self.assertIn("固定过滤条件", profile["formula"])

    def test_metric_view_field_and_grain_are_authorized(self):
        with self.assertRaises(HTTPException):
            validate_custom_metric(metric(field="unapproved_column"), VIEWS)
        with self.assertRaises(HTTPException):
            validate_custom_metric(metric(source_view="customers"), VIEWS)
        with self.assertRaises(HTTPException):
            validate_custom_metric(metric(grain="item"), VIEWS)

    def test_non_numeric_field_cannot_be_summed_but_can_be_counted_distinctly(self):
        with self.assertRaises(HTTPException):
            validate_custom_metric(metric(field="status"), VIEWS)
        normalized = validate_custom_metric(metric(operation="count_distinct", field="status", filters=[]), VIEWS)
        self.assertEqual(custom_metric_profile(normalized)["order_expression"], 'COUNT(DISTINCT "status")')

    def test_ratio_formula_uses_only_selected_aggregates_and_fields(self):
        normalized = validate_custom_metric(metric(
            operation="ratio", numerator_field="sales_amount", numerator_operation="sum",
            denominator_field="order_id", denominator_operation="count_distinct", filters=[],
            unit="percent", aggregation_rule="non_additive",
        ), VIEWS)
        profile = custom_metric_profile(normalized)
        self.assertEqual(profile["order_expression"], '(SUM("sales_amount")) / NULLIF((COUNT(DISTINCT "order_id")), 0)')

    def test_compiler_adds_metric_filter_bind_parameters(self):
        normalized = validate_custom_metric(metric(), VIEWS)
        custom = custom_metric_profile(normalized)
        source_profile = {
            "id": "custom_test", "name": "test", "source_type": "managed_postgresql",
            "schema": "analytics", "relation": "v_valid_order_financials",
            "database_url": "postgresql://example", "authorized_columns": {"order_id", "sales_amount", "status"},
            "metrics": {normalized["id"]: custom},
            "dimensions": {"region": {"column": "status", "operations": ["filter", "group"]}},
            "unavailable_metrics": {},
        }
        plan = SimpleNamespace(metric_ids=[normalized["id"]], group_by=[], filters=[], limit=10, sort=None)
        summary, params, _, _ = compile_plan_sql(plan, None, None, source_profile)
        self.assertIn(f':cm_{normalized["id"]}_0', summary)
        self.assertEqual(params[f"cm_{normalized['id']}_0"], "paid")
        self.assertEqual(validate_sql(summary, source_profile), summary)

    def test_custom_metric_survives_plan_validation_and_sql_compilation(self):
        normalized = validate_custom_metric(metric(filters=[]), VIEWS)
        profile = {
            **SQL_DEMO_PROFILE,
            "metrics": {**SQL_DEMO_PROFILE["metrics"], normalized["id"]: custom_metric_profile(normalized)},
        }
        dimensions = {key: key for key in profile["dimensions"]}
        plan = QueryPlan(
            status="query", metric_ids=[normalized["id"]],
            time_range=TimeRange(kind="last_n_days", days=30), comparison="none",
            filters=[], group_by=[], sort=None, limit=10,
            request_detail=False, chart_type="metric",
        )

        validated = _validate_plan_for_dataset(
            plan, None, {}, dimensions, sql_mode=True, sql_source_profile=profile,
        )
        summary, _, _, _ = compile_plan_sql(validated, "2025-01-01", "2025-01-30", profile)

        self.assertEqual(validated.metric_ids, [normalized["id"]])
        self.assertIn(f'SUM("sales_amount") AS "{normalized["id"]}"', summary)
        self.assertIn('v_valid_order_financials', summary)


if __name__ == "__main__":
    unittest.main()
