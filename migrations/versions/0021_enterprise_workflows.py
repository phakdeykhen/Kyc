"""Enterprise KYC & multi-tenant workflows: attempts, review tasks, billing ledger/items/payments,
support issues, partner notifications, versioned rulesets, versioned platform settings, KYB fields.

Revision ID: 0021_enterprise_workflows
Revises: 0020_platform_operations
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "0021_enterprise_workflows"
down_revision: Union[str, None] = "0020_platform_operations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
ORG_SCOPE = "organization_id = NULLIF(current_setting('app.organization_id', true), '')::uuid"
PLATFORM = "current_setting('app.partner_scope', true) = 'platform'"
PARTNER_SCOPE = "(partner_id = NULLIF(current_setting('app.partner_id', true), '')::uuid OR " + PLATFORM + ")"

ORG_TABLES = ("verification_attempts", "verification_review_tasks")
PARTNER_TABLES = ("usage_ledger", "invoice_items", "payments", "support_issues", "partner_notifications")
PLATFORM_TABLES = ("kyc_ruleset_versions", "platform_setting_versions")


def upgrade() -> None:
    # Additive columns on existing tables
    with op.batch_alter_table("kyc_sessions") as batch:
        batch.add_column(sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("applications") as batch:
        batch.add_column(sa.Column("description", sa.String(length=1000), nullable=True))
        batch.add_column(sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("partners") as batch:
        batch.add_column(sa.Column("kyb_status", sa.String(length=16), server_default="NOT_SUBMITTED", nullable=False))
        batch.add_column(sa.Column("kyb_reviewed_by", sa.String(length=128), nullable=True))
        batch.add_column(sa.Column("kyb_reviewed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("kyb_notes", sa.String(length=1000), nullable=True))
        batch.add_column(sa.Column("kyb_documents", JSON_TYPE, server_default="{}", nullable=False))
        batch.drop_constraint(op.f("ck_partners_partner_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partners_partner_status"),
            "status IN ('PENDING', 'ACTIVE', 'REJECTED', 'SUSPENDED', 'CLOSED')",
        )
        batch.create_check_constraint(
            op.f("ck_partners_kyb_status"),
            "kyb_status IN ('NOT_SUBMITTED', 'PENDING', 'UNDER_REVIEW', 'VERIFIED', 'REJECTED', 'EXPIRED')",
        )

    with op.batch_alter_table("partner_applications") as batch:
        batch.drop_constraint(op.f("ck_partner_applications_application_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partner_applications_application_status"),
            "status IN ('PENDING', 'INFO_REQUESTED', 'APPROVED', 'REJECTED')",
        )

    with op.batch_alter_table("partner_go_live_requests") as batch:
        batch.drop_constraint(op.f("ck_partner_go_live_requests_go_live_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partner_go_live_requests_go_live_status"),
            "status IN ('SUBMITTED', 'UNDER_REVIEW', 'INFO_REQUESTED', 'APPROVED', 'REJECTED', 'SUSPENDED')",
        )

    with op.batch_alter_table("partner_invoices") as batch:
        batch.add_column(sa.Column("paid_cents", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("due_date", sa.Date(), nullable=True))
        batch.add_column(sa.Column("notes", sa.String(length=500), nullable=True))
        batch.drop_constraint(op.f("ck_partner_invoices_invoice_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partner_invoices_invoice_status"),
            "status IN ('DRAFT', 'ISSUED', 'PARTIALLY_PAID', 'PAID', 'OVERDUE', 'VOID')",
        )
        batch.create_check_constraint(op.f("ck_partner_invoices_paid_non_negative"), "paid_cents >= 0")

    with op.batch_alter_table("platform_admins") as batch:
        batch.add_column(sa.Column("role", sa.String(length=24), server_default="SUPERADMIN", nullable=False))
        batch.create_check_constraint(
            op.f("ck_platform_admins_admin_role"),
            "role IN ('SUPERADMIN', 'REVIEWER', 'COMPLIANCE', 'FINANCE', 'SUPPORT')",
        )

    # New organization-scoped KYC workflow tables
    op.create_table(
        "verification_attempts",
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=20), server_default="INITIAL", nullable=False),
        sa.Column("status", sa.String(length=24), server_default="IN_PROGRESS", nullable=False),
        sa.Column("decision", sa.String(length=20), server_default="NOT_DECIDED", nullable=False),
        sa.Column("ruleset_version", sa.String(length=80), nullable=True),
        sa.Column("parent_session_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("attempt_number >= 1", name=op.f("ck_verification_attempts_attempt_number_positive")),
        sa.CheckConstraint("trigger IN ('INITIAL', 'RETRY', 'RECAPTURE')", name=op.f("ck_verification_attempts_attempt_trigger")),
        sa.CheckConstraint("status IN ('CREATED', 'IN_PROGRESS', 'COMPLETED', 'EXPIRED', 'CANCELLED', 'TECHNICAL_ERROR')",
                           name=op.f("ck_verification_attempts_attempt_status")),
        sa.CheckConstraint("decision IN ('PASS', 'REVIEW', 'FAIL', 'NOT_DECIDED')",
                           name=op.f("ck_verification_attempts_attempt_decision")),
        sa.ForeignKeyConstraint(["organization_id", "session_id"], ["kyc_sessions.organization_id", "kyc_sessions.id"],
                                name=op.f("fk_verification_attempts_organization_id_kyc_sessions"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_attempts")),
        sa.UniqueConstraint("organization_id", "session_id", "id", name="uq_verification_attempts_scope_id"),
        sa.UniqueConstraint("organization_id", "session_id", "attempt_number", name="uq_verification_attempts_number"),
    )
    op.create_index("ix_verification_attempts_session", "verification_attempts",
                    ["organization_id", "session_id", "attempt_number"], unique=False)

    op.create_table(
        "verification_review_tasks",
        sa.Column("partner_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="OPEN", nullable=False),
        sa.Column("priority", sa.String(length=16), server_default="NORMAL", nullable=False),
        sa.Column("requires_second_approval", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("assigned_to_admin_id", sa.Uuid(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_decision", sa.String(length=24), nullable=True),
        sa.Column("first_reason_code", sa.String(length=80), nullable=True),
        sa.Column("first_decided_by", sa.String(length=128), nullable=True),
        sa.Column("first_decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("second_decision", sa.String(length=24), nullable=True),
        sa.Column("second_reason_code", sa.String(length=80), nullable=True),
        sa.Column("second_decided_by", sa.String(length=128), nullable=True),
        sa.Column("second_decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('OPEN', 'ASSIGNED', 'PENDING_SECOND_APPROVAL', 'APPROVED', 'REJECTED', 'RECAPTURE_REQUESTED')",
                           name=op.f("ck_verification_review_tasks_review_task_status")),
        sa.CheckConstraint("priority IN ('NORMAL', 'HIGH')", name=op.f("ck_verification_review_tasks_review_task_priority")),
        sa.ForeignKeyConstraint(["organization_id", "session_id"], ["kyc_sessions.organization_id", "kyc_sessions.id"],
                                name=op.f("fk_verification_review_tasks_organization_id_kyc_sessions"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_review_tasks")),
        sa.UniqueConstraint("organization_id", "session_id", "id", name="uq_verification_review_tasks_scope_id"),
        sa.UniqueConstraint("organization_id", "session_id", name="uq_verification_review_tasks_session"),
    )
    op.create_index("ix_verification_review_tasks_status", "verification_review_tasks",
                    ["organization_id", "status", "created_at"], unique=False)

    # New partner-scoped tables
    op.create_table(
        "usage_ledger",
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("application_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("billable", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("unit_amount_cents", sa.Integer(), server_default="0", nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=True),
        sa.Column("period_month", sa.String(length=7), nullable=False),
        sa.Column("notes", sa.String(length=300), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("environment IN ('SANDBOX', 'PRODUCTION')", name=op.f("ck_usage_ledger_environment")),
        sa.CheckConstraint("event_type IN ('VERIFICATION_BILLABLE', 'TECHNICAL_ERROR_WAIVED', 'RETRY_WAIVED', 'CREDIT_ADJUSTMENT')",
                           name=op.f("ck_usage_ledger_ledger_event_type")),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_usage_ledger_partner_id_partners"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_ledger")),
        sa.UniqueConstraint("partner_id", "idempotency_key", name="uq_usage_ledger_idempotency"),
    )
    op.create_index("ix_usage_ledger_partner_period", "usage_ledger", ["partner_id", "period_month", "created_at"], unique=False)

    op.create_table(
        "invoice_items",
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.String(length=240), nullable=False),
        sa.Column("item_type", sa.String(length=24), nullable=False),
        sa.Column("quantity", sa.Integer(), server_default="1", nullable=False),
        sa.Column("unit_amount_cents", sa.Integer(), server_default="0", nullable=False),
        sa.Column("amount_cents", sa.Integer(), server_default="0", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("item_type IN ('SUBSCRIPTION_FEE', 'OVERAGE', 'VERIFICATION_USAGE', 'CREDIT', 'ADJUSTMENT')",
                           name=op.f("ck_invoice_items_invoice_item_type")),
        sa.CheckConstraint("quantity >= 0", name=op.f("ck_invoice_items_item_quantity_non_negative")),
        sa.ForeignKeyConstraint(["invoice_id"], ["partner_invoices.id"], name=op.f("fk_invoice_items_invoice_id_partner_invoices"),
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_invoice_items_partner_id_partners"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_items")),
    )
    op.create_index("ix_invoice_items_invoice", "invoice_items", ["partner_id", "invoice_id"], unique=False)

    op.create_table(
        "payments",
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column("payment_method", sa.String(length=24), server_default="BANK_TRANSFER", nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="RECORDED", nullable=False),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_payments_payment_amount_positive")),
        sa.CheckConstraint("payment_method IN ('BANK_TRANSFER', 'CARD', 'MANUAL_ADJUSTMENT', 'CREDIT_NOTE', 'OTHER')",
                           name=op.f("ck_payments_payment_method")),
        sa.CheckConstraint("status IN ('RECORDED', 'RECONCILED', 'REVERSED')", name=op.f("ck_payments_payment_status")),
        sa.ForeignKeyConstraint(["invoice_id"], ["partner_invoices.id"], name=op.f("fk_payments_invoice_id_partner_invoices"),
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_payments_partner_id_partners"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
    )
    op.create_index("ix_payments_partner_invoice", "payments", ["partner_id", "invoice_id", "created_at"], unique=False)

    op.create_table(
        "support_issues",
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("submitted_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=32), server_default="GENERAL", nullable=False),
        sa.Column("description", sa.String(length=4000), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="OPEN", nullable=False),
        sa.Column("resolution_note", sa.String(length=2000), nullable=True),
        sa.Column("resolved_by", sa.String(length=128), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("environment IS NULL OR environment IN ('SANDBOX', 'PRODUCTION')",
                           name=op.f("ck_support_issues_support_issue_env")),
        sa.CheckConstraint("category IN ('VERIFICATION_DISPUTE', 'TECHNICAL_ERROR', 'BILLING', 'GENERAL')",
                           name=op.f("ck_support_issues_support_issue_category")),
        sa.CheckConstraint("status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED')", name=op.f("ck_support_issues_support_issue_status")),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_support_issues_partner_id_partners"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_issues")),
    )
    op.create_index("ix_support_issues_partner", "support_issues", ["partner_id", "status", "created_at"], unique=False)

    op.create_table(
        "partner_notifications",
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("severity", sa.String(length=10), server_default="INFO", nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("message", sa.String(length=1000), nullable=False),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("severity IN ('INFO', 'WARNING', 'CRITICAL')", name=op.f("ck_partner_notifications_partner_notif_severity")),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_partner_notifications_partner_id_partners"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_partner_notifications")),
    )
    op.create_index("ix_partner_notifications_partner", "partner_notifications", ["partner_id", "read_at", "created_at"], unique=False)

    # New platform-only tables
    op.create_table(
        "kyc_ruleset_versions",
        sa.Column("version", sa.String(length=60), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("rules", JSON_TYPE, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kyc_ruleset_versions")),
        sa.UniqueConstraint("version", name=op.f("uq_kyc_ruleset_versions_version")),
    )

    op.create_table(
        "platform_setting_versions",
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("settings", JSON_TYPE, nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("version_number >= 1", name=op.f("ck_platform_setting_versions_setting_version_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_setting_versions")),
        sa.UniqueConstraint("section", "version_number", name="uq_platform_setting_versions_section_ver"),
    )
    op.create_index("ix_platform_setting_versions_active", "platform_setting_versions", ["section", "active"], unique=False)

    if op.get_context().dialect.name == "postgresql":
        for table in ORG_TABLES:
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            op.execute(f'CREATE POLICY tenant_isolation ON "{table}" USING ({ORG_SCOPE}) WITH CHECK ({ORG_SCOPE})')
        for table in PARTNER_TABLES:
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            op.execute(f'CREATE POLICY partner_isolation ON "{table}" USING ({PARTNER_SCOPE}) WITH CHECK ({PARTNER_SCOPE})')
        for table in PLATFORM_TABLES:
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            op.execute(f'CREATE POLICY partner_isolation ON "{table}" USING ({PLATFORM}) WITH CHECK ({PLATFORM})')


def downgrade() -> None:
    op.drop_index("ix_platform_setting_versions_active", table_name="platform_setting_versions")
    op.drop_table("platform_setting_versions")
    op.drop_table("kyc_ruleset_versions")
    op.drop_index("ix_partner_notifications_partner", table_name="partner_notifications")
    op.drop_table("partner_notifications")
    op.drop_index("ix_support_issues_partner", table_name="support_issues")
    op.drop_table("support_issues")
    op.drop_index("ix_payments_partner_invoice", table_name="payments")
    op.drop_table("payments")
    op.drop_index("ix_invoice_items_invoice", table_name="invoice_items")
    op.drop_table("invoice_items")
    op.drop_index("ix_usage_ledger_partner_period", table_name="usage_ledger")
    op.drop_table("usage_ledger")
    op.drop_index("ix_verification_review_tasks_status", table_name="verification_review_tasks")
    op.drop_table("verification_review_tasks")
    op.drop_index("ix_verification_attempts_session", table_name="verification_attempts")
    op.drop_table("verification_attempts")

    with op.batch_alter_table("platform_admins") as batch:
        batch.drop_constraint(op.f("ck_platform_admins_admin_role"), type_="check")
        batch.drop_column("role")

    with op.batch_alter_table("partner_invoices") as batch:
        batch.drop_constraint(op.f("ck_partner_invoices_paid_non_negative"), type_="check")
        batch.drop_constraint(op.f("ck_partner_invoices_invoice_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partner_invoices_invoice_status"),
            "status IN ('DRAFT', 'ISSUED', 'PAID', 'VOID')",
        )
        batch.drop_column("notes")
        batch.drop_column("due_date")
        batch.drop_column("paid_cents")

    with op.batch_alter_table("partner_go_live_requests") as batch:
        batch.drop_constraint(op.f("ck_partner_go_live_requests_go_live_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partner_go_live_requests_go_live_status"),
            "status IN ('SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'SUSPENDED')",
        )

    with op.batch_alter_table("partner_applications") as batch:
        batch.drop_constraint(op.f("ck_partner_applications_application_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partner_applications_application_status"),
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
        )

    with op.batch_alter_table("partners") as batch:
        batch.drop_constraint(op.f("ck_partners_kyb_status"), type_="check")
        batch.drop_constraint(op.f("ck_partners_partner_status"), type_="check")
        batch.create_check_constraint(
            op.f("ck_partners_partner_status"),
            "status IN ('PENDING', 'ACTIVE', 'REJECTED', 'SUSPENDED')",
        )
        batch.drop_column("kyb_documents")
        batch.drop_column("kyb_notes")
        batch.drop_column("kyb_reviewed_at")
        batch.drop_column("kyb_reviewed_by")
        batch.drop_column("kyb_status")

    with op.batch_alter_table("applications") as batch:
        batch.drop_column("last_activity_at")
        batch.drop_column("description")

    with op.batch_alter_table("kyc_sessions") as batch:
        batch.drop_column("completed_at")
        batch.drop_column("cancelled_at")
