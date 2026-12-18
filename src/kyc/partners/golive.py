"""Go Live: a partner applies for production access and a platform administrator decides.

A partner may submit once its sandbox shows a working integration (successful API calls and at
least one finished verification). Approval provisions the PRODUCTION environment with production
quotas, after which `kyc_live_` keys can be created. Rejection keeps the sandbox and allows a new request.
"""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import Field, field_validator
import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import KYCSession
from kyc.db.partner_models import (Partner, PartnerGoLiveRequest, PartnerQuota, PartnerUsage, PartnerUser,
                                   PartnerWebhook, PlatformNotification)
from kyc.domain.enums import SessionStatus
from kyc.partners import service
from kyc.partners.context import enter_environment, set_partner, set_platform
from kyc.partners.dashboard import TOTAL
from kyc.partners.schemas import Email, Strict
from kyc.partners.schemas import VERIFICATION_SERVICES

OPEN_STATUSES = ("SUBMITTED", "UNDER_REVIEW")
FINISHED = (SessionStatus.VERIFIED, SessionStatus.REJECTED, SessionStatus.MANUAL_REVIEW)


class Compliance(Strict):
    """Each statement must be confirmed before production access is requested."""
    lawful_basis: bool = Field(description="We have a lawful basis and the person's consent to verify identities.")
    privacy_notice: bool = Field(description="Our privacy notice tells people their ID and face are processed for verification.")
    data_protection: bool = Field(description="Results and identity data are protected and kept only as long as needed.")
    terms_accepted: bool = Field(description="We accept the production terms of service.")


class GoLiveSubmission(Strict):
    production_use_case: str = Field(min_length=20, max_length=2000)
    estimated_monthly_volume: int = Field(ge=1, le=10_000_000)
    integration_status: Literal["IN_PROGRESS", "COMPLETE"]
    security_contact_name: str = Field(min_length=2, max_length=120)
    security_contact_email: Email
    production_website: str | None = Field(default=None, max_length=300)
    compliance: Compliance

    @field_validator("production_use_case", "security_contact_name")
    @classmethod
    def _collapse(cls, value: str) -> str:
        return " ".join(value.split())


class GoLiveDecision(Strict):
    note: str = Field(min_length=3, max_length=1000)


def request_view(row: PartnerGoLiveRequest) -> dict:
    return {"id": row.id, "status": row.status, "production_use_case": row.production_use_case,
            "estimated_monthly_volume": row.estimated_monthly_volume, "integration_status": row.integration_status,
            "security_contact_name": row.security_contact_name, "security_contact_email": row.security_contact_email,
            "company_profile": row.company_profile, "readiness": row.api_test_results, "compliance": row.compliance,
            "submitted_at": service.aware(row.created_at), "reviewed_at": service.aware(row.reviewed_at),
            "decision_note": row.decision_note}


def latest_request(db: Session, partner_id: UUID) -> PartnerGoLiveRequest | None:
    return db.scalar(sa.select(PartnerGoLiveRequest).where(PartnerGoLiveRequest.partner_id == partner_id)
                     .order_by(PartnerGoLiveRequest.created_at.desc()).limit(1))


def readiness(db: Session, partner_id: UUID, user_id: UUID | None) -> dict:
    """What the sandbox shows about the integration. Required items gate the request."""
    calls = db.scalar(sa.select(sa.func.coalesce(sa.func.sum(PartnerUsage.successes), 0)).where(
        PartnerUsage.partner_id == partner_id, PartnerUsage.environment == "SANDBOX", PartnerUsage.metric == TOTAL)) or 0
    webhooks = db.scalar(sa.select(sa.func.count()).select_from(PartnerWebhook).where(
        PartnerWebhook.partner_id == partner_id, PartnerWebhook.environment == "SANDBOX")) or 0
    user = db.get(PartnerUser, user_id) if user_id else None
    finished = 0
    sandbox = service.environments(db, partner_id).get("SANDBOX")
    if sandbox is not None:
        enter_environment(db, sandbox.organization_id)
        finished = db.scalar(sa.select(sa.func.count()).select_from(KYCSession).where(
            KYCSession.organization_id == sandbox.organization_id, KYCSession.status.in_(FINISHED))) or 0
    checks = [
        {"code": "SANDBOX_API_CALLS", "label": "Successful API calls in the sandbox", "required": True,
         "value": int(calls), "passed": calls >= 1},
        {"code": "SANDBOX_VERIFICATION_FINISHED", "label": "A sandbox verification finished (verified, rejected or in review)",
         "required": True, "value": int(finished), "passed": finished >= 1},
        {"code": "WEBHOOK_CONFIGURED", "label": "A webhook endpoint receives results", "required": False,
         "value": int(webhooks), "passed": webhooks >= 1},
        {"code": "TWO_FACTOR_ENABLED", "label": "Two-step sign-in is on for your account", "required": False,
         "value": None, "passed": bool(user and user.totp_enabled)},
    ]
    return {"checks": checks, "ready": all(check["passed"] for check in checks if check["required"])}


def overview(db: Session, partner_id: UUID, user_id: UUID) -> dict:
    partner = db.get(Partner, partner_id)
    latest = latest_request(db, partner_id)
    ready = readiness(db, partner_id, user_id)
    set_partner(db, partner_id)
    can_submit = (partner.status == "ACTIVE" and partner.production_status not in ("APPROVED", "SUSPENDED", *OPEN_STATUSES)
                  and ready["ready"])
    return {"production_status": partner.production_status, "readiness": ready, "can_submit": can_submit,
            "request": request_view(latest) if latest else None}


def submit(db: Session, partner_id: UUID, user_id: UUID, actor_id: str, body: GoLiveSubmission,
           request: Request) -> PartnerGoLiveRequest:
    partner = db.scalar(sa.select(Partner).where(Partner.id == partner_id).with_for_update())
    if partner.status != "ACTIVE":
        raise HTTPException(403, detail="Your partner application must be approved first.")
    if partner.production_status == "APPROVED":
        raise HTTPException(409, detail="Production access is already approved.")
    if partner.production_status == "SUSPENDED":
        raise HTTPException(409, detail="Production access is suspended. Contact support.")
    if partner.production_status in OPEN_STATUSES:
        raise HTTPException(409, detail="A Go Live request is already waiting for review.")
    unconfirmed = [name for name, value in body.compliance.model_dump().items() if not value]
    if unconfirmed:
        raise HTTPException(422, detail="Confirm every compliance statement before requesting production access.")
    ready = readiness(db, partner_id, user_id)
    set_partner(db, partner_id)
    if not ready["ready"]:
        missing = [check["label"] for check in ready["checks"] if check["required"] and not check["passed"]]
        raise HTTPException(409, detail="Finish testing in the sandbox first: " + "; ".join(missing) + ".")
    row = PartnerGoLiveRequest(
        partner_id=partner_id, status="SUBMITTED", integration_status=body.integration_status,
        company_profile={"company_name": partner.company_name, "country": partner.country, "website": partner.website,
                         "production_website": body.production_website},
        api_test_results=ready, webhook_test_results={},
        security_contact_name=body.security_contact_name, security_contact_email=body.security_contact_email,
        production_use_case=body.production_use_case, estimated_monthly_volume=body.estimated_monthly_volume,
        compliance=body.compliance.model_dump(), submitted_by_user_id=user_id)
    db.add(row)
    partner.production_status = "SUBMITTED"
    db.flush()
    service.audit(db, partner_id, "PARTNER_USER", actor_id, "GO_LIVE_SUBMITTED", request=request,
                  environment="PRODUCTION", target_type="go_live_request", target_id=row.id)
    set_platform(db)
    db.add(PlatformNotification(partner_id=partner_id, kind="GO_LIVE_SUBMITTED",
                                message=f"Go Live request from {partner.company_name} "
                                        f"(about {body.estimated_monthly_volume:,} verifications a month)."))
    db.flush()
    return row


def decide(db: Session, request_id: UUID, approve: bool, note: str, settings, admin_actor: str,
           request: Request) -> PartnerGoLiveRequest:
    set_platform(db)
    row = db.scalar(sa.select(PartnerGoLiveRequest).where(PartnerGoLiveRequest.id == request_id).with_for_update())
    if row is None:
        raise HTTPException(404, detail="Go Live request not found.")
    if row.status not in OPEN_STATUSES:
        raise HTTPException(409, detail=f"This request was already {row.status.lower()}.")
    partner = db.scalar(sa.select(Partner).where(Partner.id == row.partner_id).with_for_update())
    if approve and partner.status != "ACTIVE":
        raise HTTPException(409, detail=f"The partner is {partner.status.lower()}; reactivate it before approving.")
    row.status = "APPROVED" if approve else "REJECTED"
    row.reviewed_by, row.reviewed_at, row.decision_note = admin_actor, service.utcnow(), note
    partner.production_status = row.status
    if approve:
        sandbox_quota = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == partner.id,
                                                                PartnerQuota.environment == "SANDBOX"))
        services = list(sandbox_quota.allowed_services) if sandbox_quota and sandbox_quota.allowed_services \
            else list(VERIFICATION_SERVICES)
        # Production face recognition is enabled per partner by a superadmin, never inherited from the sandbox.
        services = [item for item in services if item != "FACE_RECOGNITION"]
        service.provision_environment(db, partner, "PRODUCTION", settings, services, "PLATFORM_ADMIN", admin_actor, request)
        set_platform(db)
    service.audit(db, partner.id, "PLATFORM_ADMIN", admin_actor, "GO_LIVE_APPROVED" if approve else "GO_LIVE_REJECTED",
                  request=request, environment="PRODUCTION", target_type="go_live_request", target_id=row.id,
                  note=note)
    db.flush()
    return row


def admin_list(db: Session, status: str | None, page: int, page_size: int) -> dict:
    set_platform(db)
    query = sa.select(PartnerGoLiveRequest, Partner).join(Partner, Partner.id == PartnerGoLiveRequest.partner_id)
    if status:
        query = query.where(PartnerGoLiveRequest.status == status)
    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(PartnerGoLiveRequest.created_at.desc())
                      .limit(page_size).offset((page - 1) * page_size)).all()
    return {"total": total, "page": page, "page_size": page_size, "pages": max(-(-total // page_size), 1),
            "items": [request_view(row) | {"partner": service.partner_view(partner)} for row, partner in rows]}
