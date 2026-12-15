"""Optional live PostgreSQL test: partner row-level security on the portal tables."""

import os
from pathlib import Path
import unittest
from uuid import uuid4

from alembic import command
from alembic.config import Config
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[1]
TEST_URL = os.environ.get("TEST_DATABASE_URL")


@unittest.skipUnless(TEST_URL, "TEST_DATABASE_URL is not set; live PostgreSQL is unavailable in this runner.")
class PartnerRowLevelSecurityTests(unittest.TestCase):
    def test_partner_isolation_and_platform_opt_in(self):
        parsed = sa.engine.make_url(TEST_URL)
        if not parsed.database or not parsed.database.endswith("_test"):
            self.fail("Use an isolated database whose name ends with _test.")
        engine = sa.create_engine(TEST_URL)
        suffix = uuid4().hex[:16]
        schema, role = f"kyc_test_{suffix}", f"kyc_test_role_{suffix}"
        schema_created = role_created = False
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
                schema_created = True
                connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}"')
                config = Config(str(ROOT / "alembic.ini"))
                config.attributes.update(connection=connection, database_url=TEST_URL)
                command.upgrade(config, "head")
                connection.exec_driver_sql(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS')
                role_created = True
                connection.exec_driver_sql(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"')
                connection.exec_driver_sql(f'GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA "{schema}" TO "{role}"')
                connection.exec_driver_sql(f'SET LOCAL ROLE "{role}"')

                def scope(partner=None, platform=False):
                    connection.execute(sa.text("SELECT set_config('app.partner_id', :p, true), "
                                               "set_config('app.partner_scope', :s, true)"),
                                       {"p": str(partner) if partner else "", "s": "platform" if platform else ""})

                partners = [uuid4(), uuid4()]
                scope(platform=True)
                for index, partner in enumerate(partners):
                    connection.execute(sa.text(
                        "INSERT INTO partners (id, company_name, registration_number, country, business_type, company_email, "
                        "contact_name, contact_phone, business_address, security_settings, created_at, updated_at) VALUES (:id, :name, :reg, 'KH', 'FINTECH', "
                        ":email, 'C', '+85512345678', 'Addr', '{}', now(), now())"),
                        {"id": partner, "name": f"P{index}", "reg": f"R{index}-{suffix}", "email": f"p{index}-{suffix}@x.example"})
                    connection.execute(sa.text(
                        "INSERT INTO partner_audit_logs (id, partner_id, actor_type, actor_id, action, event_metadata, created_at) "
                        "VALUES (:id, :p, 'SYSTEM', 'test', 'TEST', '{}', now())"), {"id": uuid4(), "p": partner})
                count = "SELECT count(*) FROM {}"
                scope()  # no context: nothing is visible
                self.assertEqual(connection.scalar(sa.text(count.format("partners"))), 0)
                for partner in partners:
                    scope(partner)
                    self.assertEqual(connection.scalar(sa.text("SELECT array_agg(id) FROM partners")), [partner])
                    self.assertEqual(connection.scalar(sa.text(count.format("partner_audit_logs"))), 1)
                scope(partners[0])
                with self.assertRaises(sa.exc.ProgrammingError), connection.begin_nested():
                    connection.execute(sa.text(
                        "INSERT INTO partner_audit_logs (id, partner_id, actor_type, actor_id, action, event_metadata, created_at) "
                        "VALUES (:id, :p, 'SYSTEM', 'test', 'FORGED', '{}', now())"), {"id": uuid4(), "p": partners[1]})
                scope(platform=True)
                self.assertEqual(connection.scalar(sa.text(count.format("partners"))), 2)
                connection.exec_driver_sql("RESET ROLE")
        finally:
            with engine.begin() as connection:
                if schema_created:
                    connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
                if role_created:
                    connection.exec_driver_sql(f'DROP ROLE IF EXISTS "{role}"')
            engine.dispose()
