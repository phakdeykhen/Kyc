"""Partner API keys: environment-specific, hashed, rotatable and audited.

Keys are ordinary `api_keys` rows in the environment's organization, so the existing
authentication, scopes, rate limits and CIDR allow-lists apply unchanged. The portal adds
the environment prefix (`kyc_test_` / `kyc_live_`), partner metadata, rotation and a
partner-visible audit trail. The secret is returned once, at creation or rotation, and is
never stored: list responses only carry the display prefix.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import ApiKey, Application
from kyc.db.partner_models import Partner, PartnerApiKey, PartnerApiKeyPermission, PartnerApiLog, PartnerNotification
from kyc.partners.context import enter_environment
from kyc.partners.dashboard import quota_for
from kyc.partners.service import audit, aware, environment_or_404
from kyc.services import tenancy
from kyc.tenancy.keys import ENVIRONMENT_KEY_PREFIX, SCOPES
from kyc.tenancy.network import networks_within, parse_networks

# Scopes a partner can grant. Key, application and face-identity administration stay with the platform.
PARTNER_SCOPES = ("sessions:write", "sessions:read", "results:checks", "results:identity", "webhooks:manage",
                  "usage:read", "data:erase", "recognition:write", "recognition:read")
DEFAULT_SCOPES = ("sessions:write", "sessions:read")
# Unmasked identity and erasure in production need an owner/admin (keys:manage_live), never a developer.
SENSITIVE_LIVE_SCOPES = frozenset({"results:identity", "data:erase"})


def scope_catalog() -> list[dict]:
    return [{"scope": scope, "description": SCOPES[scope], "default": scope in DEFAULT_SCOPES,
             "sensitive_in_production": scope in SENSITIVE_LIVE_SCOPES} for scope in PARTNER_SCOPES]


def key_view(meta: PartnerApiKey, key: ApiKey, application_name: str | None = None) -> dict:
    return {"id": meta.id, "environment": meta.environment, "name": meta.name, "key_prefix": key.key_prefix,
            "application_id": key.application_id, "application_name": application_name,
            "permissions": sorted(key.scopes), "status": tenancy.key_status(key),
            "created_at": aware(key.created_at), "expires_at": aware(key.expires_at),
            "last_used_at": aware(key.last_used_at), "revoked_at": aware(key.revoked_at),
            "rate_limit_per_minute": key.rate_limit_per_minute, "allowed_cidrs": list(key.allowed_cidrs or []),
            "created_by_user_id": meta.created_by_user_id, "rotated_from_id": meta.rotated_from_id,
            "rotated_at": aware(meta.rotated_at)}


def _require_manage(portal, environment: str) -> None:
    portal.require_active()
    portal.require("keys:manage_live" if environment == "PRODUCTION" else "keys:manage")


def list_keys(db: Session, partner_id: UUID, environment: str) -> list[dict]:
    rows = db.scalars(sa.select(PartnerApiKey).where(PartnerApiKey.partner_id == partner_id,
                                                     PartnerApiKey.environment == environment)
                      .order_by(PartnerApiKey.created_at.desc())).all()
    if not rows:
        return []
    env = environment_or_404(db, partner_id, environment)
    enter_environment(db, env.organization_id)
    keys = {row.id: row for row in db.scalars(sa.select(ApiKey).where(
        ApiKey.organization_id == env.organization_id, ApiKey.id.in_([row.api_key_id for row in rows])))}
    apps = {row.id: row.name for row in db.scalars(sa.select(Application).where(Application.organization_id == env.organization_id))}
    return [key_view(row, keys[row.api_key_id], apps.get(keys[row.api_key_id].application_id)) for row in rows if row.api_key_id in keys]


def _get(db: Session, partner_id: UUID, key_id: UUID) -> tuple[PartnerApiKey, ApiKey]:
    meta = db.scalar(sa.select(PartnerApiKey).where(PartnerApiKey.partner_id == partner_id, PartnerApiKey.id == key_id))
    if meta is None:
        raise HTTPException(404, detail="API key not found.")
    env = environment_or_404(db, partner_id, meta.environment)
    enter_environment(db, env.organization_id)
    key = db.scalar(sa.select(ApiKey).where(ApiKey.organization_id == env.organization_id, ApiKey.id == meta.api_key_id)
                    .with_for_update())
    if key is None:
        raise HTTPException(404, detail="API key not found.")
    return meta, key


def create(portal, environment: str, name: str, permissions: list[str], expires_in_days: int | None,
           allowed_cidrs: list[str] | None, rate_limit_per_minute: int | None, *, rotated_from: PartnerApiKey | None = None,
           application_id: UUID | None = None
           ) -> tuple[dict, str]:
    _require_manage(portal, environment)
    db, actor = portal.db, portal.actor
    unknown = set(permissions) - set(PARTNER_SCOPES)
    if unknown or not permissions:
        raise HTTPException(422, detail=f"permissions: choose from {', '.join(PARTNER_SCOPES)}.")
    if environment == "PRODUCTION" and set(permissions) & SENSITIVE_LIVE_SCOPES and "keys:manage_live" not in actor.permissions:
        raise HTTPException(403, detail="Only a partner owner or admin can grant identity or erasure access to a live key.")
    partner = db.get(Partner, actor.partner_id)
    env = environment_or_404(db, actor.partner_id, environment)
    quota = quota_for(db, actor.partner_id, environment)
    ceiling = quota.requests_per_minute if quota else 60
    rate = rate_limit_per_minute or ceiling
    if rate > ceiling:
        raise HTTPException(422, detail=f"rate_limit_per_minute: your {environment.lower()} limit is {ceiling} requests per minute.")
    company_networks = tuple((partner.security_settings or {}).get("ip_allowlist") or ())
    try:
        networks = parse_networks(list(company_networks) if allowed_cidrs is None else allowed_cidrs)
    except ValueError as error:
        raise HTTPException(422, detail=f"allowed_cidrs: {error}") from None
    if company_networks and (not networks or not networks_within(networks, company_networks)):
        raise HTTPException(422, detail="allowed_cidrs: keys must stay inside your company IP allow-list (Settings → Security).")
    enter_environment(db, env.organization_id)
    app_name = None
    if application_id is not None:
        app = db.scalar(sa.select(Application).where(Application.organization_id == env.organization_id, Application.id == application_id))
        if app is None:
            raise HTTPException(404, detail="Application not found in this environment.")
        app_name = app.name
    key, secret = tenancy.create_key(db, env.organization_id, name, permissions, actor.actor_id, portal.request_id,
                                     expires_in_days=expires_in_days, rate_limit_per_minute=rate, allowed_cidrs=networks,
                                     prefix=ENVIRONMENT_KEY_PREFIX[environment], application_id=application_id)
    meta = PartnerApiKey(partner_id=actor.partner_id, environment=environment, organization_id=env.organization_id,
                         api_key_id=key.id, name=name, created_by_user_id=actor.user_id,
                         rotated_from_id=rotated_from.id if rotated_from else None)
    db.add(meta)
    db.flush()
    db.add_all([PartnerApiKeyPermission(partner_id=actor.partner_id, partner_api_key_id=meta.id, permission=scope)
                for scope in sorted(set(permissions))])
    audit(db, actor.partner_id, "PARTNER_USER", actor.actor_id, "API_KEY_ROTATED" if rotated_from else "API_KEY_CREATED",
          request=portal.request, environment=environment, target_type="api_key", target_id=meta.id,
          key_prefix=key.key_prefix, permissions=sorted(set(permissions)), allowed_cidrs=networks or ["any"],
          expires_at=aware(key.expires_at).isoformat() if key.expires_at else "never")
    if environment == "PRODUCTION":
        db.add(PartnerNotification(
            partner_id=actor.partner_id, kind="CREDENTIAL_CHANGED", severity="INFO",
            title=f"Production API key {'rotated' if rotated_from else 'created'}",
            message=f"{actor.email} {'rotated' if rotated_from else 'created'} key '{name}' ({key.key_prefix}…).",
            link="/partner/api-keys",
        ))
    db.flush()
    return key_view(meta, key, app_name), secret


def revoke(portal, key_id: UUID) -> dict:
    meta, key = _get(portal.db, portal.actor.partner_id, key_id)
    _require_manage(portal, meta.environment)
    if key.revoked_at is None:
        tenancy.revoke_key(portal.db, meta.organization_id, key.id, portal.actor.actor_id, portal.request_id)
        audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "API_KEY_REVOKED",
              request=portal.request, environment=meta.environment, target_type="api_key", target_id=meta.id,
              key_prefix=key.key_prefix)
        portal.db.add(PartnerNotification(
            partner_id=portal.actor.partner_id, kind="CREDENTIAL_REVOKED", severity="WARNING",
            title="API key revoked",
            message=f"{portal.actor.email} revoked {meta.environment.lower()} key '{meta.name}' ({key.key_prefix}…).",
            link="/partner/api-keys",
        ))
    return key_view(meta, key)


def usage_history(portal, key_id: UUID) -> dict:
    portal.require("keys:read")
    meta, key = _get(portal.db, portal.actor.partner_id, key_id)
    logs = portal.db.scalars(sa.select(PartnerApiLog).where(
        PartnerApiLog.partner_id == portal.actor.partner_id,
        PartnerApiLog.environment == meta.environment,
        PartnerApiLog.api_key_prefix == key.key_prefix,
    ).order_by(PartnerApiLog.created_at.desc()).limit(50)).all()
    total = len(logs)
    errors = sum(1 for r in logs if r.status_code >= 400)
    return {
        "key": key_view(meta, key),
        "summary": {"recent_requests": total, "recent_errors": errors},
        "items": [
            {"id": str(r.id), "request_id": str(r.request_id), "method": r.method, "endpoint": r.endpoint,
             "status_code": r.status_code, "response_time_ms": r.response_time_ms, "error_code": r.error_code,
             "created_at": aware(r.created_at)}
            for r in logs
        ],
    }


def rotate(portal, key_id: UUID, grace_hours: int) -> tuple[dict, str, dict]:
    """New secret with the same name, permissions, networks and rate limit. The old key is revoked
    now, or expires after a grace period (at most 72 hours) so deployments can switch over."""
    meta, key = _get(portal.db, portal.actor.partner_id, key_id)
    _require_manage(portal, meta.environment)
    if tenancy.key_status(key) != "ACTIVE":
        raise HTTPException(409, detail="Only an active key can be rotated.")
    remaining_days = None
    if key.expires_at is not None:
        remaining = aware(key.expires_at) - datetime.now(timezone.utc)
        remaining_days = max(1, min(730, remaining.days or 1))
    created, secret = create(portal, meta.environment, meta.name, list(key.scopes), remaining_days,
                             list(key.allowed_cidrs or []), key.rate_limit_per_minute, rotated_from=meta,
                             application_id=key.application_id)
    meta.rotated_at = datetime.now(timezone.utc)
    enter_environment(portal.db, meta.organization_id)
    if grace_hours <= 0:
        tenancy.revoke_key(portal.db, meta.organization_id, key.id, portal.actor.actor_id, portal.request_id)
    else:
        grace_end = datetime.now(timezone.utc) + timedelta(hours=grace_hours)
        if key.expires_at is None or aware(key.expires_at) > grace_end:
            key.expires_at = grace_end
    portal.db.flush()
    return created, secret, key_view(meta, key)
