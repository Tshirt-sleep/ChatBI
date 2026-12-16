import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from app.managed_postgres import ManagedSourceError, validate_database_host
from app.routes.data_sources import _owned_source


class ManagedPostgresOwnershipTests(unittest.TestCase):
    def test_source_owner_can_access_but_other_account_gets_not_found(self):
        owner_id = uuid4()
        source = SimpleNamespace(id="source-1", owner_user_id=owner_id)
        db = SimpleNamespace(get=lambda _model, _source_id: source)
        owner = SimpleNamespace(mode="user", user_id=owner_id)
        other = SimpleNamespace(mode="user", user_id=uuid4())

        self.assertIs(_owned_source(db, owner, "source-1"), source)
        with self.assertRaises(HTTPException) as raised:
            _owned_source(db, other, "source-1")
        self.assertEqual(raised.exception.status_code, 404)

    def test_demo_identity_cannot_access_personal_source(self):
        owner_id = uuid4()
        source = SimpleNamespace(id="source-1", owner_user_id=owner_id)
        db = SimpleNamespace(get=lambda _model, _source_id: source)
        demo = SimpleNamespace(mode="demo", user_id=None)

        with self.assertRaises(HTTPException) as raised:
            _owned_source(db, demo, "source-1")
        self.assertEqual(raised.exception.status_code, 403)

    def test_production_rejects_local_database_hosts(self):
        with patch("app.managed_postgres.settings.app_env", "production"):
            for host in ("127.0.0.1", "::1", "localhost"):
                with self.subTest(host=host), self.assertRaises(ManagedSourceError) as raised:
                    validate_database_host(host)
                self.assertEqual(raised.exception.code, "database_host_not_allowed")


if __name__ == "__main__":
    unittest.main()
