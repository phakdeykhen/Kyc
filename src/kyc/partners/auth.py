"""Portal authentication: cookie sessions for partner users and platform superadmins.

* The session token is an opaque 256-bit value in an HttpOnly, SameSite=Strict cookie
  (Secure in production). Only its SHA-256 is stored. Browser JavaScript never sees it.
* State-changing requests must carry `X-Portal-Request: 1`. A cross-site form or image
  cannot set a custom header, and the API sends no CORS grants, so this blocks CSRF in
  addition to SameSite. A foreign `Origin` is refused outright.
* Accounts with two-factor authentication get a session that can only complete the
  second factor until a valid TOTP code is presented.
* Partner users can only reach their own partner's rows: the route context is bound to
  the session's partner and PostgreSQL RLS (`app.partner_id`) enforces it again.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, Request, Response
import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.api.dependencies import refuse
from kyc.db.partner_models import Partner, PartnerUser, PartnerUserRole, PlatformAdmin, PortalSession
from kyc.partners.context import clear_platform, set_partner, set_platform
from kyc.partners.roles import permissions_for
from kyc.partners.security import SESSION_PREFIX, token_digest

PARTNER_COOKIE = "kyc_portal"
ADMIN_COOKIE = "kyc_admin"
CSRF_HEADER = "x-portal-request"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Reachable while a company-wide 2FA requirement is not yet met by this user.
TWO_FACTOR_SETUP_PATHS = ("/api/partner/auth/", "/api/partner/settings/2fa/", "/api/partner/settings")


def aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def check_csrf(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    if request.headers.get(CSRF_HEADER) != "1":
        raise refuse(request, 403, "PORTAL_CSRF", "Missing X-Portal-Request header.")
    origin = request.headers.get("origin")
    if origin and origin != "null":
        if (urlsplit(origin).netloc or "").lower() != (request.headers.get("host") or "").lower():
            raise refuse(request, 403, "PORTAL_CSRF", "Cross-origin portal requests are not allowed.")
    elif origin == "null":
        raise refuse(request, 403, "PORTAL_CSRF", "Cross-origin portal requests are not allowed.")


def set_session_cookie(response: Response, request: Request, name: str, token: str, max_age: int) -> None:
    response.set_cookie(name, token, max_age=max_age, httponly=True, samesite="strict", path="/api",
                        secure=bool(request.app.state.settings.portal_cookie_secure))


def clear_session_cookie(response: Response, request: Request, name: str) -> None:
    response.delete_cookie(name, path="/api", httponly=True, samesite="strict",
                           secure=bool(request.app.state.settings.portal_cookie_secure))


@dataclass(frozen=True)
class PartnerActor:
    partner_id: UUID
    user_id: UUID
    email: str
    full_name: str
    role: str
    permissions: frozenset[str]
    partner_status: str
    production_status: str
    session_id: UUID
    mfa_verified: bool

    @property
    def actor_id(self) -> str:
        return f"partner_user:{self.user_id}"


@dataclass
class PortalRequest:
    db: Session
    actor: PartnerActor
    request: Request

    def require(self, permission: str) -> None:
        if permission not in self.actor.permissions:
            raise refuse(self.request, 403, "PARTNER_PERMISSION_DENIED", "Your team role does not allow this.")

    def require_active(self) -> None:
        if self.actor.partner_status != "ACTIVE":
            raise refuse(self.request, 403, "PARTNER_NOT_ACTIVE",
                         "Your partner application must be approved before you can use this.")

    @property
    def request_id(self) -> UUID:
        return self.request.state.request_id


def _load_session(request: Request, db: Session, cookie: str, subject_type: str) -> PortalSession:
    token = request.cookies.get(cookie, "")
    if not token.startswith(SESSION_PREFIX) or len(token) > 200:
        raise refuse(request, 401, "PORTAL_SESSION_MISSING", "Sign in to continue.")
    row = db.scalar(sa.select(PortalSession).where(PortalSession.token_sha256 == token_digest(token),
                                                   PortalSession.subject_type == subject_type))
    now = datetime.now(timezone.utc)
    if row is None or row.revoked_at is not None or aware(row.expires_at) <= now:
        raise refuse(request, 401, "PORTAL_SESSION_INVALID", "Your session has ended. Sign in again.")
    if row.last_seen_at is None or (now - aware(row.last_seen_at)).total_seconds() > 60:
        row.last_seen_at = now
    return row


def _partner_request(request: Request, require_mfa: bool) -> Iterator[PortalRequest]:
    check_csrf(request)
    with request.app.state.session_factory() as db, db.begin():
        set_platform(db)
        session = _load_session(request, db, PARTNER_COOKIE, "PARTNER_USER")
        clear_platform(db)
        set_partner(db, session.partner_id)
        user = db.scalar(sa.select(PartnerUser).where(PartnerUser.partner_id == session.partner_id,
                                                      PartnerUser.id == session.subject_id))
        partner = db.get(Partner, session.partner_id)
        if user is None or partner is None or user.status != "ACTIVE":
            raise refuse(request, 401, "PORTAL_SESSION_INVALID", "Your session has ended. Sign in again.")
        if require_mfa and not session.mfa_verified:
            raise refuse(request, 401, "PORTAL_MFA_REQUIRED", "Enter your two-factor authentication code.")
        if (require_mfa and (partner.security_settings or {}).get("require_two_factor") and not user.totp_enabled
                and not request.url.path.startswith(TWO_FACTOR_SETUP_PATHS)):
            raise refuse(request, 403, "PORTAL_2FA_SETUP_REQUIRED",
                         "Your company requires two-factor authentication. Turn it on in Settings → Security.")
        if partner.status == "SUSPENDED":
            raise refuse(request, 403, "PARTNER_SUSPENDED", "This partner account is suspended. Contact support.")
        role = db.scalar(sa.select(PartnerUserRole.role_code).where(PartnerUserRole.partner_id == partner.id,
                                                                     PartnerUserRole.user_id == user.id)) or "VIEWER"
        actor = PartnerActor(partner.id, user.id, user.email, user.full_name, role, permissions_for(role), partner.status,
                             partner.production_status, session.id, session.mfa_verified)
        yield PortalRequest(db, actor, request)


def partner_request(request: Request) -> Iterator[PortalRequest]:
    yield from _partner_request(request, True)


def partner_request_pending_mfa(request: Request) -> Iterator[PortalRequest]:
    yield from _partner_request(request, False)


PartnerPortal = Annotated[PortalRequest, Depends(partner_request, scope="function")]
PartnerPortalPendingMfa = Annotated[PortalRequest, Depends(partner_request_pending_mfa, scope="function")]


@dataclass(frozen=True)
class AdminActor:
    admin_id: UUID
    email: str
    full_name: str
    session_id: UUID

    @property
    def actor_id(self) -> str:
        return f"platform_admin:{self.admin_id}"


@dataclass
class AdminRequest:
    db: Session
    actor: AdminActor
    request: Request

    @property
    def request_id(self) -> UUID:
        return self.request.state.request_id


def _admin_request(request: Request, require_mfa: bool) -> Iterator[AdminRequest]:
    check_csrf(request)
    with request.app.state.session_factory() as db, db.begin():
        set_platform(db)
        session = _load_session(request, db, ADMIN_COOKIE, "PLATFORM_ADMIN")
        admin = db.get(PlatformAdmin, session.subject_id)
        if admin is None or not admin.active:
            raise refuse(request, 401, "PORTAL_SESSION_INVALID", "Your session has ended. Sign in again.")
        if require_mfa and not session.mfa_verified:
            raise refuse(request, 401, "PORTAL_MFA_REQUIRED", "Enter your two-factor authentication code.")
        yield AdminRequest(db, AdminActor(admin.id, admin.email, admin.full_name, session.id), request)


def admin_request(request: Request) -> Iterator[AdminRequest]:
    yield from _admin_request(request, True)


def admin_request_pending_mfa(request: Request) -> Iterator[AdminRequest]:
    yield from _admin_request(request, False)


Superadmin = Annotated[AdminRequest, Depends(admin_request, scope="function")]
SuperadminPendingMfa = Annotated[AdminRequest, Depends(admin_request_pending_mfa, scope="function")]
