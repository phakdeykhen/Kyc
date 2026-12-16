"""Partner company logo (PNG re-encoded by the API).

Revision ID: 0017_partner_logo
Revises: 0016_partner_playground
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0017_partner_logo"
down_revision: Union[str, None] = "0016_partner_playground"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("partners") as batch:
        batch.add_column(sa.Column("logo_png", sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column("logo_updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("partners") as batch:
        batch.drop_column("logo_updated_at")
        batch.drop_column("logo_png")
