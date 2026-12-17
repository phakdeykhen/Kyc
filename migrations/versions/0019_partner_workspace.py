"""Partner portal permissions for applications and verification management (catalogue copy for SQL reports).

kyc.partners.roles stays authoritative; this keeps partner_permissions and partner_roles in step.

Revision ID: 0019_partner_workspace
Revises: 0018_double_sandbox_quota
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0019_partner_workspace"
down_revision: Union[str, None] = "0018_double_sandbox_quota"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW = {
    "applications:read": "View applications, their workflows, callback URLs and credentials (never secrets).",
    "applications:manage": "Create and change applications, callback URLs, enabled workflows and credentials.",
    "verifications:read": "View verification sessions, their status, checks and failure reasons (identity data masked).",
    "verifications:report": "See identity data in verifications and download verification reports.",
}
GRANTS = {"OWNER": set(NEW), "ADMIN": set(NEW), "DEVELOPER": {"applications:read", "applications:manage", "verifications:read"},
          "VIEWER": {"applications:read", "verifications:read"}}


def _roles(add: bool) -> None:
    """One SQL statement per role, so the migration also renders offline (alembic --sql)."""
    if op.get_context().dialect.name != "postgresql":
        return  # SQLite test databases are built from the models, which already carry the new permissions
    for code, granted in GRANTS.items():
        values = ", ".join(f"'{value}'" for value in sorted(granted))
        if add:
            merged = (f"SELECT COALESCE(jsonb_agg(DISTINCT value ORDER BY value), '[]'::jsonb) FROM jsonb_array_elements_text("
                      f"permissions || jsonb_build_array({values})) AS value")
        else:
            merged = (f"SELECT COALESCE(jsonb_agg(value ORDER BY value), '[]'::jsonb) FROM jsonb_array_elements_text(permissions) "
                      f"AS value WHERE value NOT IN ({values})")
        op.execute(f"UPDATE partner_roles SET permissions = ({merged}) WHERE code = '{code}'")


def upgrade() -> None:
    permissions = sa.table("partner_permissions", sa.column("code", sa.String), sa.column("description", sa.String))
    op.bulk_insert(permissions, [{"code": code, "description": text} for code, text in NEW.items()])
    _roles(True)


def downgrade() -> None:
    _roles(False)
    op.execute(sa.text("DELETE FROM partner_permissions WHERE code IN ('applications:read', 'applications:manage', "
                       "'verifications:read', 'verifications:report')"))
