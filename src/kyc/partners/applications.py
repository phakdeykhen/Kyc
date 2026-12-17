"""Applications in the partner portal: one per product or channel that verifies people.

An application holds the hosted verification workflows (country, document, checks), the callback
(return) URLs people are sent back to, branding, limits, and its own credentials. It lives inside one
environment: sandbox applications get `kyc_test_` credentials, production ones `kyc_live_`.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field
import sqlalchemy as sa

from kyc.db.models import ApiKey, Application, KYCSession, VerificationBinding
from kyc.db.partner_models import Partner, PartnerAuditLog, PartnerEnvironment
from kyc.domain.enums import VerificationLevel
from kyc.integrations import service as integration
from kyc.integrations.schemas import ApplicationCreate, Strict
from kyc.partners.context import enter_environment, set_partner
from kyc.partners.dashboard import quota_for
from kyc.partners.service import audit, aware, environment_or_404
from kyc.services import tenancy
from kyc.tenancy.keys import ENVIRONMENT_KEY_PREFIX

# Services each hosted verification level needs; they must be enabled for the environment.
LEVEL_SERVICES = {VerificationLevel.DOCUMENT_FACE_LIVENESS: {"OCR", "FACE_MATCH", "LIVENESS"},
                  VerificationLevel.DOCUMENT_FACE_LIVENESS_NFC: {"OCR", "FACE_MATCH", "LIVENESS", "NFC"}}
DEFAULT_CREDENTIAL_SCOPES = ["sessions:write", "sessions:read", "results:checks", "results:identity"]


class ApplicationSettings(Strict):
    """What a partner configures; the mode always follows the environment."""
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    workflows: dict = Field(min_length=1, max_length=30)
    return_urls: list[str] = Field(min_length=1, max_length=20)
    branding: dict
    # Left out: the environment's own daily and per-minute limits.
    daily_session_quota: int | None = Field(default=None, ge=1, le=1_000_000)
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    issue_initial_credential: bool = False
    initial_credential_name: str | None = Field(default=None, max_length=80)


class CredentialRequest(Strict):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=lambda: list(DEFAULT_CREDENTIAL_SCOPES), min_length=1, max_length=9)
    expires_in_days: int = Field(default=365, ge=1, le=730)


def _validated(portal, environment: str, body: ApplicationSettings) -> ApplicationCreate:
    quota = quota_for(portal.db, portal.actor.partner_id, environment)
    values = body.model_dump(exclude={"description", "issue_initial_credential", "initial_credential_name"})
    values["daily_session_quota"] = values["daily_session_quota"] or (quota.daily_limit if quota else 1000)
    values["rate_limit_per_minute"] = values["rate_limit_per_minute"] or (quota.requests_per_minute if quota else 60)
    try:
        settings = ApplicationCreate(mode="production" if environment == "PRODUCTION" else "sandbox", **values)
    except ValueError as error:
        raise HTTPException(422, detail=str(error).splitlines()[-1] if str(error) else "Invalid application.") from None
    for url in settings.return_urls:
        integration.destination(url)
    enabled = set(quota.allowed_services or []) if quota else set()
    for key, workflow in settings.workflows.items():
        missing = LEVEL_SERVICES.get(workflow.verification_level, set()) - enabled
        if missing:
            raise HTTPException(422, detail=f"Workflow {key} needs {', '.join(sorted(missing))}, which is not enabled "
                                            f"for your {environment.lower()} environment.")
    if quota and settings.rate_limit_per_minute > quota.requests_per_minute:
        raise HTTPException(422, detail=f"rate_limit_per_minute: your {environment.lower()} limit is "
                                        f"{quota.requests_per_minute} requests per minute.")
    return settings


def _enabled_services(workflows: dict) -> list[str]:
    services: set[str] = set()
    for row in (workflows or {}).values():
        level_val = row.get("verification_level") if isinstance(row, dict) else getattr(row, "verification_level", None)
        if level_val:
            try:
                services |= LEVEL_SERVICES.get(VerificationLevel(level_val), set())
            except ValueError:
                pass
    return sorted(services)


def _view(db, row: Application, organization_id: UUID) -> dict:
    credentials = db.scalar(sa.select(sa.func.count()).select_from(ApiKey).where(
        ApiKey.organization_id == organization_id, ApiKey.application_id == row.id, ApiKey.revoked_at.is_(None))) or 0
    verifications = db.scalar(sa.select(sa.func.count()).select_from(VerificationBinding).where(
        VerificationBinding.organization_id == organization_id, VerificationBinding.application_id == row.id)) or 0
    latest_session = db.scalar(sa.select(sa.func.max(VerificationBinding.created_at)).where(
        VerificationBinding.organization_id == organization_id, VerificationBinding.application_id == row.id))
    last_activity = row.last_activity_at or latest_session or row.created_at
    return {"id": row.id, "name": row.name, "description": row.description,
            "environment": "PRODUCTION" if row.mode == "production" else "SANDBOX",
            "status": "ACTIVE" if row.active else "DISABLED",
            "enabled_services": _enabled_services(row.workflows),
            "workflows": row.workflows, "return_urls": row.return_urls,
            "branding": row.branding, "daily_session_quota": row.daily_session_quota,
            "rate_limit_per_minute": row.rate_limit_per_minute, "active_credentials": credentials,
            "verifications": verifications, "created_at": aware(row.created_at),
            "last_activity_at": aware(last_activity)}


def _scope(portal, environment: str):
    env = environment_or_404(portal.db, portal.actor.partner_id, environment)
    enter_environment(portal.db, env.organization_id)
    return env


def _get(portal, environment: str, application_id: UUID, lock: bool = False) -> tuple[Application, UUID]:
    env = _scope(portal, environment)
    query = sa.select(Application).where(Application.organization_id == env.organization_id,
                                         Application.id == application_id)
    row = portal.db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, detail="Application not found.")
    return row, env.organization_id


def list_applications(portal, environment: str) -> dict:
    portal.require("applications:read")
    env = _scope(portal, environment)
    rows = portal.db.scalars(sa.select(Application).where(Application.organization_id == env.organization_id)
                             .order_by(Application.created_at.desc())).all()
    return {"environment": environment, "items": [_view(portal.db, row, env.organization_id) for row in rows],
            "capabilities": {"verification_levels": [level.value for level in LEVEL_SERVICES],
                             "credential_scopes": sorted(integration.APPLICATION_SCOPES)}}


def detail(portal, environment: str, application_id: UUID) -> dict:
    portal.require("applications:read")
    row, org_id = _get(portal, environment, application_id)
    db = portal.db
    keys = [tenancy.key_view(k) for k in db.scalars(sa.select(ApiKey).where(
        ApiKey.organization_id == org_id, ApiKey.application_id == row.id).order_by(ApiKey.created_at.desc())).all()]
    sessions_count = db.scalar(sa.select(sa.func.count()).select_from(VerificationBinding).where(
        VerificationBinding.organization_id == org_id, VerificationBinding.application_id == row.id)) or 0
    recent_bindings = db.execute(
        sa.select(VerificationBinding, KYCSession).join(
            KYCSession, sa.and_(KYCSession.organization_id == VerificationBinding.organization_id,
                                KYCSession.id == VerificationBinding.session_id)
        ).where(VerificationBinding.organization_id == org_id, VerificationBinding.application_id == row.id)
        .order_by(VerificationBinding.created_at.desc()).limit(10)
    ).all()
    recent_sessions = [
        {"session_id": str(sess.id), "reference": bind.reference or sess.user_id, "workflow_id": bind.workflow_id,
         "status": "TECHNICAL_ERROR" if bind.technical_error else sess.status.value, "created_at": aware(sess.created_at)}
        for bind, sess in recent_bindings
    ]
    partner = db.get(Partner, portal.actor.partner_id)
    prod_env = db.scalar(sa.select(PartnerEnvironment).where(
        PartnerEnvironment.partner_id == portal.actor.partner_id, PartnerEnvironment.environment == "PRODUCTION"))
    set_partner(db, portal.actor.partner_id)
    audits = db.scalars(sa.select(PartnerAuditLog).where(
        PartnerAuditLog.partner_id == portal.actor.partner_id,
        PartnerAuditLog.target_id == str(row.id),
    ).order_by(PartnerAuditLog.created_at.desc()).limit(20)).all()
    enter_environment(db, org_id)
    return _view(db, row, org_id) | {
        "credentials": keys,
        "api_usage": {"total_sessions": sessions_count, "active_credentials": sum(1 for k in keys if k["status"] == "ACTIVE")},
        "recent_sessions": recent_sessions,
        "activity": [{"action": a.action, "actor": a.actor_id, "at": aware(a.created_at)} for a in audits],
        "production_access": {
            "production_status": partner.production_status if partner else "NOT_REQUESTED",
            "production_available": bool(prod_env and prod_env.status == "ACTIVE"),
        },
    }


def create(portal, environment: str, body: ApplicationSettings) -> dict:
    portal.require("applications:manage")
    settings = _validated(portal, environment, body)
    env = _scope(portal, environment)
    now = datetime.now(timezone.utc)
    row = Application(organization_id=env.organization_id, description=body.description,
                      last_activity_at=now, **settings.model_dump(mode="json"))
    portal.db.add(row)
    portal.db.flush()
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "APPLICATION_CREATED",
          request=portal.request, environment=environment, target_type="application", target_id=row.id, name=row.name)
    out = _view(portal.db, row, env.organization_id)
    if body.issue_initial_credential:
        if environment == "PRODUCTION" and "keys:manage_live" not in portal.actor.permissions:
            raise HTTPException(403, detail="Only a partner owner or admin can create production credentials.")
        cred_name = " ".join((body.initial_credential_name or f"{row.name} key").split())[:80]
        key, secret = tenancy.create_key(
            portal.db, env.organization_id, cred_name, list(DEFAULT_CREDENTIAL_SCOPES),
            portal.actor.actor_id, portal.request_id, expires_in_days=365,
            rate_limit_per_minute=row.rate_limit_per_minute, application_id=row.id,
            prefix=ENVIRONMENT_KEY_PREFIX[environment],
        )
        audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "APPLICATION_CREDENTIAL_CREATED",
              request=portal.request, environment=environment, target_type="application", target_id=row.id,
              key_prefix=key.key_prefix, scopes=sorted(DEFAULT_CREDENTIAL_SCOPES))
        out["initial_credential"] = {
            "credential": tenancy.key_view(key), "secret": secret,
            "notice": "The secret is shown only once. Store it securely; it cannot be shown again.",
        }
        out["active_credentials"] = 1
    return out


def update(portal, environment: str, application_id: UUID, body: ApplicationSettings) -> dict:
    portal.require("applications:manage")
    settings = _validated(portal, environment, body)
    row, organization_id = _get(portal, environment, application_id, lock=True)
    for key, value in settings.model_dump(mode="json").items():
        setattr(row, key, value)
    row.description = body.description
    row.last_activity_at = datetime.now(timezone.utc)
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "APPLICATION_CONFIGURED",
          request=portal.request, environment=environment, target_type="application", target_id=row.id)
    return _view(portal.db, row, organization_id)


def set_active(portal, environment: str, application_id: UUID, active: bool) -> dict:
    portal.require("applications:manage")
    row, organization_id = _get(portal, environment, application_id, lock=True)
    row.active = active
    row.last_activity_at = datetime.now(timezone.utc)
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id,
          "APPLICATION_ENABLED" if active else "APPLICATION_DISABLED", request=portal.request,
          environment=environment, target_type="application", target_id=row.id)
    return _view(portal.db, row, organization_id)


def credentials(portal, environment: str, application_id: UUID) -> dict:
    portal.require("applications:read")
    row, organization_id = _get(portal, environment, application_id)
    keys = portal.db.scalars(sa.select(ApiKey).where(ApiKey.organization_id == organization_id,
                                                     ApiKey.application_id == row.id)
                             .order_by(ApiKey.created_at.desc())).all()
    return {"items": [tenancy.key_view(key) for key in keys]}


def create_credential(portal, environment: str, application_id: UUID, body: CredentialRequest) -> dict:
    portal.require("applications:manage")
    if environment == "PRODUCTION" and "keys:manage_live" not in portal.actor.permissions:
        raise HTTPException(403, detail="Only a partner owner or admin can create production credentials.")
    unknown = set(body.scopes) - integration.APPLICATION_SCOPES
    if unknown:
        raise HTTPException(422, detail=f"scopes: choose from {', '.join(sorted(integration.APPLICATION_SCOPES))}.")
    row, organization_id = _get(portal, environment, application_id)
    if not row.active:
        raise HTTPException(409, detail="Enable the application before creating credentials.")
    key, secret = tenancy.create_key(portal.db, organization_id, " ".join(body.name.split()), sorted(set(body.scopes)),
                                     portal.actor.actor_id, portal.request_id, expires_in_days=body.expires_in_days,
                                     rate_limit_per_minute=row.rate_limit_per_minute, application_id=row.id,
                                     prefix=ENVIRONMENT_KEY_PREFIX[environment])
    row.last_activity_at = datetime.now(timezone.utc)
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "APPLICATION_CREDENTIAL_CREATED",
          request=portal.request, environment=environment, target_type="application", target_id=row.id,
          key_prefix=key.key_prefix, scopes=sorted(set(body.scopes)))
    return {"credential": tenancy.key_view(key), "secret": secret,
            "notice": "The secret is shown only in this response. Store it now; it cannot be shown again."}


def revoke_credential(portal, environment: str, application_id: UUID, credential_id: UUID) -> dict:
    portal.require("applications:manage")
    row, organization_id = _get(portal, environment, application_id)
    key = portal.db.scalar(sa.select(ApiKey).where(ApiKey.organization_id == organization_id, ApiKey.id == credential_id,
                                                   ApiKey.application_id == row.id))
    if key is None:
        raise HTTPException(404, detail="Credential not found.")
    if key.revoked_at is None:
        key = tenancy.revoke_key(portal.db, organization_id, key.id, portal.actor.actor_id, portal.request_id)
        row.last_activity_at = datetime.now(timezone.utc)
        audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "APPLICATION_CREDENTIAL_REVOKED",
              request=portal.request, environment=environment, target_type="application", target_id=row.id,
              key_prefix=key.key_prefix)
    return tenancy.key_view(key)
