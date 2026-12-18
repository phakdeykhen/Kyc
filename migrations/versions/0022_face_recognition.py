"""Face recognition for partners: sandbox mock identities, recognition requests, permissions.

Additive only. Production enrollments keep using the existing optional face-identity tables
(migration 0013); this revision adds the partner-side request log and the sandbox registry.

Revision ID: 0022_face_recognition
Revises: 0021_enterprise_workflows
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "0022_face_recognition"
down_revision: Union[str, None] = "0021_enterprise_workflows"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
PLATFORM = "current_setting('app.partner_scope', true) = 'platform'"
PARTNER_SCOPE = "(partner_id = NULLIF(current_setting('app.partner_id', true), '')::uuid OR " + PLATFORM + ")"
TABLES = ("partner_face_identities", "partner_face_sessions")

# Frozen copy of the permissions this revision adds to kyc.partners.roles.
NEW = {
    "face_recognition:run": "Start face recognition sessions with the camera and read their results.",
    "face_recognition:identity": "See the matched person's name and permitted identity fields in production results.",
    "face_recognition:enroll": "Manage sandbox mock identities and their test face enrollments.",
}
GRANTS = {"OWNER": set(NEW), "ADMIN": set(NEW), "DEVELOPER": {"face_recognition:run", "face_recognition:enroll"}}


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


def _sandbox_service(add: bool) -> None:
    """Face recognition is available in every sandbox; production stays per-partner (superadmin quota editor)."""
    if op.get_context().dialect.name != "postgresql":
        return
    if add:
        op.execute("UPDATE partner_quotas SET allowed_services = allowed_services || '[\"FACE_RECOGNITION\"]'::jsonb "
                   "WHERE environment = 'SANDBOX' AND NOT allowed_services ? 'FACE_RECOGNITION'")
    else:
        op.execute("UPDATE partner_quotas SET allowed_services = COALESCE((SELECT jsonb_agg(value) FROM "
                   "jsonb_array_elements_text(allowed_services) AS value WHERE value <> 'FACE_RECOGNITION'), '[]'::jsonb)")


def upgrade() -> None:
    with op.batch_alter_table("partner_api_logs") as batch:
        batch.drop_constraint(op.f("ck_partner_api_logs_log_source"), type_="check")
        batch.create_check_constraint(op.f("ck_partner_api_logs_log_source"), "source IN ('API', 'PLAYGROUND', 'PORTAL')")

    op.create_table(
        "partner_face_identities",
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=16), server_default="SANDBOX", nullable=False),
        sa.Column("kyc_reference", sa.String(length=64), nullable=False),
        sa.Column("full_name_km", sa.String(length=200), nullable=False),
        sa.Column("full_name_en", sa.String(length=200), nullable=True),
        sa.Column("name_variants", JSON_TYPE, nullable=False),
        sa.Column("kyc_status", sa.String(length=16), server_default="VERIFIED", nullable=False),
        sa.Column("enrollment_status", sa.String(length=20), server_default="NOT_ENROLLED", nullable=False),
        sa.Column("consent_purpose", sa.String(length=80), nullable=True),
        sa.Column("consent_notice_version", sa.String(length=80), nullable=True),
        sa.Column("consent_granted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enrollment_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(length=128), nullable=True),
        sa.Column("revocation_reason", sa.String(length=300), nullable=True),
        sa.Column("deletion_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deletion_requested_by", sa.String(length=128), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("template_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("template_key_version", sa.String(length=64), nullable=True),
        sa.Column("template_model", sa.String(length=160), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("environment = 'SANDBOX'", name=op.f("ck_partner_face_identities_face_identity_sandbox_only")),
        sa.CheckConstraint("kyc_status IN ('VERIFIED', 'PENDING', 'REJECTED')",
                           name=op.f("ck_partner_face_identities_face_identity_kyc_status")),
        sa.CheckConstraint("enrollment_status IN ('NOT_ENROLLED', 'ENROLLED', 'REVOKED', 'DELETION_REQUESTED', 'DELETED')",
                           name=op.f("ck_partner_face_identities_face_identity_enrollment_status")),
        sa.CheckConstraint("(template_ciphertext IS NULL) = (template_key_version IS NULL)",
                           name=op.f("ck_partner_face_identities_face_identity_template_key")),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_partner_face_identities_partner_id_partners"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_partner_face_identities")),
        sa.UniqueConstraint("partner_id", "kyc_reference", name="uq_partner_face_identities_reference"),
    )
    op.create_index("ix_partner_face_identities_status", "partner_face_identities", ["partner_id", "enrollment_status"],
                    unique=False)

    op.create_table(
        "partner_face_sessions",
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("reference_id", sa.String(length=24), nullable=False),
        sa.Column("source", sa.String(length=12), nullable=False),
        sa.Column("api_key_prefix", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="CREATED", nullable=False),
        sa.Column("result_status", sa.String(length=20), nullable=True),
        sa.Column("reason_codes", JSON_TYPE, nullable=False),
        sa.Column("challenge_steps", JSON_TYPE, nullable=False),
        sa.Column("quality", JSON_TYPE, nullable=False),
        sa.Column("liveness", JSON_TYPE, nullable=False),
        sa.Column("match", JSON_TYPE, nullable=False),
        sa.Column("name_check", JSON_TYPE, nullable=False),
        sa.Column("claimed_name", sa.String(length=200), nullable=True),
        sa.Column("matched_identity_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=60), nullable=False),
        sa.Column("settings_version", sa.Integer(), nullable=True),
        sa.Column("scenario", sa.String(length=32), nullable=True),
        sa.Column("simulated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("probe_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("probe_key_version", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=60), nullable=True),
        sa.Column("processing_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("audit_reference", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_status", sa.String(length=16), server_default="NONE", nullable=False),
        sa.Column("reviewed_by", sa.String(length=128), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("environment IN ('SANDBOX', 'PRODUCTION')", name=op.f("ck_partner_face_sessions_environment")),
        sa.CheckConstraint("source IN ('PORTAL', 'API', 'PLAYGROUND')", name=op.f("ck_partner_face_sessions_face_session_source")),
        sa.CheckConstraint("status IN ('CREATED', 'CAPTURED', 'COMPLETED', 'EXPIRED')",
                           name=op.f("ck_partner_face_sessions_face_session_status")),
        sa.CheckConstraint("result_status IS NULL OR result_status IN ('MATCHED', 'NO_MATCH', 'AMBIGUOUS', "
                           "'LIVENESS_FAILED', 'POOR_QUALITY', 'MANUAL_REVIEW', 'TECHNICAL_ERROR')",
                           name=op.f("ck_partner_face_sessions_face_session_result")),
        sa.CheckConstraint("review_status IN ('NONE', 'PENDING', 'CONFIRMED', 'REJECTED')",
                           name=op.f("ck_partner_face_sessions_face_session_review")),
        sa.CheckConstraint("(probe_ciphertext IS NULL) = (probe_key_version IS NULL)",
                           name=op.f("ck_partner_face_sessions_face_session_probe_key")),
        sa.CheckConstraint("environment = 'SANDBOX' OR (scenario IS NULL AND simulated = false)",
                           name=op.f("ck_partner_face_sessions_face_session_scenarios_sandbox_only")),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_partner_face_sessions_partner_id_partners"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_partner_face_sessions")),
        sa.UniqueConstraint("reference_id", name="uq_partner_face_sessions_reference"),
    )
    op.create_index("ix_partner_face_sessions_created", "partner_face_sessions", ["partner_id", "environment", "created_at"],
                    unique=False)
    op.create_index("ix_partner_face_sessions_review", "partner_face_sessions", ["review_status", "created_at"], unique=False)

    permissions = sa.table("partner_permissions", sa.column("code", sa.String), sa.column("description", sa.String))
    op.bulk_insert(permissions, [{"code": code, "description": text} for code, text in NEW.items()])
    _roles(True)
    _sandbox_service(True)

    if op.get_context().dialect.name == "postgresql":
        for table in TABLES:
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            op.execute(f'CREATE POLICY partner_isolation ON "{table}" USING ({PARTNER_SCOPE}) WITH CHECK ({PARTNER_SCOPE})')


def downgrade() -> None:
    _sandbox_service(False)
    _roles(False)
    op.execute(sa.text("DELETE FROM partner_permissions WHERE code IN ('face_recognition:run', 'face_recognition:identity', "
                       "'face_recognition:enroll')"))
    op.drop_index("ix_partner_face_sessions_review", table_name="partner_face_sessions")
    op.drop_index("ix_partner_face_sessions_created", table_name="partner_face_sessions")
    op.drop_table("partner_face_sessions")
    op.drop_index("ix_partner_face_identities_status", table_name="partner_face_identities")
    op.drop_table("partner_face_identities")
    op.execute("UPDATE partner_api_logs SET source = 'PLAYGROUND' WHERE source = 'PORTAL'")
    with op.batch_alter_table("partner_api_logs") as batch:
        batch.drop_constraint(op.f("ck_partner_api_logs_log_source"), type_="check")
        batch.create_check_constraint(op.f("ck_partner_api_logs_log_source"), "source IN ('API', 'PLAYGROUND')")
