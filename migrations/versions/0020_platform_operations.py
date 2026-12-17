"""Platform operations: price list, security incidents, partner announcements and email templates.

billing_prices, security_incidents and email_templates are platform-only (`app.partner_scope = 'platform'`).
A partner may read its own announcements and broadcasts (partner_id IS NULL); only the platform writes them.

Revision ID: 0020_platform_operations
Revises: 0019_partner_workspace
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0020_platform_operations"
down_revision: Union[str, None] = "0019_partner_workspace"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PLATFORM = "current_setting('app.partner_scope', true) = 'platform'"
PLATFORM_ONLY = ("billing_prices", "security_incidents", "email_templates")


def upgrade() -> None:
    op.create_table(
        "billing_prices",
        sa.Column("plan", sa.String(length=24), nullable=False),
        sa.Column("interval", sa.String(length=8), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("included_verifications", sa.Integer(), server_default="0", nullable=False),
        sa.Column("overage_cents", sa.Integer(), server_default="0", nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("plan IN ('FREE_SANDBOX', 'MONTHLY', 'PAY_AS_YOU_GO', 'ENTERPRISE')", name=op.f("ck_billing_prices_price_plan")),
        sa.CheckConstraint("interval IN ('MONTH', 'YEAR')", name=op.f("ck_billing_prices_price_interval")),
        sa.CheckConstraint("amount_cents >= 0 AND included_verifications >= 0 AND overage_cents >= 0",
                           name=op.f("ck_billing_prices_price_amounts")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_billing_prices")),
        sa.UniqueConstraint("plan", "interval", "currency", name="uq_billing_prices_plan_interval_currency"),
    )
    op.create_table(
        "security_incidents",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("severity", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=14), server_default="OPEN", nullable=False),
        sa.Column("partner_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.String(length=4000), nullable=False),
        sa.Column("opened_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution", sa.String(length=2000), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')", name=op.f("ck_security_incidents_incident_severity")),
        sa.CheckConstraint("status IN ('OPEN', 'INVESTIGATING', 'CONTAINED', 'RESOLVED')", name=op.f("ck_security_incidents_incident_status")),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_security_incidents_partner_id_partners"),
                                ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_security_incidents")),
    )
    op.create_index("ix_security_incidents_status", "security_incidents", ["status", "created_at"], unique=False)
    op.create_table(
        "partner_announcements",
        sa.Column("partner_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("severity", sa.String(length=10), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("body", sa.String(length=2000), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('GENERAL', 'MAINTENANCE', 'OUTAGE', 'SECURITY', 'BILLING')",
                           name=op.f("ck_partner_announcements_announcement_kind")),
        sa.CheckConstraint("severity IN ('INFO', 'WARNING', 'CRITICAL')", name=op.f("ck_partner_announcements_announcement_severity")),
        sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], name=op.f("fk_partner_announcements_partner_id_partners"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_partner_announcements")),
    )
    op.create_index("ix_partner_announcements_partner", "partner_announcements", ["partner_id", "created_at"], unique=False)
    op.create_table(
        "email_templates",
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("body", sa.String(length=5000), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_templates")),
        sa.UniqueConstraint("key", name=op.f("uq_email_templates_key")),
    )
    if op.get_context().dialect.name == "postgresql":
        for table in PLATFORM_ONLY:
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            op.execute(f'CREATE POLICY partner_isolation ON "{table}" USING ({PLATFORM}) WITH CHECK ({PLATFORM})')
        readable = f"(partner_id IS NULL OR partner_id = NULLIF(current_setting('app.partner_id', true), '')::uuid OR {PLATFORM})"
        op.execute('ALTER TABLE "partner_announcements" ENABLE ROW LEVEL SECURITY')
        op.execute('ALTER TABLE "partner_announcements" FORCE ROW LEVEL SECURITY')
        op.execute(f'CREATE POLICY partner_isolation ON "partner_announcements" USING ({readable}) WITH CHECK ({PLATFORM})')


def downgrade() -> None:
    op.drop_table("email_templates")
    op.drop_index("ix_partner_announcements_partner", table_name="partner_announcements")
    op.drop_table("partner_announcements")
    op.drop_index("ix_security_incidents_status", table_name="security_incidents")
    op.drop_table("security_incidents")
    op.drop_table("billing_prices")
