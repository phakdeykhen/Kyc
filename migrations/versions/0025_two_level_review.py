"""Two-level KYC review: partner customer acceptance, kept apart from OPS identity verification.

Additive only. One tenant table (append-only partner acceptance decisions, isolated per environment
organization by row-level security) and one partner permission, `customers:accept`, granted to the
Owner and Admin roles. OPS identity review reuses manual_reviews and verification_review_tasks.

Revision ID: 0025_two_level_review
Revises: 0024_face_recognition_from_kyc
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0025_two_level_review"
down_revision: Union[str, None] = "0024_face_recognition_from_kyc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORG_SCOPE = "organization_id = NULLIF(current_setting('app.organization_id', true), '')::uuid"
TABLE = "partner_acceptance_decisions"

# Frozen copy of the permission this revision adds to kyc.partners.roles.
NEW = {"customers:accept": "Approve, reject or hold customer acceptance (never changes OPS identity verification)."}
GRANTS = {"OWNER": set(NEW), "ADMIN": set(NEW)}


def _roles(add: bool) -> None:
    """One SQL statement per role, so the migration also renders offline (alembic --sql)."""
    if op.get_context().dialect.name != "postgresql":
        return  # SQLite test databases are built from the models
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
    op.create_table(
        TABLE,
        sa.Column("partner_id", sa.Uuid(), nullable=True),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason_code", sa.String(length=80), nullable=False),
        sa.Column("note_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("key_version", sa.String(length=256), nullable=True),
        sa.Column("decided_by", sa.String(length=128), nullable=False),
        sa.Column("identity_status", sa.String(length=32), nullable=False),
        sa.Column("session_version", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('APPROVED', 'REJECTED', 'ON_HOLD')", name=op.f("ck_partner_acceptance_decisions_acceptance_status")),
        sa.CheckConstraint("environment IN ('SANDBOX', 'PRODUCTION')", name=op.f("ck_partner_acceptance_decisions_acceptance_environment")),
        sa.CheckConstraint("length(reason_code) > 0", name=op.f("ck_partner_acceptance_decisions_acceptance_reason_required")),
        sa.CheckConstraint("(note_ciphertext IS NULL) = (key_version IS NULL)",
                           name=op.f("ck_partner_acceptance_decisions_acceptance_note_key_pair")),
        sa.ForeignKeyConstraint(["organization_id", "session_id"], ["kyc_sessions.organization_id", "kyc_sessions.id"],
                                name=op.f("fk_partner_acceptance_decisions_organization_id_kyc_sessions"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_partner_acceptance_decisions")),
        sa.UniqueConstraint("organization_id", "session_id", "id", name="uq_partner_acceptance_decisions_scope_id"),
    )
    op.create_index("ix_partner_acceptance_decisions_session", TABLE, ["organization_id", "session_id", "created_at"],
                    unique=False)

    permissions = sa.table("partner_permissions", sa.column("code", sa.String), sa.column("description", sa.String))
    op.bulk_insert(permissions, [{"code": code, "description": text} for code, text in NEW.items()])
    _roles(True)

    if op.get_context().dialect.name == "postgresql":
        op.execute(f'ALTER TABLE "{TABLE}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{TABLE}" FORCE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY tenant_isolation ON "{TABLE}" USING ({ORG_SCOPE}) WITH CHECK ({ORG_SCOPE})')
        # The API role's grants come from kyc.db.privileges (scripts/bootstrap_local.py); production applies them
        # after migrating, as for every earlier table.


def downgrade() -> None:
    _roles(False)
    op.execute(sa.text("DELETE FROM partner_permissions WHERE code = 'customers:accept'"))
    op.drop_index("ix_partner_acceptance_decisions_session", table_name=TABLE)
    op.drop_table(TABLE)
