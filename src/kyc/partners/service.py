"""Partner accounts: registration, sign-in, superadmin review and environment provisioning."""

from datetime import datetime, timedelta, timezone
import ipaddress
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import Organization
from kyc.db.partner_models import (Partner, PartnerApplication, PartnerAuditLog, PartnerEnvironment, PartnerQuota,
                                   PartnerSubscription, PartnerUser, PartnerUserRole, PlatformAdmin, PlatformNotification,
                                   PortalSession)
from kyc.partners.context import enter_environment, set_partner, set_platform
from kyc.partners.schemas import VERIFICATION_SERVICES, Registration
from kyc.partners.security import (SESSION_PREFIX, burn_password_check, hash_password, new_token, password_problem,
                                   verify_password)

MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=15)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def client_prefix(request: Request | None) -> str | None:
    """The caller's network, not the full address: /24 for IPv4, /48 for IPv6."""
    host = request.client.host if request is not None and request.client else None
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return None
    return str(ipaddress.ip_network(f"{address}/{24 if address.version == 4 else 48}", strict=False))


def audit(db: Session, partner_id: UUID | None, actor_type: str, actor_id: str, action: str, *,
          request: Request | None = None, environment: str | None = None, target_type: str | None = None,
          target_id: object = None, **metadata) -> None:
    """Never pass secrets, passwords or identity data here: metadata is shown to the partner."""
    details = {key: (value if isinstance(value, (bool, int, float, list)) or value is None else str(value))
               for key, value in metadata.items()}
    network = client_prefix(request)
    if network:
        details["client_network"] = network
    db.add(PartnerAuditLog(partner_id=partner_id, actor_type=actor_type, actor_id=actor_id, action=action,
                           environment=environment, target_type=target_type,
                           target_id=str(target_id) if target_id is not None else None,
                           request_id=getattr(request.state, "request_id", None) if request is not None else None,
                           event_metadata=details))


def partner_view(partner: Partner) -> dict:
    return {"id": partner.id, "company_name": partner.company_name, "registration_number": partner.registration_number,
            "country": partner.country, "business_type": partner.business_type, "website": partner.website,
            "company_email": partner.company_email, "contact_name": partner.contact_name,
            "contact_phone": partner.contact_phone, "business_address": partner.business_address,
            "status": partner.status, "production_status": partner.production_status, "plan": partner.plan,
            "logo_url": (f"/api/partner/profile/logo?v={int(aware(partner.logo_updated_at).timestamp())}"
                         if partner.logo_updated_at else None),
            "created_at": aware(partner.created_at)}


def application_view(row: PartnerApplication) -> dict:
    return {"id": row.id, "partner_id": row.partner_id, "status": row.status, "use_case": row.use_case,
            "estimated_monthly_volume": row.estimated_monthly_volume, "requested_services": row.requested_services,
            "terms_version": row.terms_version, "submitted_at": aware(row.created_at),
            "reviewed_at": aware(row.reviewed_at), "decision_note": row.decision_note}


# --- Registration ---

def register(db: Session, body: Registration, settings, request: Request,
             google_email: str | None = None) -> tuple[Partner, PartnerUser]:
    """Create the application and its owner. With `google_email` (verified by Google) the owner has no password."""
    if google_email is None:
        problem = password_problem(body.password or "", body.owner_email, body.owner_name)
        if problem:
            raise HTTPException(422, detail=f"password: {problem}")
    elif google_email != body.owner_email.lower():
        raise HTTPException(422, detail="owner_email: Use the email of the Google account you signed up with.")
    set_platform(db)
    if db.scalar(sa.select(PartnerUser.id).where(PartnerUser.email == body.owner_email)) is not None or \
            db.scalar(sa.select(PlatformAdmin.id).where(PlatformAdmin.email == body.owner_email)) is not None:
        raise HTTPException(409, detail="An account with this email already exists. Sign in instead.")
    if db.scalar(sa.select(Partner.id).where(sa.or_(Partner.company_email == body.company_email, sa.and_(
            Partner.country == body.country, Partner.registration_number == body.registration_number)))) is not None:
        raise HTTPException(409, detail="This company is already registered. Ask your company's partner owner to invite you.")
    partner = Partner(id=uuid4(), company_name=body.company_name, registration_number=body.registration_number,
                      country=body.country, business_type=body.business_type, website=body.website,
                      company_email=body.company_email, contact_name=body.contact_name, contact_phone=body.contact_phone,
                      business_address=body.business_address, status="PENDING")
    set_partner(db, partner.id)
    db.add(partner)
    db.flush()
    now = utcnow()
    db.add(PartnerApplication(partner_id=partner.id, use_case=body.use_case,
                              estimated_monthly_volume=body.estimated_monthly_volume,
                              requested_services=body.requested_services, terms_version=settings.partner_terms_version,
                              terms_accepted_at=now, status="PENDING"))
    owner = PartnerUser(id=uuid4(), partner_id=partner.id, email=body.owner_email, full_name=body.owner_name,
                        password_hash=None if google_email else hash_password(body.password, settings.portal_password_scrypt_n),
                        status="ACTIVE",
                        password_changed_at=now, notification_preferences={})
    db.add(owner)
    db.flush()
    db.add(PartnerUserRole(partner_id=partner.id, user_id=owner.id, role_code="OWNER"))
    audit(db, partner.id, "PARTNER_USER", f"partner_user:{owner.id}", "PARTNER_REGISTERED", request=request,
          target_type="partner", target_id=partner.id, services=body.requested_services,
          sign_in_method="GOOGLE" if google_email else "PASSWORD")
    set_platform(db)
    db.add(PlatformNotification(partner_id=partner.id, kind="PARTNER_APPLICATION_SUBMITTED",
                                message=f"New partner application from {partner.company_name} ({partner.country})."))
    db.flush()
    return partner, owner


# --- Sign-in ---

def start_session(db: Session, subject_type: str, subject_id: UUID, partner_id: UUID | None, hours: int,
                   mfa_verified: bool) -> tuple[PortalSession, str]:
    token, digest = new_token(SESSION_PREFIX)
    row = PortalSession(subject_type=subject_type, subject_id=subject_id, partner_id=partner_id, token_sha256=digest,
                        mfa_verified=mfa_verified, expires_at=utcnow() + timedelta(hours=hours))
    db.add(row)
    db.flush()
    return row, token


class LoginRefused(Exception):
    """Raised after the failure counter is updated; the caller commits it, then answers with this."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _failed_sign_in(db: Session, account, action: str, request: Request) -> None:
    """Recorded for the superadmin's failed-login view (and the partner's own audit). Never the password or a typed email."""
    if isinstance(account, PlatformAdmin):
        audit(db, None, "PLATFORM_ADMIN", f"platform_admin:{account.id}", action, request=request, portal="ADMIN")
    elif account is not None:
        audit(db, account.partner_id, "PARTNER_USER", f"partner_user:{account.id}", action, request=request,
              target_type="user", target_id=account.id, portal="PARTNER")
    else:
        audit(db, None, "ANONYMOUS", "unknown_account", action, request=request, reason="UNKNOWN_OR_INACTIVE_ACCOUNT")


def _check_credentials(account, password: str, settings, request: Request, now: datetime, db: Session | None = None) -> None:
    locked = account is not None and account.locked_until is not None and aware(account.locked_until) > now
    if account is None or account.password_hash is None:
        burn_password_check(password, settings.portal_password_scrypt_n)
        request.state.security_reason = "PORTAL_LOGIN_FAILED"
        if db is not None:
            _failed_sign_in(db, None, "LOGIN_FAILED", request)
        raise LoginRefused(401, "Email or password is incorrect.")
    valid = verify_password(password, account.password_hash)
    if locked:
        request.state.security_reason = "PORTAL_ACCOUNT_LOCKED"
        if db is not None:
            _failed_sign_in(db, account, "LOGIN_FAILED", request)
        raise LoginRefused(423, "Too many failed attempts. Try again in 15 minutes.")
    if not valid:
        account.failed_logins = (account.failed_logins or 0) + 1
        action = "LOGIN_FAILED"
        if account.failed_logins >= MAX_FAILED_LOGINS:
            account.locked_until = now + LOCKOUT
            account.failed_logins = 0
            action = "ACCOUNT_LOCKED"
        request.state.security_reason = "PORTAL_LOGIN_FAILED"
        if db is not None:
            _failed_sign_in(db, account, action, request)
        raise LoginRefused(401, "Email or password is incorrect.")
    account.failed_logins = 0
    account.locked_until = None


def partner_login(db: Session, email: str, password: str, settings, request: Request) -> tuple[PartnerUser, Partner, str, bool]:
    set_platform(db)
    user = db.scalar(sa.select(PartnerUser).where(PartnerUser.email == email))
    now = utcnow()
    if user is not None and user.status != "ACTIVE":
        user = None
    _check_credentials(user, password, settings, request, now, db)
    return _open_partner_session(db, user, settings, request, now, "PASSWORD")


def partner_google_login(db: Session, user: PartnerUser, settings, request: Request) -> tuple[PartnerUser, Partner, str, bool]:
    """Sign in an active partner user whose email Google has verified. Two-factor still applies."""
    return _open_partner_session(db, user, settings, request, utcnow(), "GOOGLE")


def _open_partner_session(db: Session, user: PartnerUser, settings, request: Request, now: datetime,
                          method: str) -> tuple[PartnerUser, Partner, str, bool]:
    partner = db.get(Partner, user.partner_id)
    hours = min(settings.portal_session_hours, int((partner.security_settings or {}).get("session_hours", 72)))
    _, token = start_session(db, "PARTNER_USER", user.id, user.partner_id, hours, mfa_verified=not user.totp_enabled)
    if not user.totp_enabled:
        user.last_login_at = now
    set_partner(db, partner.id)
    audit(db, partner.id, "PARTNER_USER", f"partner_user:{user.id}", "SIGNED_IN", request=request,
          target_type="user", target_id=user.id, second_factor_pending=user.totp_enabled, method=method)
    return user, partner, token, user.totp_enabled


def admin_login(db: Session, email: str, password: str, settings, request: Request) -> tuple[PlatformAdmin, str, bool]:
    set_platform(db)
    admin = db.scalar(sa.select(PlatformAdmin).where(PlatformAdmin.email == email))
    if admin is not None and not admin.active:
        admin = None
    now = utcnow()
    _check_credentials(admin, password, settings, request, now, db)
    _, token = start_session(db, "PLATFORM_ADMIN", admin.id, None, settings.portal_session_hours,
                              mfa_verified=not admin.totp_enabled)
    if not admin.totp_enabled:
        admin.last_login_at = now
    audit(db, None, "PLATFORM_ADMIN", f"platform_admin:{admin.id}", "ADMIN_SIGNED_IN", request=request)
    return admin, token, admin.totp_enabled


def end_session(db: Session, session_id: UUID) -> None:
    row = db.get(PortalSession, session_id)
    if row is not None and row.revoked_at is None:
        row.revoked_at = utcnow()


def revoke_user_sessions(db: Session, subject_type: str, subject_id: UUID, keep: UUID | None = None) -> int:
    rows = db.scalars(sa.select(PortalSession).where(PortalSession.subject_type == subject_type,
                                                     PortalSession.subject_id == subject_id,
                                                     PortalSession.revoked_at.is_(None))).all()
    count = 0
    for row in rows:
        if row.id != keep:
            row.revoked_at = utcnow()
            count += 1
    return count


# --- Environments ---

def quota_defaults(settings, environment: str) -> dict:
    if environment == "SANDBOX":
        return {"monthly_quota": settings.sandbox_monthly_quota, "daily_limit": settings.sandbox_daily_limit,
                "requests_per_minute": settings.sandbox_requests_per_minute}
    return {"monthly_quota": settings.production_monthly_quota, "daily_limit": settings.production_daily_limit,
            "requests_per_minute": settings.production_requests_per_minute}


def provision_environment(db: Session, partner: Partner, environment: str, settings, services: list[str],
                          actor_type: str, actor_id: str, request: Request | None) -> PartnerEnvironment:
    """Create the isolated tenant for one partner environment (idempotent)."""
    existing = db.scalar(sa.select(PartnerEnvironment).where(PartnerEnvironment.partner_id == partner.id,
                                                             PartnerEnvironment.environment == environment))
    if existing is not None:
        if existing.status != "ACTIVE":
            existing.status = "ACTIVE"
            enter_environment(db, existing.organization_id)
            organization = db.get(Organization, existing.organization_id)
            organization.active = True
        return existing
    defaults = quota_defaults(settings, environment)
    organization_id = uuid4()
    enter_environment(db, organization_id)
    label = "Sandbox" if environment == "SANDBOX" else "Production"
    db.add(Organization(id=organization_id, name=f"{partner.company_name[:180]} · {label}", partner_id=partner.id,
                        environment=environment, daily_session_quota=defaults["daily_limit"],
                        # Sandbox data is synthetic: keep it briefly.
                        pii_retention_days=7 if environment == "SANDBOX" else 30))
    db.flush()
    row = PartnerEnvironment(partner_id=partner.id, environment=environment, organization_id=organization_id)
    db.add(row)
    if db.scalar(sa.select(PartnerQuota.id).where(PartnerQuota.partner_id == partner.id,
                                                  PartnerQuota.environment == environment)) is None:
        # Face recognition is available in every sandbox (mock identities only); production is enabled per partner.
        enabled = set(services) | ({"FACE_RECOGNITION"} if environment == "SANDBOX" else set())
        db.add(PartnerQuota(partner_id=partner.id, environment=environment, allowed_services=sorted(enabled),
                            updated_by=actor_id, **defaults))
    audit(db, partner.id, actor_type, actor_id, "ENVIRONMENT_PROVISIONED", request=request, environment=environment,
          target_type="environment", target_id=organization_id)
    db.flush()
    return row


def environments(db: Session, partner_id: UUID) -> dict[str, PartnerEnvironment]:
    return {row.environment: row for row in db.scalars(sa.select(PartnerEnvironment).where(
        PartnerEnvironment.partner_id == partner_id))}


def environment_or_404(db: Session, partner_id: UUID, environment: str) -> PartnerEnvironment:
    row = environments(db, partner_id).get(environment)
    if row is None:
        detail = ("Production access has not been approved yet. Submit a Go Live request."
                  if environment == "PRODUCTION" else "The sandbox is available once your application is approved.")
        raise HTTPException(409, detail=detail)
    if row.status != "ACTIVE":
        raise HTTPException(403, detail=f"The {environment.lower()} environment is suspended.")
    return row


# --- Superadmin review ---

def decide_application(db: Session, application_id: UUID, approve: bool, note: str, settings, admin_actor: str,
                       request: Request) -> PartnerApplication:
    set_platform(db)
    application = db.scalar(sa.select(PartnerApplication).where(PartnerApplication.id == application_id).with_for_update())
    if application is None:
        raise HTTPException(404, detail="Application not found.")
    if application.status != "PENDING":
        raise HTTPException(409, detail=f"This application was already {application.status.lower()}.")
    partner = db.get(Partner, application.partner_id)
    application.status = "APPROVED" if approve else "REJECTED"
    application.reviewed_by = admin_actor
    application.reviewed_at = utcnow()
    application.decision_note = note
    if approve:
        partner.status = "ACTIVE"
        provision_environment(db, partner, "SANDBOX", settings, application.requested_services or list(VERIFICATION_SERVICES),
                              "PLATFORM_ADMIN", admin_actor, request)
        if db.scalar(sa.select(PartnerSubscription.id).where(PartnerSubscription.partner_id == partner.id)) is None:
            db.add(PartnerSubscription(partner_id=partner.id, plan="FREE_SANDBOX", status="ACTIVE", updated_by=admin_actor))
    else:
        partner.status = "REJECTED"
    audit(db, partner.id, "PLATFORM_ADMIN", admin_actor, "APPLICATION_APPROVED" if approve else "APPLICATION_REJECTED",
          request=request, target_type="application", target_id=application.id)
    db.flush()
    return application


def set_partner_suspended(db: Session, partner_id: UUID, suspended: bool, note: str, admin_actor: str,
                          request: Request) -> Partner:
    """Suspension switches off every environment tenant, so API keys stop working immediately."""
    set_platform(db)
    partner = db.get(Partner, partner_id)
    if partner is None:
        raise HTTPException(404, detail="Partner not found.")
    if suspended and partner.status != "ACTIVE":
        raise HTTPException(409, detail="Only an active partner can be suspended.")
    if not suspended and partner.status != "SUSPENDED":
        raise HTTPException(409, detail="This partner is not suspended.")
    partner.status = "SUSPENDED" if suspended else "ACTIVE"
    for row in environments(db, partner.id).values():
        enter_environment(db, row.organization_id)
        db.get(Organization, row.organization_id).active = not suspended
    audit(db, partner.id, "PLATFORM_ADMIN", admin_actor, "PARTNER_SUSPENDED" if suspended else "PARTNER_REACTIVATED",
          request=request, target_type="partner", target_id=partner.id, note=note)
    if suspended:
        for user_id in db.scalars(sa.select(PartnerUser.id).where(PartnerUser.partner_id == partner.id)):
            revoke_user_sessions(db, "PARTNER_USER", user_id)
    db.flush()
    return partner
