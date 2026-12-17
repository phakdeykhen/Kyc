"""Readiness refuses a database whose revision differs from __schema_revision__, so it must follow the newest migration."""

from pathlib import Path
import unittest

from alembic.config import Config
from alembic.script import ScriptDirectory

from kyc import __schema_revision__

ROOT = Path(__file__).resolve().parents[1]


class SchemaRevisionTests(unittest.TestCase):
    def test_expected_revision_is_the_single_migration_head(self):
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        heads = ScriptDirectory.from_config(config).get_heads()
        self.assertEqual(heads, [__schema_revision__],
                         "Set kyc.__schema_revision__ to the newest migration, or /health/ready reports SCHEMA_REVISION_MISMATCH.")
