import unittest

from app.demo_business_policy import reader_policy_violations


class DemoBusinessAccessPolicyTests(unittest.TestCase):
    def policy(self, **overrides):
        values = {
            "role_name": "chatbi_reader",
            "transaction_read_only": True,
            "database_create": False,
            "database_temp": False,
            "has_role_memberships": False,
            "has_any_user_schema_create": False,
            "schema_create": False,
            "role_superuser": False,
            "role_createdb": False,
            "role_createrole": False,
            "writable_objects": [],
            "unreadable_required_objects": [],
            "readable_raw_tables": [],
        }
        values.update(overrides)
        return reader_policy_violations(**values)

    def test_accepts_shared_supabase_reader_with_only_approved_view_access(self):
        self.assertEqual(self.policy(), [])

    def test_accepts_local_demo_reader_role(self):
        self.assertEqual(self.policy(role_name="chatbi_demo_reader"), [])

    def test_rejects_raw_table_select(self):
        self.assertIn("raw_table_select_granted", self.policy(readable_raw_tables=["orders"]))

    def test_rejects_missing_approved_view_or_metadata_access(self):
        self.assertIn("required_select_missing", self.policy(unreadable_required_objects=["v_valid_order_financials"]))

    def test_rejects_write_or_elevated_privileges(self):
        violations = self.policy(writable_objects=["orders:update"], role_createdb=True)
        self.assertIn("write_privilege", violations)
        self.assertIn("elevated_role_attribute", violations)


if __name__ == "__main__":
    unittest.main()
