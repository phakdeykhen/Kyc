"""Partner portal API (`/api/partner/*`): registration, sign-in, profile, environments, dashboard, settings.

Every route except registration and sign-in needs a portal session cookie; mutations also
need `X-Portal-Request: 1`. A partner only ever sees rows of its own partner_id.
"""

import math
from urllib.parse import urlencode
from typing import Annotated, Literal

from datetime import datetime, timezone
from io import BytesIO

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import RedirectResponse
from PIL import Image, UnidentifiedImageError
import sqlalchemy as sa

from kyc.api.dependencies import refuse
from kyc.db.partner_models import Partner, PartnerApplication, PartnerUser, PortalSession
from kyc.partners import dashboard as dashboards
from kyc.partners import google, mfa, service
from kyc.partners.auth import (PARTNER_COOKIE, PartnerPortal, PartnerPortalPendingMfa, check_csrf, clear_session_cookie,
                               set_session_cookie)
from kyc.partners.roles import PERMISSIONS, ROLES
from kyc.partners.schemas import (BUSINESS_TYPES, VERIFICATION_SERVICES, Login, MfaCode, NotificationPreferences,
                                  PasswordChange, ProfileUpdate, Registration, SecuritySettings)
from kyc.partners.security import hash_password, password_problem, verify_password
from kyc.tenancy.network import parse_networks

router = APIRouter(prefix="/api/partner", tags=["partner portal"])
EnvironmentName = Literal["SANDBOX", "PRODUCTION"]


def throttle(request: Request, bucket: str, limit: int) -> None:
    wait = request.app.state.rate_limiter.hit(bucket, limit)
    if wait is not None:
        raise refuse(request, 429, "PORTAL_RATE_LIMITED", "Too many attempts. Wait a minute and try again.",
                     {"Retry-After": str(math.ceil(wait))})


def client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def me_view(portal) -> dict:
    actor = portal.actor
    user = portal.db.get(PartnerUser, actor.user_id)
    partner = portal.db.get(Partner, actor.partner_id)
    envs = service.environments(portal.db, actor.partner_id)
    return {"user": {"id": actor.user_id, "email": actor.email, "full_name": actor.full_name, "role": actor.role,
                     "role_name": ROLES[actor.role][0], "permissions": sorted(actor.permissions),
                     "two_factor_enabled": user.totp_enabled, "mfa_verified": actor.mfa_verified},
            "partner": service.partner_view(partner),
            "environments": {name: {"status": row.status, "organization_id": row.organization_id} for name, row in envs.items()}}


@router.get("/catalog")
def catalog():
    """Static choices for the registration and team forms."""
    return {"business_types": BUSINESS_TYPES, "verification_services": VERIFICATION_SERVICES,
            "roles": [{"code": code, "name": name, "description": text, "permissions": sorted(granted)}
                      for code, (name, text, granted) in ROLES.items()],
            "permissions": PERMISSIONS}


@router.post("/register", status_code=201)
def register(body: Registration, request: Request, response: Response):
    """Company registration. Creates a PENDING application, the owner account and a superadmin notification."""
    check_csrf(request)
    throttle(request, f"portal-register/{client(request)}", 10)
    settings = request.app.state.settings
    google_email = None
    if not body.password:
        ticket = google.read_signup_ticket(settings, request.cookies.get(google.SIGNUP_COOKIE))
        if ticket is None:
            raise HTTPException(422, detail="password: Choose a password, or sign up with Google again.")
        google_email = ticket.email
    with request.app.state.session_factory() as db, db.begin():
        partner, owner = service.register(db, body, settings, request, google_email=google_email)
        _, token = service.start_session(db, "PARTNER_USER", owner.id, partner.id, settings.portal_session_hours, True)
        result = {"partner": service.partner_view(partner), "application_status": "PENDING"}
    set_session_cookie(response, request, PARTNER_COOKIE, token, settings.portal_session_hours * 3600)
    if google_email:
        _clear_google_cookie(response, request, google.SIGNUP_COOKIE)
    return result


# --- Sign in / sign up with Google ---

def _google_cookie(response: Response, request: Request, name: str, value: str, max_age: int) -> None:
    # Lax, not Strict: the flow cookie must come back on Google's top-level redirect to the callback.
    response.set_cookie(name, value, max_age=max_age, httponly=True, samesite="lax", path="/api/partner",
                        secure=bool(request.app.state.settings.portal_cookie_secure))


def _clear_google_cookie(response: Response, request: Request, name: str) -> None:
    response.delete_cookie(name, path="/api/partner", httponly=True, samesite="lax",
                           secure=bool(request.app.state.settings.portal_cookie_secure))


@router.get("/auth/providers")
def auth_providers(request: Request):
    """Which extra sign-in methods this server offers."""
    return {"google": google.configured(request.app.state.settings)}


@router.get("/auth/google/start")
def google_start(request: Request, intent: Literal["signin", "signup"] = "signin"):
    """Send the browser to Google's account chooser."""
    throttle(request, f"portal-google/{client(request)}", 20)
    settings = request.app.state.settings
    if not google.configured(settings):
        raise HTTPException(404, detail="Google sign-in is not available.")
    url, flow = google.start(settings, intent)
    response = RedirectResponse(url, status_code=303)
    _google_cookie(response, request, google.FLOW_COOKIE, flow, google.FLOW_SECONDS)
    return response


@router.get("/auth/google/callback")
def google_callback(request: Request, code: str | None = Query(default=None, max_length=2048),
                    state: str | None = Query(default=None, max_length=200), error: str | None = Query(default=None, max_length=200)):
    """Google returns here. Existing partner users are signed in; new emails continue to registration."""
    throttle(request, f"portal-google/{client(request)}", 20)
    settings = request.app.state.settings
    cookie = request.cookies.get(google.FLOW_COOKIE)
    intent = "signin"

    def back(path: str, message: str) -> RedirectResponse:
        response = RedirectResponse(f"{path}?{urlencode({'google_error': message})}", status_code=303)
        _clear_google_cookie(response, request, google.FLOW_COOKIE)
        return response

    if not google.configured(settings):
        return back("/partner/login", "Google sign-in is not available.")
    try:
        flow = google.read_flow(cookie, state)
        intent = flow.get("intent", "signin")
        if error or not code:
            raise google.GoogleSignInError("Google sign-in was cancelled.")
        identity = google.exchange(settings, code, flow)
    except google.GoogleSignInError as failure:
        request.state.security_reason = "PORTAL_GOOGLE_FAILED"
        return back("/partner/register" if intent == "signup" else "/partner/login", str(failure))

    with request.app.state.session_factory() as db, db.begin():
        service.set_platform(db)
        user = db.scalar(sa.select(PartnerUser).where(PartnerUser.email == identity.email))
        if user is not None and user.status == "ACTIVE":
            _, _, token, mfa_required = service.partner_google_login(db, user, settings, request)
        elif user is not None:
            return back("/partner/login", "This account is not active. Ask your company's partner owner.")
        else:
            token = None
    if token is not None:
        response = RedirectResponse("/partner/login?step=mfa" if mfa_required else "/partner", status_code=303)
        set_session_cookie(response, request, PARTNER_COOKIE, token, settings.portal_session_hours * 3600)
    else:  # no account yet: carry the verified email into registration
        response = RedirectResponse("/partner/register?google=1", status_code=303)
        _google_cookie(response, request, google.SIGNUP_COOKIE, google.signup_ticket(settings, identity), google.SIGNUP_SECONDS)
    _clear_google_cookie(response, request, google.FLOW_COOKIE)
    return response


@router.get("/auth/google/signup")
def google_signup(request: Request):
    """The Google-verified name and email waiting to be registered, if any."""
    ticket = google.read_signup_ticket(request.app.state.settings, request.cookies.get(google.SIGNUP_COOKIE))
    if ticket is None:
        raise HTTPException(404, detail="No Google sign-up in progress.")
    return {"email": ticket.email, "name": ticket.name}


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    check_csrf(request)
    throttle(request, f"portal-login/{client(request)}", 20)
    throttle(request, f"portal-login-email/{body.email}", 10)
    settings = request.app.state.settings
    refusal = None
    with request.app.state.session_factory() as db, db.begin():
        try:
            user, partner, token, mfa_required = service.partner_login(db, body.email, body.password, settings, request)
        except service.LoginRefused as error:
            refusal = error
    if refusal is not None:
        raise HTTPException(refusal.status, detail=refusal.detail)
    set_session_cookie(response, request, PARTNER_COOKIE, token, settings.portal_session_hours * 3600)
    return {"mfa_required": mfa_required, "partner_status": partner.status}


@router.post("/auth/mfa")
def verify_mfa(body: MfaCode, portal: PartnerPortalPendingMfa):
    throttle(portal.request, f"portal-mfa/{portal.actor.session_id}", 5)
    user = portal.db.get(PartnerUser, portal.actor.user_id)
    if not user.totp_enabled:
        raise HTTPException(409, detail="Two-factor authentication is not on for this account.")
    session = portal.db.get(PortalSession, portal.actor.session_id)
    if not mfa.check_code(user, body.code, portal.request.app.state):
        portal.request.state.security_reason = "PORTAL_MFA_FAILED"
        raise HTTPException(401, detail="That code is not valid.")
    session.mfa_verified = True
    user.last_login_at = service.utcnow()
    return {"mfa_verified": True}


@router.post("/auth/logout")
def logout(portal: PartnerPortalPendingMfa, response: Response):
    service.end_session(portal.db, portal.actor.session_id)
    clear_session_cookie(response, portal.request, PARTNER_COOKIE)
    return {"signed_out": True}


@router.get("/auth/me")
def me(portal: PartnerPortal):
    return me_view(portal)


@router.get("/application")
def application_status(portal: PartnerPortal):
    """The registration application and its review status."""
    row = portal.db.scalar(sa.select(PartnerApplication).where(PartnerApplication.partner_id == portal.actor.partner_id)
                           .order_by(PartnerApplication.created_at.desc()))
    return service.application_view(row) | {"partner_status": portal.actor.partner_status}


@router.get("/profile")
def profile(portal: PartnerPortal):
    return service.partner_view(portal.db.get(Partner, portal.actor.partner_id))


@router.patch("/profile")
def update_profile(body: ProfileUpdate, portal: PartnerPortal):
    portal.require("settings:manage")
    partner = portal.db.get(Partner, portal.actor.partner_id)
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(partner, field, value)
    service.audit(portal.db, partner.id, "PARTNER_USER", portal.actor.actor_id, "PROFILE_UPDATED",
                  request=portal.request, target_type="partner", target_id=partner.id, fields=sorted(changes))
    return service.partner_view(partner)


LOGO_MAX_BYTES = 2 * 1024 * 1024
LOGO_SIDE = 256
LOGO_FORMATS = {"PNG", "JPEG", "WEBP", "GIF"}


def _logo_png(data: bytes) -> bytes:
    """Decode a raster image and re-encode it as a small PNG: no SVG, no metadata, no polyglot payloads."""
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format not in LOGO_FORMATS:
                raise HTTPException(422, detail="Upload a PNG, JPEG, WebP or GIF image.")
            if image.width * image.height > 25_000_000:
                raise HTTPException(422, detail="The image is too large.")
            image.load()
            image = image.convert("RGBA")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise HTTPException(422, detail="The file is not a readable image.") from None
    image.thumbnail((LOGO_SIDE, LOGO_SIDE), Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


@router.get("/profile/logo")
def profile_logo(portal: PartnerPortal):
    partner = portal.db.get(Partner, portal.actor.partner_id)
    if partner.logo_png is None:
        raise HTTPException(404, detail="No logo uploaded.")
    return Response(partner.logo_png, media_type="image/png")


@router.put("/profile/logo")
async def upload_profile_logo(file: Annotated[UploadFile, File()], portal: PartnerPortal):
    portal.require("settings:manage")
    data = await file.read(LOGO_MAX_BYTES + 1)
    if len(data) > LOGO_MAX_BYTES:
        raise HTTPException(413, detail="The logo must be 2 MB or smaller.")
    png = _logo_png(data)
    partner = portal.db.get(Partner, portal.actor.partner_id)
    partner.logo_png = png
    partner.logo_updated_at = datetime.now(timezone.utc)
    service.audit(portal.db, partner.id, "PARTNER_USER", portal.actor.actor_id, "PROFILE_LOGO_UPDATED",
                  request=portal.request, target_type="partner", target_id=partner.id)
    return service.partner_view(partner)


@router.delete("/profile/logo")
def delete_profile_logo(portal: PartnerPortal):
    portal.require("settings:manage")
    partner = portal.db.get(Partner, portal.actor.partner_id)
    partner.logo_png = None
    partner.logo_updated_at = None
    service.audit(portal.db, partner.id, "PARTNER_USER", portal.actor.actor_id, "PROFILE_LOGO_REMOVED",
                  request=portal.request, target_type="partner", target_id=partner.id)
    return service.partner_view(partner)


@router.get("/environments")
def list_environments(portal: PartnerPortal):
    portal.require("dashboard:read")
    envs = service.environments(portal.db, portal.actor.partner_id)
    partner = portal.db.get(Partner, portal.actor.partner_id)
    result = []
    for name in ("SANDBOX", "PRODUCTION"):
        row = envs.get(name)
        quota = dashboards.quota_for(portal.db, partner.id, name)
        result.append({
            "environment": name, "available": row is not None and row.status == "ACTIVE",
            "status": row.status if row else ("LOCKED" if name == "PRODUCTION" else "PENDING_APPROVAL"),
            "key_prefix": "kyc_test_" if name == "SANDBOX" else "kyc_live_",
            "api_base_url": portal.request.app.state.settings.integration_public_base_url + "/v1",
            "simulated": name == "SANDBOX",
            "production_status": partner.production_status if name == "PRODUCTION" else None,
            "quota": None if quota is None else {"monthly_quota": quota.monthly_quota, "daily_limit": quota.daily_limit,
                                                 "requests_per_minute": quota.requests_per_minute,
                                                 "allowed_services": quota.allowed_services},
        })
    return {"environments": result}


@router.get("/dashboard")
def dashboard(portal: PartnerPortal, environment: EnvironmentName = "SANDBOX"):
    portal.require("dashboard:read")
    return dashboards.dashboard(portal.db, portal.actor.partner_id, environment)


@router.get("/activity")
def activity(portal: PartnerPortal, environment: EnvironmentName = "SANDBOX",
             limit: Annotated[int, Query(ge=1, le=100)] = 50):
    portal.require("dashboard:read")
    return {"items": dashboards.recent_activity(portal.db, portal.actor.partner_id, environment, limit)}


# --- Settings: account security ---

@router.get("/settings")
def settings_view(portal: PartnerPortal):
    user = portal.db.get(PartnerUser, portal.actor.user_id)
    partner = portal.db.get(Partner, portal.actor.partner_id)
    return {"notification_preferences": NotificationPreferences(**(user.notification_preferences or {})).model_dump(),
            "security": SecuritySettings(**(partner.security_settings or {})).model_dump(),
            "two_factor_enabled": user.totp_enabled,
            "password_changed_at": service.aware(user.password_changed_at),
            "last_login_at": service.aware(user.last_login_at)}


@router.put("/settings/notifications")
def update_notifications(body: NotificationPreferences, portal: PartnerPortal):
    user = portal.db.get(PartnerUser, portal.actor.user_id)
    user.notification_preferences = body.model_dump()
    return body.model_dump()


@router.put("/settings/security")
def update_security(body: SecuritySettings, portal: PartnerPortal):
    """Company-wide security: require 2FA for members, the default IP allow-list for new keys, session length."""
    portal.require("settings:manage")
    try:
        networks = parse_networks(body.ip_allowlist)
    except ValueError as error:
        raise HTTPException(422, detail=str(error)) from None
    partner = portal.db.get(Partner, portal.actor.partner_id)
    if body.require_two_factor and not portal.db.get(PartnerUser, portal.actor.user_id).totp_enabled:
        raise HTTPException(409, detail="Turn on two-factor authentication for your own account first.")
    partner.security_settings = body.model_dump() | {"ip_allowlist": networks}
    service.audit(portal.db, partner.id, "PARTNER_USER", portal.actor.actor_id, "SECURITY_SETTINGS_UPDATED",
                  request=portal.request, target_type="partner", target_id=partner.id,
                  require_two_factor=body.require_two_factor, ip_allowlist=networks, session_hours=body.session_hours)
    return partner.security_settings


@router.post("/settings/password")
def change_password(body: PasswordChange, portal: PartnerPortal):
    throttle(portal.request, f"portal-password/{portal.actor.user_id}", 5)
    user = portal.db.get(PartnerUser, portal.actor.user_id)
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(422, detail="current_password: The current password is not correct.")
    problem = password_problem(body.new_password, user.email, user.full_name)
    if problem:
        raise HTTPException(422, detail=f"new_password: {problem}")
    if verify_password(body.new_password, user.password_hash):
        raise HTTPException(422, detail="new_password: Choose a password you have not used here.")
    user.password_hash = hash_password(body.new_password, portal.request.app.state.settings.portal_password_scrypt_n)
    user.password_changed_at = service.utcnow()
    revoked = service.revoke_user_sessions(portal.db, "PARTNER_USER", user.id, keep=portal.actor.session_id)
    service.audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "PASSWORD_CHANGED",
                  request=portal.request, target_type="user", target_id=user.id, other_sessions_ended=revoked)
    return {"changed": True, "other_sessions_ended": revoked}


@router.post("/settings/2fa/setup")
def two_factor_setup(portal: PartnerPortal):
    """Start TOTP enrollment. The secret is shown once; confirm with /settings/2fa/enable."""
    user = portal.db.get(PartnerUser, portal.actor.user_id)
    return mfa.begin_setup(user, portal.request.app.state)


@router.post("/settings/2fa/enable")
def two_factor_enable(body: MfaCode, portal: PartnerPortal):
    throttle(portal.request, f"portal-mfa/{portal.actor.session_id}", 5)
    user = portal.db.get(PartnerUser, portal.actor.user_id)
    mfa.enable(user, body.code, portal.request.app.state)
    service.audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "TWO_FACTOR_ENABLED",
                  request=portal.request, target_type="user", target_id=user.id)
    return {"two_factor_enabled": True}


class TwoFactorDisable(MfaCode):
    password: str


@router.post("/settings/2fa/disable")
def two_factor_disable(body: TwoFactorDisable, portal: PartnerPortal):
    throttle(portal.request, f"portal-mfa/{portal.actor.session_id}", 5)
    user = portal.db.get(PartnerUser, portal.actor.user_id)
    partner = portal.db.get(Partner, portal.actor.partner_id)
    if (partner.security_settings or {}).get("require_two_factor"):
        raise HTTPException(409, detail="Your company requires two-factor authentication.")
    mfa.disable(user, body.code, body.password, portal.request.app.state)
    service.audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "TWO_FACTOR_DISABLED",
                  request=portal.request, target_type="user", target_id=user.id)
    return {"two_factor_enabled": False}



@router.get("/documentation")
def documentation(portal: PartnerPortal):
    """Developer documentation for the endpoints this deployment serves to partner keys."""
    from kyc.partners.docs import documentation as build
    return build(portal.request.app, portal.request.app.state.settings)
