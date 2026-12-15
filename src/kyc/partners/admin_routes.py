"""Superadmin API (`/api/admin/*`): partner applications, partners, notifications.

Superadmins are provisioned with scripts/manage_partners.py. Their session cookie is
separate from partner sessions and is never accepted by partner routes (or vice versa).
"""

import math
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
import sqlalchemy as sa

from kyc.db.partner_models import (Partner, PartnerApplication, PartnerAuditLog, PartnerUser, PartnerUserRole,
                                   PlatformAdmin, PlatformNotification, PortalSession)
from kyc.partners import insights, mfa, service
from kyc.partners.auth import ADMIN_COOKIE, Superadmin, SuperadminPendingMfa, check_csrf, clear_session_cookie, set_session_cookie
from kyc.partners.routes import client, throttle
from kyc.partners.schemas import ApplicationDecision, Login, MfaCode, QuotaUpdate

router = APIRouter(prefix="/api/admin", tags=["partner administration"])


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    check_csrf(request)
    throttle(request, f"admin-login/{client(request)}", 10)
    throttle(request, f"admin-login-email/{body.email}", 5)
    settings = request.app.state.settings
    refusal = None
    with request.app.state.session_factory() as db, db.begin():
        try:
            _, token, mfa_required = service.admin_login(db, body.email, body.password, settings, request)
        except service.LoginRefused as error:
            refusal = error
    if refusal is not None:
        raise HTTPException(refusal.status, detail=refusal.detail)
    set_session_cookie(response, request, ADMIN_COOKIE, token, settings.portal_session_hours * 3600)
    return {"mfa_required": mfa_required}


@router.post("/auth/mfa")
def verify_mfa(body: MfaCode, admin: SuperadminPendingMfa):
    throttle(admin.request, f"admin-mfa/{admin.actor.session_id}", 5)
    account = admin.db.get(PlatformAdmin, admin.actor.admin_id)
    if not account.totp_enabled or not mfa.check_code(account, body.code, admin.request.app.state):
        admin.request.state.security_reason = "PORTAL_MFA_FAILED"
        raise HTTPException(401, detail="That code is not valid.")
    admin.db.get(PortalSession, admin.actor.session_id).mfa_verified = True
    account.last_login_at = service.utcnow()
    return {"mfa_verified": True}


@router.post("/auth/logout")
def logout(admin: SuperadminPendingMfa, response: Response):
    service.end_session(admin.db, admin.actor.session_id)
    clear_session_cookie(response, admin.request, ADMIN_COOKIE)
    return {"signed_out": True}


@router.get("/auth/me")
def me(admin: Superadmin):
    account = admin.db.get(PlatformAdmin, admin.actor.admin_id)
    return {"id": account.id, "email": account.email, "full_name": account.full_name,
            "two_factor_enabled": account.totp_enabled}


@router.post("/auth/2fa/setup")
def two_factor_setup(admin: Superadmin):
    return mfa.begin_setup(admin.db.get(PlatformAdmin, admin.actor.admin_id), admin.request.app.state)


@router.post("/auth/2fa/enable")
def two_factor_enable(body: MfaCode, admin: Superadmin):
    throttle(admin.request, f"admin-mfa/{admin.actor.session_id}", 5)
    mfa.enable(admin.db.get(PlatformAdmin, admin.actor.admin_id), body.code, admin.request.app.state)
    return {"two_factor_enabled": True}


# --- Notifications ---

@router.get("/notifications")
def notifications(admin: Superadmin, unread: bool = False, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    query = sa.select(PlatformNotification).order_by(PlatformNotification.created_at.desc()).limit(limit)
    if unread:
        query = query.where(PlatformNotification.read_at.is_(None))
    unread_count = admin.db.scalar(sa.select(sa.func.count()).select_from(PlatformNotification)
                                   .where(PlatformNotification.read_at.is_(None)))
    return {"unread": unread_count, "items": [
        {"id": row.id, "kind": row.kind, "message": row.message, "partner_id": row.partner_id,
         "created_at": service.aware(row.created_at), "read_at": service.aware(row.read_at)}
        for row in admin.db.scalars(query)]}


@router.post("/notifications/{notification_id}/read")
def mark_read(notification_id: UUID, admin: Superadmin):
    row = admin.db.get(PlatformNotification, notification_id)
    if row is None:
        raise HTTPException(404, detail="Notification not found.")
    row.read_at = row.read_at or service.utcnow()
    return {"id": row.id, "read_at": service.aware(row.read_at)}


# --- Applications and partners ---

def paged(query, page: int, page_size: int):
    return query.limit(page_size).offset((page - 1) * page_size)


@router.get("/applications")
def applications(admin: Superadmin, status: Literal["PENDING", "APPROVED", "REJECTED"] | None = None,
                 page: Annotated[int, Query(ge=1, le=10_000)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 25):
    query = sa.select(PartnerApplication, Partner).join(Partner, Partner.id == PartnerApplication.partner_id)
    if status:
        query = query.where(PartnerApplication.status == status)
    total = admin.db.scalar(sa.select(sa.func.count()).select_from(query.subquery()))
    rows = admin.db.execute(paged(query.order_by(PartnerApplication.created_at.desc()), page, page_size)).all()
    return {"total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1),
            "items": [service.application_view(app) | {"partner": service.partner_view(partner)} for app, partner in rows]}


@router.post("/applications/{application_id}/approve")
def approve(application_id: UUID, body: ApplicationDecision, admin: Superadmin):
    """Approve: the partner becomes ACTIVE and gets an isolated sandbox environment with default quotas."""
    row = service.decide_application(admin.db, application_id, True, body.note, admin.request.app.state.settings,
                                     admin.actor.actor_id, admin.request)
    return service.application_view(row)


@router.post("/applications/{application_id}/reject")
def reject(application_id: UUID, body: ApplicationDecision, admin: Superadmin):
    row = service.decide_application(admin.db, application_id, False, body.note, admin.request.app.state.settings,
                                     admin.actor.actor_id, admin.request)
    return service.application_view(row)


@router.get("/partners")
def partners(admin: Superadmin, status: Literal["PENDING", "ACTIVE", "REJECTED", "SUSPENDED"] | None = None,
             search: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
             page: Annotated[int, Query(ge=1, le=10_000)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 25):
    query = sa.select(Partner)
    if status:
        query = query.where(Partner.status == status)
    if search:
        pattern = f"%{search.lower()}%"
        query = query.where(sa.or_(sa.func.lower(Partner.company_name).like(pattern),
                                   sa.func.lower(Partner.company_email).like(pattern)))
    total = admin.db.scalar(sa.select(sa.func.count()).select_from(query.subquery()))
    rows = admin.db.scalars(paged(query.order_by(Partner.created_at.desc()), page, page_size)).all()
    return {"total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1),
            "items": [service.partner_view(row) for row in rows]}


@router.get("/partners/{partner_id}")
def partner_detail(partner_id: UUID, admin: Superadmin):
    partner = admin.db.get(Partner, partner_id)
    if partner is None:
        raise HTTPException(404, detail="Partner not found.")
    members = admin.db.execute(sa.select(PartnerUser, PartnerUserRole.role_code).join(
        PartnerUserRole, PartnerUserRole.user_id == PartnerUser.id).where(PartnerUser.partner_id == partner_id)).all()
    application = admin.db.scalar(sa.select(PartnerApplication).where(PartnerApplication.partner_id == partner_id)
                                  .order_by(PartnerApplication.created_at.desc()))
    audits = admin.db.scalars(sa.select(PartnerAuditLog).where(PartnerAuditLog.partner_id == partner_id)
                              .order_by(PartnerAuditLog.created_at.desc()).limit(50)).all()
    return {"partner": service.partner_view(partner),
            "application": service.application_view(application) if application else None,
            "environments": [{"environment": row.environment, "status": row.status, "organization_id": row.organization_id}
                             for row in service.environments(admin.db, partner_id).values()],
            "members": [{"id": user.id, "email": user.email, "full_name": user.full_name, "role": role,
                         "status": user.status, "two_factor_enabled": user.totp_enabled} for user, role in members],
            "audit": [{"action": row.action, "actor": row.actor_id, "environment": row.environment,
                       "at": service.aware(row.created_at)} for row in audits]}


@router.post("/partners/{partner_id}/suspend")
def suspend(partner_id: UUID, body: ApplicationDecision, admin: Superadmin):
    """Suspends every environment tenant: the partner's API keys and portal sessions stop working."""
    return service.partner_view(service.set_partner_suspended(admin.db, partner_id, True, body.note,
                                                              admin.actor.actor_id, admin.request))


@router.post("/partners/{partner_id}/reactivate")
def reactivate(partner_id: UUID, body: ApplicationDecision, admin: Superadmin):
    return service.partner_view(service.set_partner_suspended(admin.db, partner_id, False, body.note,
                                                              admin.actor.actor_id, admin.request))


@router.get("/partners/{partner_id}/quotas")
def partner_quotas(partner_id: UUID, admin: Superadmin):
    if admin.db.get(Partner, partner_id) is None:
        raise HTTPException(404, detail="Partner not found.")
    result = {}
    for name in service.environments(admin.db, partner_id):
        report = insights.usage_report(admin.db, partner_id, name)
        result[name] = {"quota": report["quota"], "consumption": report["consumption"]}
    return {"environments": result}


@router.put("/partners/{partner_id}/quotas/{environment}")
def set_partner_quota(partner_id: UUID, environment: Literal["SANDBOX", "PRODUCTION"], body: QuotaUpdate, admin: Superadmin):
    """Change one environment's quota. Applies from the next API call and is recorded in the partner's audit log."""
    quota = insights.update_quota(admin.db, partner_id, environment, body.model_dump(), admin.actor.actor_id, admin.request)
    return {"environment": environment, "quota": insights.quota_view(quota)}
