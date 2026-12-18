"""Superadmin OCR resource library: original photos (encrypted in the capture store) and their text lines.

Additive only: one platform table, readable and writable only in the platform scope.

Revision ID: 0023_ocr_resources
Revises: 0022_face_recognition
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "0023_ocr_resources"
down_revision: Union[str, None] = "0022_face_recognition"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
PLATFORM = "current_setting('app.partner_scope', true) = 'platform'"


def upgrade() -> None:
    op.create_table(
        "ocr_resources",
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("object_ref", sa.String(length=512), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("lines", JSON_TYPE, nullable=False),
        sa.Column("engine", sa.String(length=160), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('ID_CARD', 'PASSPORT', 'DOCUMENT', 'OTHER')", name=op.f("ck_ocr_resources_ocr_resource_kind")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ocr_resources")),
    )
    op.create_index("ix_ocr_resources_created", "ocr_resources", ["created_at"], unique=False)
    if op.get_context().dialect.name == "postgresql":
        op.execute('ALTER TABLE "ocr_resources" ENABLE ROW LEVEL SECURITY')
        op.execute('ALTER TABLE "ocr_resources" FORCE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY partner_isolation ON "ocr_resources" USING ({PLATFORM}) WITH CHECK ({PLATFORM})')
        # The API role's grants come from kyc.db.privileges (scripts/bootstrap_local.py); production applies them
        # after migrating, as for every earlier table.


def downgrade() -> None:
    op.drop_index("ix_ocr_resources_created", table_name="ocr_resources")
    op.drop_table("ocr_resources")
