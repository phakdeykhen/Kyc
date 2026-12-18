"""Partner developer portal schema (partner phases 1-10).

Partners are companies that integrate with the KYC API. They sit above the existing tenant
model: every partner environment (SANDBOX, PRODUCTION) is its own `Organization`, so the
KYC engine, API keys, webhooks, storage keyrings and row-level security keep sandbox and
production data apart without any new code path in the verification engine.

Partner-owned rows carry `partner_id` and, where the data belongs to one environment, an
`environment` column. In PostgreSQL every table below has a forced RLS policy keyed on
`app.partner_id` (see migration 0015); platform-wide work (registration, sign-in lookup,
superadmin review) opts in explicitly with `app.partner_scope = 'platform'`.
"""

from datetime import date, datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from kyc.db.models import JSON_VALUE, Base, Record, now

ENVIRONMENTS = ("SANDBOX", "PRODUCTION")
ENVIRONMENT_CHECK = "environment IN ('SANDBOX', 'PRODUCTION')"


def partner_fk():
    return sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], ondelete="CASCADE")


class Partner(Record, Base):
    __tablename__ = "partners"
    company_name: Mapped[str] = mapped_column(sa.String(200))
    registration_number: Mapped[str] = mapped_column(sa.String(80))
    country: Mapped[str] = mapped_column(sa.String(2))
    business_type: Mapped[str] = mapped_column(sa.String(40))
    website: Mapped[str | None] = mapped_column(sa.String(300))
    company_email: Mapped[str] = mapped_column(sa.String(254))
    contact_name: Mapped[str] = mapped_column(sa.String(120))
    contact_phone: Mapped[str] = mapped_column(sa.String(32))
    business_address: Mapped[str] = mapped_column(sa.String(500))
    status: Mapped[str] = mapped_column(sa.String(16), default="PENDING", server_default="PENDING")
    production_status: Mapped[str] = mapped_column(sa.String(16), default="NOT_REQUESTED", server_default="NOT_REQUESTED")
    kyb_status: Mapped[str] = mapped_column(sa.String(16), default="NOT_SUBMITTED", server_default="NOT_SUBMITTED")
    kyb_reviewed_by: Mapped[str | None] = mapped_column(sa.String(128))
    kyb_reviewed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    kyb_notes: Mapped[str | None] = mapped_column(sa.String(1000))
    kyb_documents: Mapped[dict] = mapped_column(JSON_VALUE, default=dict, server_default="{}")
    plan: Mapped[str] = mapped_column(sa.String(24), default="FREE_SANDBOX", server_default="FREE_SANDBOX")
    security_settings: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    # Company logo, re-encoded server-side to a small PNG. Deferred: loaded only when served.
    logo_png: Mapped[bytes | None] = mapped_column(sa.LargeBinary, deferred=True)
    logo_updated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, onupdate=now)
    __table_args__ = (
        sa.CheckConstraint("status IN ('PENDING', 'ACTIVE', 'REJECTED', 'SUSPENDED', 'CLOSED')", name="partner_status"),
        sa.CheckConstraint("production_status IN ('NOT_REQUESTED', 'SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'SUSPENDED')",
                           name="production_status"),
        sa.CheckConstraint("kyb_status IN ('NOT_SUBMITTED', 'PENDING', 'UNDER_REVIEW', 'VERIFIED', 'REJECTED', 'EXPIRED')",
                           name="kyb_status"),
        sa.CheckConstraint("plan IN ('FREE_SANDBOX', 'MONTHLY', 'PAY_AS_YOU_GO', 'ENTERPRISE')", name="partner_plan"),
        sa.UniqueConstraint("company_email", name="uq_partners_company_email"),
        sa.UniqueConstraint("country", "registration_number", name="uq_partners_registration"),
    )


class PartnerApplication(Record, Base):
    """The registration submitted for review. Superadmin approves or rejects it."""

    __tablename__ = "partner_applications"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    use_case: Mapped[str] = mapped_column(sa.String(2000))
    estimated_monthly_volume: Mapped[int] = mapped_column(sa.Integer)
    requested_services: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    terms_version: Mapped[str] = mapped_column(sa.String(40))
    terms_accepted_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    status: Mapped[str] = mapped_column(sa.String(16), default="PENDING", server_default="PENDING")
    reviewed_by: Mapped[str | None] = mapped_column(sa.String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(sa.String(1000))
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("status IN ('PENDING', 'INFO_REQUESTED', 'APPROVED', 'REJECTED')", name="application_status"),
                      sa.CheckConstraint("estimated_monthly_volume >= 0", name="volume_non_negative"),
                      sa.Index("ix_partner_applications_status", "status", "created_at"))


class PartnerUser(Record, Base):
    __tablename__ = "partner_users"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    email: Mapped[str] = mapped_column(sa.String(254))
    full_name: Mapped[str] = mapped_column(sa.String(120))
    # scrypt; NULL while an invitation is outstanding.
    password_hash: Mapped[str | None] = mapped_column(sa.String(200))
    status: Mapped[str] = mapped_column(sa.String(16), default="ACTIVE", server_default="ACTIVE")
    totp_secret_ciphertext: Mapped[bytes | None] = mapped_column(sa.LargeBinary)
    totp_key_version: Mapped[str | None] = mapped_column(sa.String(256))
    totp_enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    totp_last_step: Mapped[int | None] = mapped_column(sa.BigInteger)
    failed_logins: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    invite_token_sha256: Mapped[str | None] = mapped_column(sa.String(64))
    invite_expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    invited_by: Mapped[str | None] = mapped_column(sa.String(128))
    notification_preferences: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    __table_args__ = (partner_fk(),
                      sa.UniqueConstraint("email", name="uq_partner_users_email"),
                      sa.UniqueConstraint("invite_token_sha256", name="uq_partner_users_invite_token"),
                      sa.UniqueConstraint("partner_id", "id", name="uq_partner_users_scope_id"),
                      sa.CheckConstraint("status IN ('INVITED', 'ACTIVE', 'DISABLED')", name="user_status"),
                      sa.CheckConstraint("totp_secret_ciphertext IS NULL OR totp_key_version IS NOT NULL", name="totp_key_required"))


class PartnerRole(Base):
    """Platform-wide role catalogue (seeded). kyc.partners.roles is the authoritative mapping."""

    __tablename__ = "partner_roles"
    code: Mapped[str] = mapped_column(sa.String(24), primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(60))
    description: Mapped[str] = mapped_column(sa.String(300))
    permissions: Mapped[list] = mapped_column(JSON_VALUE, default=list)


class PartnerPermission(Base):
    __tablename__ = "partner_permissions"
    code: Mapped[str] = mapped_column(sa.String(40), primary_key=True)
    description: Mapped[str] = mapped_column(sa.String(300))


class PartnerUserRole(Record, Base):
    __tablename__ = "partner_user_roles"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    user_id: Mapped[UUID] = mapped_column(sa.Uuid)
    role_code: Mapped[str] = mapped_column(sa.String(24), sa.ForeignKey("partner_roles.code", ondelete="RESTRICT"))
    __table_args__ = (partner_fk(),
                      sa.ForeignKeyConstraint(["partner_id", "user_id"], ["partner_users.partner_id", "partner_users.id"], ondelete="CASCADE"),
                      sa.UniqueConstraint("partner_id", "user_id", name="uq_partner_user_roles_user"))


class PartnerEnvironment(Record, Base):
    """One isolated tenant per partner environment; the organization carries the KYC data."""

    __tablename__ = "partner_environments"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    organization_id: Mapped[UUID] = mapped_column(sa.Uuid, sa.ForeignKey("organizations.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(sa.String(16), default="ACTIVE", server_default="ACTIVE")
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.CheckConstraint("status IN ('ACTIVE', 'SUSPENDED')", name="environment_status"),
                      sa.UniqueConstraint("partner_id", "environment", name="uq_partner_environments_env"),
                      sa.UniqueConstraint("organization_id", name="uq_partner_environments_organization"))


class PartnerApiKey(Record, Base):
    """Portal metadata for an `api_keys` row. The secret's hash lives only in api_keys."""

    __tablename__ = "partner_api_keys"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    organization_id: Mapped[UUID] = mapped_column(sa.Uuid)
    api_key_id: Mapped[UUID] = mapped_column(sa.Uuid)
    name: Mapped[str] = mapped_column(sa.String(120))
    created_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    rotated_from_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    rotated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (partner_fk(),
                      sa.ForeignKeyConstraint(["organization_id", "api_key_id"], ["api_keys.organization_id", "api_keys.id"], ondelete="RESTRICT"),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.UniqueConstraint("api_key_id", name="uq_partner_api_keys_api_key"),
                      sa.UniqueConstraint("partner_id", "id", name="uq_partner_api_keys_scope_id"),
                      sa.Index("ix_partner_api_keys_env", "partner_id", "environment", "created_at"))


class PartnerApiKeyPermission(Record, Base):
    __tablename__ = "partner_api_key_permissions"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    partner_api_key_id: Mapped[UUID] = mapped_column(sa.Uuid)
    permission: Mapped[str] = mapped_column(sa.String(40))
    __table_args__ = (partner_fk(),
                      sa.ForeignKeyConstraint(["partner_id", "partner_api_key_id"], ["partner_api_keys.partner_id", "partner_api_keys.id"], ondelete="CASCADE"),
                      sa.UniqueConstraint("partner_api_key_id", "permission", name="uq_partner_api_key_permissions_permission"))


class PartnerWebhook(Record, Base):
    """Portal metadata for a `webhook_endpoints` row in the environment's organization."""

    __tablename__ = "partner_webhooks"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    organization_id: Mapped[UUID] = mapped_column(sa.Uuid)
    endpoint_id: Mapped[UUID] = mapped_column(sa.Uuid)
    name: Mapped[str] = mapped_column(sa.String(120))
    created_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (partner_fk(),
                      sa.ForeignKeyConstraint(["organization_id", "endpoint_id"], ["webhook_endpoints.organization_id", "webhook_endpoints.id"], ondelete="RESTRICT"),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.UniqueConstraint("endpoint_id", name="uq_partner_webhooks_endpoint"),
                      sa.UniqueConstraint("partner_id", "id", name="uq_partner_webhooks_scope_id"))


class PartnerWebhookEvent(Record, Base):
    __tablename__ = "partner_webhook_events"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    partner_webhook_id: Mapped[UUID] = mapped_column(sa.Uuid)
    event_type: Mapped[str] = mapped_column(sa.String(64))
    __table_args__ = (partner_fk(),
                      sa.ForeignKeyConstraint(["partner_id", "partner_webhook_id"], ["partner_webhooks.partner_id", "partner_webhooks.id"], ondelete="CASCADE"),
                      sa.UniqueConstraint("partner_webhook_id", "event_type", name="uq_partner_webhook_events_event"))


class PartnerWebhookDelivery(Record, Base):
    """Partner-visible delivery record: links the outbox delivery and summarises its outcome."""

    __tablename__ = "partner_webhook_deliveries"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    partner_webhook_id: Mapped[UUID] = mapped_column(sa.Uuid)
    delivery_id: Mapped[UUID] = mapped_column(sa.Uuid)
    event_type: Mapped[str] = mapped_column(sa.String(64))
    kind: Mapped[str] = mapped_column(sa.String(8), default="EVENT", server_default="EVENT")
    requested_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    __table_args__ = (partner_fk(),
                      sa.ForeignKeyConstraint(["partner_id", "partner_webhook_id"], ["partner_webhooks.partner_id", "partner_webhooks.id"], ondelete="CASCADE"),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.CheckConstraint("kind IN ('EVENT', 'TEST', 'RETRY')", name="delivery_kind"),
                      sa.UniqueConstraint("delivery_id", name="uq_partner_webhook_deliveries_delivery"),
                      sa.Index("ix_partner_webhook_deliveries_webhook", "partner_id", "partner_webhook_id", "created_at"))


class PartnerApiLog(Record, Base):
    """Request metadata only: never bodies, secrets, document images or biometric data."""

    __tablename__ = "partner_api_logs"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    request_id: Mapped[UUID] = mapped_column(sa.Uuid)
    method: Mapped[str] = mapped_column(sa.String(8))
    endpoint: Mapped[str] = mapped_column(sa.String(160))
    status_code: Mapped[int] = mapped_column(sa.Integer)
    response_time_ms: Mapped[int] = mapped_column(sa.Integer)
    error_code: Mapped[str | None] = mapped_column(sa.String(60))
    error_message: Mapped[str | None] = mapped_column(sa.String(200))
    api_key_prefix: Mapped[str | None] = mapped_column(sa.String(16))
    service: Mapped[str | None] = mapped_column(sa.String(24))
    source: Mapped[str] = mapped_column(sa.String(12), default="API", server_default="API")
    details: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.CheckConstraint("source IN ('API', 'PLAYGROUND', 'PORTAL')", name="log_source"),
                      sa.UniqueConstraint("request_id", name="uq_partner_api_logs_request_id"),
                      sa.Index("ix_partner_api_logs_env_created", "partner_id", "environment", "created_at"),
                      sa.Index("ix_partner_api_logs_endpoint", "partner_id", "environment", "endpoint"))


class PartnerUsage(Record, Base):
    """Daily counters per environment and metric (endpoint group or verification type)."""

    __tablename__ = "partner_usage"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    day: Mapped[date] = mapped_column(sa.Date)
    metric: Mapped[str] = mapped_column(sa.String(40))
    requests: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    successes: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    errors: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.UniqueConstraint("partner_id", "environment", "day", "metric", name="uq_partner_usage_bucket"))


class PartnerQuota(Record, Base):
    __tablename__ = "partner_quotas"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    monthly_quota: Mapped[int] = mapped_column(sa.Integer)
    daily_limit: Mapped[int] = mapped_column(sa.Integer)
    requests_per_minute: Mapped[int] = mapped_column(sa.Integer)
    allowed_services: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    updated_by: Mapped[str | None] = mapped_column(sa.String(128))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, onupdate=now)
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.CheckConstraint("monthly_quota > 0 AND daily_limit > 0 AND requests_per_minute BETWEEN 1 AND 100000", name="quota_limits"),
                      sa.UniqueConstraint("partner_id", "environment", name="uq_partner_quotas_env"))


class PartnerTestApplicant(Record, Base):
    """Synthetic sandbox applicant. Sandbox only; never a real person."""

    __tablename__ = "partner_test_applicants"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16), default="SANDBOX", server_default="SANDBOX")
    full_name: Mapped[str] = mapped_column(sa.String(120))
    date_of_birth: Mapped[date] = mapped_column(sa.Date)
    gender: Mapped[str | None] = mapped_column(sa.String(1))
    nationality: Mapped[str] = mapped_column(sa.String(3))
    document_type: Mapped[str] = mapped_column(sa.String(40))
    document_number: Mapped[str] = mapped_column(sa.String(40))
    expiry_date: Mapped[date] = mapped_column(sa.Date)
    test_email: Mapped[str | None] = mapped_column(sa.String(254))
    test_phone: Mapped[str | None] = mapped_column(sa.String(32))
    created_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("environment = 'SANDBOX'", name="sandbox_only"),
                      sa.CheckConstraint("gender IS NULL OR gender IN ('M', 'F', 'X')", name="gender_code"),
                      sa.UniqueConstraint("partner_id", "id", name="uq_partner_test_applicants_scope_id"))


class PartnerTestDocument(Record, Base):
    """Metadata of an uploaded sandbox test image. Image bytes are processed in memory and discarded."""

    __tablename__ = "partner_test_documents"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16), default="SANDBOX", server_default="SANDBOX")
    applicant_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    verification_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.String(16))
    content_type: Mapped[str] = mapped_column(sa.String(40))
    size_bytes: Mapped[int] = mapped_column(sa.Integer)
    sha256: Mapped[str] = mapped_column(sa.String(64))
    width: Mapped[int | None] = mapped_column(sa.Integer)
    height: Mapped[int | None] = mapped_column(sa.Integer)
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("environment = 'SANDBOX'", name="sandbox_only"),
                      sa.CheckConstraint("kind IN ('ID_FRONT', 'ID_BACK', 'PASSPORT', 'PORTRAIT', 'SELFIE', 'LIVENESS_FRAME')", name="document_kind"),
                      sa.ForeignKeyConstraint(["partner_id", "applicant_id"], ["partner_test_applicants.partner_id", "partner_test_applicants.id"], ondelete="CASCADE"))


class PartnerTestVerification(Record, Base):
    __tablename__ = "partner_test_verifications"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16), default="SANDBOX", server_default="SANDBOX")
    applicant_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.String(16))
    status: Mapped[str] = mapped_column(sa.String(16))
    decision: Mapped[str | None] = mapped_column(sa.String(16))
    simulated: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    engine: Mapped[str] = mapped_column(sa.String(80))
    result: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    error_code: Mapped[str | None] = mapped_column(sa.String(60))
    processing_ms: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    created_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    # Session-based runs (0016): a real sandbox KYC session in the partner's sandbox organization.
    organization_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    session_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    completed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("environment = 'SANDBOX'", name="sandbox_only"),
                      sa.CheckConstraint("kind IN ('OCR', 'MRZ', 'NFC', 'FACE_MATCH', 'LIVENESS', 'FULL')", name="verification_kind"),
                      sa.CheckConstraint("status IN ('IN_PROGRESS', 'COMPLETED', 'FAILED')", name="verification_status"),
                      sa.CheckConstraint("decision IS NULL OR decision IN ('PASS', 'REVIEW', 'FAIL')", name="verification_decision"),
                      sa.ForeignKeyConstraint(["partner_id", "applicant_id"], ["partner_test_applicants.partner_id", "partner_test_applicants.id"], ondelete="SET NULL"),
                      sa.Index("ix_partner_test_verifications_created", "partner_id", "created_at"),
                      sa.Index("ix_partner_test_verifications_session", "partner_id", "session_id"))


class PartnerGoLiveRequest(Record, Base):
    __tablename__ = "partner_go_live_requests"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    status: Mapped[str] = mapped_column(sa.String(16), default="SUBMITTED", server_default="SUBMITTED")
    company_profile: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    integration_status: Mapped[str] = mapped_column(sa.String(24))
    api_test_results: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    webhook_test_results: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    security_contact_name: Mapped[str] = mapped_column(sa.String(120))
    security_contact_email: Mapped[str] = mapped_column(sa.String(254))
    production_use_case: Mapped[str] = mapped_column(sa.String(2000))
    estimated_monthly_volume: Mapped[int] = mapped_column(sa.Integer)
    compliance: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    submitted_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    reviewed_by: Mapped[str | None] = mapped_column(sa.String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(sa.String(1000))
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("status IN ('SUBMITTED', 'UNDER_REVIEW', 'INFO_REQUESTED', 'APPROVED', 'REJECTED', 'SUSPENDED')", name="go_live_status"),
                      sa.CheckConstraint("integration_status IN ('IN_PROGRESS', 'COMPLETE')", name="integration_status"),
                      sa.Index("ix_partner_go_live_requests_status", "status", "created_at"))


class PartnerSubscription(Record, Base):
    """Billing plan record. No payment provider is configured: nothing here charges money."""

    __tablename__ = "partner_subscriptions"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    plan: Mapped[str] = mapped_column(sa.String(24))
    status: Mapped[str] = mapped_column(sa.String(16), default="ACTIVE", server_default="ACTIVE")
    currency: Mapped[str] = mapped_column(sa.String(3), default="USD", server_default="USD")
    monthly_fee_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    included_verifications: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    price_per_verification_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    price_per_api_call_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    payment_provider: Mapped[str | None] = mapped_column(sa.String(40))
    started_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now)
    ended_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    updated_by: Mapped[str | None] = mapped_column(sa.String(128))
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("plan IN ('FREE_SANDBOX', 'MONTHLY', 'PAY_AS_YOU_GO', 'ENTERPRISE')", name="subscription_plan"),
                      sa.CheckConstraint("status IN ('ACTIVE', 'ENDED')", name="subscription_status"),
                      sa.CheckConstraint("monthly_fee_cents >= 0 AND included_verifications >= 0 AND price_per_verification_cents >= 0 AND price_per_api_call_cents >= 0", name="prices_non_negative"),
                      sa.Index("ix_partner_subscriptions_partner", "partner_id", "status"))


class PartnerInvoice(Record, Base):
    __tablename__ = "partner_invoices"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    number: Mapped[str] = mapped_column(sa.String(40))
    period_start: Mapped[date] = mapped_column(sa.Date)
    period_end: Mapped[date] = mapped_column(sa.Date)
    status: Mapped[str] = mapped_column(sa.String(16), default="DRAFT", server_default="DRAFT")
    currency: Mapped[str] = mapped_column(sa.String(3), default="USD", server_default="USD")
    line_items: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    total_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    paid_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    due_date: Mapped[date | None] = mapped_column(sa.Date)
    notes: Mapped[str | None] = mapped_column(sa.String(500))
    issued_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    payment_reference: Mapped[str | None] = mapped_column(sa.String(120))
    recorded_by: Mapped[str | None] = mapped_column(sa.String(128))
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("status IN ('DRAFT', 'ISSUED', 'PARTIALLY_PAID', 'PAID', 'OVERDUE', 'VOID')", name="invoice_status"),
                      sa.CheckConstraint("total_cents >= 0", name="total_non_negative"),
                      sa.CheckConstraint("paid_cents >= 0", name="paid_non_negative"),
                      sa.CheckConstraint("period_end >= period_start", name="invoice_period"),
                      sa.UniqueConstraint("number", name="uq_partner_invoices_number"),
                      sa.UniqueConstraint("partner_id", "period_start", "period_end", name="uq_partner_invoices_period"))


class PartnerAuditLog(Record, Base):
    """Append-only record of every credential, configuration and review action."""

    __tablename__ = "partner_audit_logs"
    partner_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    actor_type: Mapped[str] = mapped_column(sa.String(16))
    actor_id: Mapped[str] = mapped_column(sa.String(128))
    action: Mapped[str] = mapped_column(sa.String(60))
    environment: Mapped[str | None] = mapped_column(sa.String(16))
    target_type: Mapped[str | None] = mapped_column(sa.String(40))
    target_id: Mapped[str | None] = mapped_column(sa.String(64))
    request_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    event_metadata: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    __table_args__ = (sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], ondelete="RESTRICT"),
                      sa.CheckConstraint("actor_type IN ('PARTNER_USER', 'PLATFORM_ADMIN', 'SYSTEM', 'ANONYMOUS')", name="actor_type"),
                      sa.Index("ix_partner_audit_logs_partner_created", "partner_id", "created_at"))


class PlatformAdmin(Record, Base):
    """Superadmin account. Provisioned with scripts/manage_partners.py, never by self-registration."""

    __tablename__ = "platform_admins"
    email: Mapped[str] = mapped_column(sa.String(254))
    full_name: Mapped[str] = mapped_column(sa.String(120))
    password_hash: Mapped[str] = mapped_column(sa.String(200))
    role: Mapped[str] = mapped_column(sa.String(24), default="SUPERADMIN", server_default="SUPERADMIN")
    active: Mapped[bool] = mapped_column(sa.Boolean, default=True, server_default=sa.true())
    totp_secret_ciphertext: Mapped[bytes | None] = mapped_column(sa.LargeBinary)
    totp_key_version: Mapped[str | None] = mapped_column(sa.String(256))
    totp_enabled: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    totp_last_step: Mapped[int | None] = mapped_column(sa.BigInteger)
    failed_logins: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (sa.UniqueConstraint("email", name="uq_platform_admins_email"),
                      sa.CheckConstraint("role IN ('SUPERADMIN', 'REVIEWER', 'COMPLIANCE', 'FINANCE', 'SUPPORT')", name="admin_role"),
                      sa.CheckConstraint("totp_secret_ciphertext IS NULL OR totp_key_version IS NOT NULL", name="totp_key_required"))


class PortalSession(Record, Base):
    """A signed-in browser session. Only a SHA-256 of the cookie value is stored."""

    __tablename__ = "portal_sessions"
    subject_type: Mapped[str] = mapped_column(sa.String(16))
    subject_id: Mapped[UUID] = mapped_column(sa.Uuid)
    partner_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    token_sha256: Mapped[str] = mapped_column(sa.String(64))
    mfa_verified: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (sa.CheckConstraint("subject_type IN ('PARTNER_USER', 'PLATFORM_ADMIN')", name="subject_type"),
                      sa.CheckConstraint("subject_type = 'PLATFORM_ADMIN' OR partner_id IS NOT NULL", name="partner_required"),
                      sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], ondelete="CASCADE"),
                      sa.UniqueConstraint("token_sha256", name="uq_portal_sessions_token"),
                      sa.CheckConstraint("length(token_sha256) = 64", name="token_hash_length"),
                      sa.Index("ix_portal_sessions_subject", "subject_type", "subject_id"))


class PlatformNotification(Record, Base):
    """Superadmin inbox: new partner applications, go-live requests."""

    __tablename__ = "platform_notifications"
    partner_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.String(40))
    message: Mapped[str] = mapped_column(sa.String(300))
    read_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], ondelete="CASCADE"),
                      sa.Index("ix_platform_notifications_unread", "read_at", "created_at"))



class BillingPrice(Record, Base):
    """Price list per plan and billing interval, in the smallest currency unit."""

    __tablename__ = "billing_prices"
    plan: Mapped[str] = mapped_column(sa.String(24))
    interval: Mapped[str] = mapped_column(sa.String(8))
    currency: Mapped[str] = mapped_column(sa.String(3), default="USD", server_default="USD")
    amount_cents: Mapped[int] = mapped_column(sa.Integer)
    included_verifications: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    overage_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    active: Mapped[bool] = mapped_column(sa.Boolean, default=True, server_default=sa.true())
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now())
    updated_by: Mapped[str] = mapped_column(sa.String(128))
    __table_args__ = (sa.UniqueConstraint("plan", "interval", "currency", name="uq_billing_prices_plan_interval_currency"),
                      sa.CheckConstraint("plan IN ('FREE_SANDBOX', 'MONTHLY', 'PAY_AS_YOU_GO', 'ENTERPRISE')", name="price_plan"),
                      sa.CheckConstraint("interval IN ('MONTH', 'YEAR')", name="price_interval"),
                      sa.CheckConstraint("amount_cents >= 0 AND included_verifications >= 0 AND overage_cents >= 0",
                                         name="price_amounts"))


class SecurityIncident(Record, Base):
    """A security incident the platform team tracks from report to resolution."""

    __tablename__ = "security_incidents"
    title: Mapped[str] = mapped_column(sa.String(200))
    severity: Mapped[str] = mapped_column(sa.String(10))
    status: Mapped[str] = mapped_column(sa.String(14), default="OPEN", server_default="OPEN")
    partner_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    description: Mapped[str] = mapped_column(sa.String(4000))
    opened_by: Mapped[str] = mapped_column(sa.String(128))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now())
    updated_by: Mapped[str] = mapped_column(sa.String(128))
    resolved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    resolution: Mapped[str | None] = mapped_column(sa.String(2000))
    __table_args__ = (sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], ondelete="SET NULL"),
                      sa.CheckConstraint("severity IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')", name="incident_severity"),
                      sa.CheckConstraint("status IN ('OPEN', 'INVESTIGATING', 'CONTAINED', 'RESOLVED')", name="incident_status"),
                      sa.Index("ix_security_incidents_status", "status", "created_at"))


class OcrResource(Record, Base):
    """A photo kept by the platform to check and improve OCR: the original (encrypted in the capture
    store, under OCR_RESOURCE_NAMESPACE) and the text lines found on it, with what was read and,
    once a superadmin confirms it, the correct text (label). Not linked to any verification."""

    __tablename__ = "ocr_resources"
    title: Mapped[str] = mapped_column(sa.String(160))
    kind: Mapped[str] = mapped_column(sa.String(16))
    created_by: Mapped[str] = mapped_column(sa.String(128))
    object_ref: Mapped[str] = mapped_column(sa.String(512))
    sha256: Mapped[str] = mapped_column(sa.String(64))
    width: Mapped[int] = mapped_column()
    height: Mapped[int] = mapped_column()
    lines: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    engine: Mapped[str] = mapped_column(sa.String(160))
    updated_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (sa.CheckConstraint("kind IN ('ID_CARD', 'PASSPORT', 'DOCUMENT', 'OTHER')", name="ocr_resource_kind"),
                      sa.Index("ix_ocr_resources_created", "created_at"))


class PartnerAnnouncement(Record, Base):
    """A notice from the platform to one partner, or to every partner when partner_id is NULL."""

    __tablename__ = "partner_announcements"
    partner_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.String(12))
    severity: Mapped[str] = mapped_column(sa.String(10))
    title: Mapped[str] = mapped_column(sa.String(160))
    body: Mapped[str] = mapped_column(sa.String(2000))
    created_by: Mapped[str] = mapped_column(sa.String(128))
    expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (sa.ForeignKeyConstraint(["partner_id"], ["partners.id"], ondelete="CASCADE"),
                      sa.CheckConstraint("kind IN ('GENERAL', 'MAINTENANCE', 'OUTAGE', 'SECURITY', 'BILLING')", name="announcement_kind"),
                      sa.CheckConstraint("severity IN ('INFO', 'WARNING', 'CRITICAL')", name="announcement_severity"),
                      sa.Index("ix_partner_announcements_partner", "partner_id", "created_at"))


class EmailTemplate(Record, Base):
    """An edited email template; keys without a row use the built-in default text."""

    __tablename__ = "email_templates"
    key: Mapped[str] = mapped_column(sa.String(40), unique=True)
    subject: Mapped[str] = mapped_column(sa.String(200))
    body: Mapped[str] = mapped_column(sa.String(5000))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now())
    updated_by: Mapped[str] = mapped_column(sa.String(128))


class UsageLedger(Record, Base):
    """Idempotent usage-based billing ledger reconciling verification sessions against invoices."""

    __tablename__ = "usage_ledger"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    organization_id: Mapped[UUID] = mapped_column(sa.Uuid)
    session_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    application_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    event_type: Mapped[str] = mapped_column(sa.String(32))
    billable: Mapped[bool] = mapped_column(sa.Boolean, default=True, server_default=sa.true())
    unit_amount_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    currency: Mapped[str] = mapped_column(sa.String(3), default="USD", server_default="USD")
    idempotency_key: Mapped[str] = mapped_column(sa.String(128))
    invoice_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    period_month: Mapped[str] = mapped_column(sa.String(7))
    notes: Mapped[str | None] = mapped_column(sa.String(300))
    __table_args__ = (
        partner_fk(),
        sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
        sa.CheckConstraint("event_type IN ('VERIFICATION_BILLABLE', 'TECHNICAL_ERROR_WAIVED', 'RETRY_WAIVED', 'CREDIT_ADJUSTMENT')",
                           name="ledger_event_type"),
        sa.UniqueConstraint("partner_id", "idempotency_key", name="uq_usage_ledger_idempotency"),
        sa.Index("ix_usage_ledger_partner_period", "partner_id", "period_month", "created_at"),
    )


class InvoiceItem(Record, Base):
    """Line item belonging to a partner invoice."""

    __tablename__ = "invoice_items"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    invoice_id: Mapped[UUID] = mapped_column(sa.Uuid)
    description: Mapped[str] = mapped_column(sa.String(240))
    item_type: Mapped[str] = mapped_column(sa.String(24))
    quantity: Mapped[int] = mapped_column(sa.Integer, default=1, server_default="1")
    unit_amount_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    amount_cents: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    __table_args__ = (
        partner_fk(),
        sa.ForeignKeyConstraint(["invoice_id"], ["partner_invoices.id"], ondelete="CASCADE"),
        sa.CheckConstraint("item_type IN ('SUBSCRIPTION_FEE', 'OVERAGE', 'VERIFICATION_USAGE', 'CREDIT', 'ADJUSTMENT')",
                           name="invoice_item_type"),
        sa.CheckConstraint("quantity >= 0", name="item_quantity_non_negative"),
        sa.Index("ix_invoice_items_invoice", "partner_id", "invoice_id"),
    )


class Payment(Record, Base):
    """Recorded payment or credit settlement against a partner invoice."""

    __tablename__ = "payments"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    invoice_id: Mapped[UUID] = mapped_column(sa.Uuid)
    amount_cents: Mapped[int] = mapped_column(sa.Integer)
    currency: Mapped[str] = mapped_column(sa.String(3), default="USD", server_default="USD")
    payment_method: Mapped[str] = mapped_column(sa.String(24), default="BANK_TRANSFER", server_default="BANK_TRANSFER")
    reference: Mapped[str] = mapped_column(sa.String(120))
    status: Mapped[str] = mapped_column(sa.String(16), default="RECORDED", server_default="RECORDED")
    recorded_by: Mapped[str] = mapped_column(sa.String(128))
    paid_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now())
    notes: Mapped[str | None] = mapped_column(sa.String(500))
    __table_args__ = (
        partner_fk(),
        sa.ForeignKeyConstraint(["invoice_id"], ["partner_invoices.id"], ondelete="CASCADE"),
        sa.CheckConstraint("amount_cents > 0", name="payment_amount_positive"),
        sa.CheckConstraint("payment_method IN ('BANK_TRANSFER', 'CARD', 'MANUAL_ADJUSTMENT', 'CREDIT_NOTE', 'OTHER')", name="payment_method"),
        sa.CheckConstraint("status IN ('RECORDED', 'RECONCILED', 'REVERSED')", name="payment_status"),
        sa.Index("ix_payments_partner_invoice", "partner_id", "invoice_id", "created_at"),
    )


class SupportIssue(Record, Base):
    """Support issue submitted by a partner (e.g. from a verification detail or portal)."""

    __tablename__ = "support_issues"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str | None] = mapped_column(sa.String(16))
    session_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    submitted_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    subject: Mapped[str] = mapped_column(sa.String(200))
    category: Mapped[str] = mapped_column(sa.String(32), default="GENERAL", server_default="GENERAL")
    description: Mapped[str] = mapped_column(sa.String(4000))
    status: Mapped[str] = mapped_column(sa.String(16), default="OPEN", server_default="OPEN")
    resolution_note: Mapped[str | None] = mapped_column(sa.String(2000))
    resolved_by: Mapped[str | None] = mapped_column(sa.String(128))
    resolved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now(), onupdate=now)
    __table_args__ = (
        partner_fk(),
        sa.CheckConstraint("environment IS NULL OR environment IN ('SANDBOX', 'PRODUCTION')", name="support_issue_env"),
        sa.CheckConstraint("category IN ('VERIFICATION_DISPUTE', 'TECHNICAL_ERROR', 'BILLING', 'GENERAL')", name="support_issue_category"),
        sa.CheckConstraint("status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED')", name="support_issue_status"),
        sa.Index("ix_support_issues_partner", "partner_id", "status", "created_at"),
    )


class PartnerNotification(Record, Base):
    """In-app notification delivered to a partner account."""

    __tablename__ = "partner_notifications"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.String(40))
    severity: Mapped[str] = mapped_column(sa.String(10), default="INFO", server_default="INFO")
    title: Mapped[str] = mapped_column(sa.String(160))
    message: Mapped[str] = mapped_column(sa.String(1000))
    link: Mapped[str | None] = mapped_column(sa.String(300))
    read_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    __table_args__ = (
        partner_fk(),
        sa.CheckConstraint("severity IN ('INFO', 'WARNING', 'CRITICAL')", name="partner_notif_severity"),
        sa.Index("ix_partner_notifications_partner", "partner_id", "read_at", "created_at"),
    )


class KYCRulesetVersion(Record, Base):
    """Versioned verification rules and thresholds (never applied retroactively to completed sessions)."""

    __tablename__ = "kyc_ruleset_versions"
    version: Mapped[str] = mapped_column(sa.String(60), unique=True)
    active: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    reason: Mapped[str] = mapped_column(sa.String(500))
    created_by: Mapped[str] = mapped_column(sa.String(128))
    effective_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now())
    rules: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)


class PlatformSettingVersion(Record, Base):
    """Versioned platform configuration overrides (countries, document types, OCR, face, API, retention, maintenance)."""

    __tablename__ = "platform_setting_versions"
    section: Mapped[str] = mapped_column(sa.String(32))
    version_number: Mapped[int] = mapped_column(sa.Integer)
    active: Mapped[bool] = mapped_column(sa.Boolean, default=True, server_default=sa.true())
    reason: Mapped[str] = mapped_column(sa.String(500))
    updated_by: Mapped[str] = mapped_column(sa.String(128))
    effective_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now())
    settings: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    __table_args__ = (
        sa.CheckConstraint("version_number >= 1", name="setting_version_positive"),
        sa.UniqueConstraint("section", "version_number", name="uq_platform_setting_versions_section_ver"),
        sa.Index("ix_platform_setting_versions_active", "section", "active"),
    )


class PartnerFaceIdentity(Record, Base):
    """Sandbox mock KYC identity for face recognition tests (synthetic people only).

    The face template, when enrolled, is sealed with the biometric keyring (never the PII
    keyring) and bound to the partner and record. Production enrollments are not stored here:
    they live in the existing optional face-identity tables (`face_subjects`, `face_enrollments`,
    `face_templates`), linked to a verified KYC session.
    """

    __tablename__ = "partner_face_identities"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16), default="SANDBOX", server_default="SANDBOX")
    kyc_reference: Mapped[str] = mapped_column(sa.String(64))
    full_name_km: Mapped[str] = mapped_column(sa.String(200))
    full_name_en: Mapped[str | None] = mapped_column(sa.String(200))
    name_variants: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    kyc_status: Mapped[str] = mapped_column(sa.String(16), default="VERIFIED", server_default="VERIFIED")
    enrollment_status: Mapped[str] = mapped_column(sa.String(20), default="NOT_ENROLLED", server_default="NOT_ENROLLED")
    consent_purpose: Mapped[str | None] = mapped_column(sa.String(80))
    consent_notice_version: Mapped[str | None] = mapped_column(sa.String(80))
    consent_granted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    consent_withdrawn_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    enrolled_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    enrollment_expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    revoked_by: Mapped[str | None] = mapped_column(sa.String(128))
    revocation_reason: Mapped[str | None] = mapped_column(sa.String(300))
    deletion_requested_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    deletion_requested_by: Mapped[str | None] = mapped_column(sa.String(128))
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    template_ciphertext: Mapped[bytes | None] = mapped_column(sa.LargeBinary, deferred=True)
    template_key_version: Mapped[str | None] = mapped_column(sa.String(64))
    template_model: Mapped[str | None] = mapped_column(sa.String(160))
    created_by_user_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    # Set when the person agreed on the verification page to be recognized from their own KYC selfie
    # (0024): the identity is a link to that KYC session, whose live status decides eligibility.
    kyc_session_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    organization_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), default=now, server_default=sa.func.now(), onupdate=now)
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint("environment = 'SANDBOX'", name="face_identity_sandbox_only"),
                      sa.CheckConstraint("kyc_status IN ('VERIFIED', 'PENDING', 'REJECTED')", name="face_identity_kyc_status"),
                      sa.CheckConstraint("enrollment_status IN ('NOT_ENROLLED', 'ENROLLED', 'REVOKED', 'DELETION_REQUESTED', 'DELETED')",
                                         name="face_identity_enrollment_status"),
                      sa.CheckConstraint("(template_ciphertext IS NULL) = (template_key_version IS NULL)", name="face_identity_template_key"),
                      sa.UniqueConstraint("partner_id", "kyc_reference", name="uq_partner_face_identities_reference"),
                      sa.Index("ix_partner_face_identities_status", "partner_id", "enrollment_status"),
                      sa.Index("ix_partner_face_identities_kyc_session", "partner_id", "kyc_session_id"))


class PartnerFaceSession(Record, Base):
    """One face recognition request (portal camera or partner API), in either environment.

    Holds metadata, outcome and a short-lived sealed probe template only. Face images are
    processed in request memory and discarded; the probe is cleared when the request completes
    or expires. Matched identities are referenced by ID, never copied here.
    """

    __tablename__ = "partner_face_sessions"
    partner_id: Mapped[UUID] = mapped_column(sa.Uuid)
    environment: Mapped[str] = mapped_column(sa.String(16))
    organization_id: Mapped[UUID] = mapped_column(sa.Uuid)
    reference_id: Mapped[str] = mapped_column(sa.String(24))
    source: Mapped[str] = mapped_column(sa.String(12))
    api_key_prefix: Mapped[str | None] = mapped_column(sa.String(16))
    status: Mapped[str] = mapped_column(sa.String(16), default="CREATED", server_default="CREATED")
    result_status: Mapped[str | None] = mapped_column(sa.String(20))
    reason_codes: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    challenge_steps: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    quality: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    liveness: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    match: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    name_check: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    claimed_name: Mapped[str | None] = mapped_column(sa.String(200))
    matched_identity_id: Mapped[UUID | None] = mapped_column(sa.Uuid)
    provider: Mapped[str] = mapped_column(sa.String(60))
    settings_version: Mapped[int | None] = mapped_column(sa.Integer)
    scenario: Mapped[str | None] = mapped_column(sa.String(32))
    simulated: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.false())
    probe_ciphertext: Mapped[bytes | None] = mapped_column(sa.LargeBinary, deferred=True)
    probe_key_version: Mapped[str | None] = mapped_column(sa.String(64))
    error_code: Mapped[str | None] = mapped_column(sa.String(60))
    processing_ms: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    created_by: Mapped[str] = mapped_column(sa.String(128))
    audit_reference: Mapped[UUID | None] = mapped_column(sa.Uuid)
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    captured_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    review_status: Mapped[str] = mapped_column(sa.String(16), default="NONE", server_default="NONE")
    reviewed_by: Mapped[str | None] = mapped_column(sa.String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(sa.String(500))
    __table_args__ = (partner_fk(),
                      sa.CheckConstraint(ENVIRONMENT_CHECK, name="environment"),
                      sa.CheckConstraint("source IN ('PORTAL', 'API', 'PLAYGROUND')", name="face_session_source"),
                      sa.CheckConstraint("status IN ('CREATED', 'CAPTURED', 'COMPLETED', 'EXPIRED')", name="face_session_status"),
                      sa.CheckConstraint("result_status IS NULL OR result_status IN ('MATCHED', 'NO_MATCH', 'AMBIGUOUS', "
                                         "'LIVENESS_FAILED', 'POOR_QUALITY', 'MANUAL_REVIEW', 'TECHNICAL_ERROR')",
                                         name="face_session_result"),
                      sa.CheckConstraint("review_status IN ('NONE', 'PENDING', 'CONFIRMED', 'REJECTED')", name="face_session_review"),
                      sa.CheckConstraint("(probe_ciphertext IS NULL) = (probe_key_version IS NULL)", name="face_session_probe_key"),
                      sa.CheckConstraint("environment = 'SANDBOX' OR (scenario IS NULL AND simulated = false)",
                                         name="face_session_scenarios_sandbox_only"),
                      sa.UniqueConstraint("reference_id", name="uq_partner_face_sessions_reference"),
                      sa.Index("ix_partner_face_sessions_created", "partner_id", "environment", "created_at"),
                      sa.Index("ix_partner_face_sessions_review", "review_status", "created_at"))


PARTNER_TABLES = (
    "partners", "partner_applications", "partner_users", "partner_user_roles", "partner_environments",
    "partner_api_keys", "partner_api_key_permissions", "partner_webhooks", "partner_webhook_events",
    "partner_webhook_deliveries", "partner_api_logs", "partner_usage", "partner_quotas", "partner_test_applicants",
    "partner_test_documents", "partner_test_verifications", "partner_go_live_requests", "partner_subscriptions",
    "partner_invoices", "partner_audit_logs",
    "usage_ledger", "invoice_items", "payments", "support_issues", "partner_notifications",
    "partner_face_identities", "partner_face_sessions",
)
# Catalogue tables with no partner data; platform-only tables guarded by `app.partner_scope = 'platform'`.
CATALOGUE_TABLES = ("partner_roles", "partner_permissions")
PLATFORM_TABLES = ("platform_admins", "portal_sessions", "platform_notifications", "billing_prices", "security_incidents",
                   "email_templates", "kyc_ruleset_versions", "platform_setting_versions", "ocr_resources")
# Readable by every partner when partner_id is NULL (a broadcast); written only by the platform.
ANNOUNCEMENT_TABLES = ("partner_announcements",)
