"""Double the sandbox request quota for partners still on the old defaults (200/day, 1000/month).

Quotas an administrator changed by hand are left as they are.

Revision ID: 0018_double_sandbox_quota
Revises: 0017_partner_logo
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0018_double_sandbox_quota"
down_revision: Union[str, None] = "0017_partner_logo"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _platform() -> None:
    # partner_quotas has forced row-level security; platform scope sees every partner's row.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SELECT set_config('app.partner_scope', 'platform', true)")


def upgrade() -> None:
    _platform()
    op.execute("UPDATE partner_quotas SET daily_limit = 400, monthly_quota = 2000 "
               "WHERE environment = 'SANDBOX' AND daily_limit = 200 AND monthly_quota = 1000")


def downgrade() -> None:
    _platform()
    op.execute("UPDATE partner_quotas SET daily_limit = 200, monthly_quota = 1000 "
               "WHERE environment = 'SANDBOX' AND daily_limit = 400 AND monthly_quota = 2000")
