"""Partner sandbox playground: session-based test runs.

A playground run is a real KYC session in the partner's sandbox organization, captured
through the hosted capture flow, so partner_test_verifications gains the session link and
an IN_PROGRESS state. Grants (UPDATE on test applicants and runs) come from kyc.db.privileges.

Revision ID: 0016_partner_playground
Revises: 0015_partner_portal
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0016_partner_playground"
down_revision: Union[str, None] = "0015_partner_portal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "partner_test_verifications"
STATUS = "ck_partner_test_verifications_verification_status"
SHORT = "verification_status"  # the metadata naming convention adds the ck_<table>_ prefix


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("organization_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("session_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
        batch.drop_constraint(op.f(STATUS), type_="check")
        batch.create_check_constraint(SHORT, "status IN ('IN_PROGRESS', 'COMPLETED', 'FAILED')")
    op.create_index("ix_partner_test_verifications_session", TABLE, ["partner_id", "session_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_partner_test_verifications_session", table_name=TABLE)
    op.execute(f"DELETE FROM {TABLE} WHERE status = 'IN_PROGRESS'")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_constraint(op.f(STATUS), type_="check")
        batch.create_check_constraint(SHORT, "status IN ('COMPLETED', 'FAILED')")
        batch.drop_column("completed_at")
        batch.drop_column("session_id")
        batch.drop_column("organization_id")
