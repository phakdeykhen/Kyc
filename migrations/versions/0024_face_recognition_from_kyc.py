"""Face recognition from a person's own KYC selfie, after they agree on the verification page.

Additive only: a nullable link from a sandbox face identity to the KYC session it came from.

Revision ID: 0024_face_recognition_from_kyc
Revises: 0023_ocr_resources
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0024_face_recognition_from_kyc"
down_revision: Union[str, None] = "0023_ocr_resources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("partner_face_identities", sa.Column("kyc_session_id", sa.Uuid(), nullable=True))
    op.add_column("partner_face_identities", sa.Column("organization_id", sa.Uuid(), nullable=True))
    op.create_index("ix_partner_face_identities_kyc_session", "partner_face_identities", ["partner_id", "kyc_session_id"])


def downgrade() -> None:
    op.drop_index("ix_partner_face_identities_kyc_session", table_name="partner_face_identities")
    op.drop_column("partner_face_identities", "organization_id")
    op.drop_column("partner_face_identities", "kyc_session_id")
