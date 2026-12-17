"""Superadmin console (`/api/admin/console/*`): the cross-partner views behind the admin menu.

Everything here is read-only except revoking a key, which is recorded in the partner's audit log.
Tenant data (sessions, checks, keys, webhooks) is isolated per environment by row-level security, so
each environment is read inside its own tenant context and the results are merged here. Only metadata
and aggregates leave the tenant: never identity fields, images, templates or secrets.
"""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import math
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa

from kyc import __schema_revision__, __version__
from kyc.core.health import as_json as health_json, readiness
from kyc.db.models import (ApiKey, Application, DocumentCheck, DocumentField, FaceComparison, FraudSignal, KYCSession,
                           LivenessCheck, RiskAssessmentRecord, WebhookDelivery, WebhookEndpoint)
from kyc.db.partner_models import (Partner, PartnerApiKey, PartnerApiLog, PartnerApplication, PartnerAuditLog,
                                   PartnerEnvironment, PartnerInvoice, PartnerQuota, PartnerSubscription, PartnerUsage,
                                   PartnerUser, PartnerUserRole, PartnerWebhook, PlatformAdmin)
from kyc.documents.adapters import ADAPTERS
from kyc.documents.requirements import CAPTURE_REQUIREMENTS
from kyc.domain.enums import DocumentType
from kyc.partners import service
from kyc.partners.auth import Superadmin
from kyc.partners.context import enter_environment
from kyc.partners.roles import PERMISSIONS, ROLES
from kyc.services import tenancy
from kyc.tenancy.keys import SCOPES

router = APIRouter(prefix="/api/admin/console", tags=["partner administration"])

Environment = Literal["SANDBOX", "PRODUCTION"]
Page = Annotated[int, Query(ge=1, le=10_000)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Days = Annotated[int, Query(ge=1, le=365)]
WARN_RATIO = 0.8
TOTAL = "TOTAL"


# --- helpers ---

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _since(days: int) -> datetime:
    return _now() - timedelta(days=days)


def _paged(items: list, page: int, page_size: int, **extra) -> dict:
    total = len(items)
    start = (page - 1) * page_size
    return {"total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1),
            "items": items[start:start + page_size], **extra}


def _ref(partner: Partner | None) -> dict | None:
    return {"id": partner.id, "company_name": partner.company_name} if partner else None


def _tile(label: str, value, hint: str | None = None, tone: str | None = None) -> dict:
    return {"label": label, "value": value, "hint": hint, "tone": tone}


def _targets(db, environment: str | None = None, partner_id: UUID | None = None) -> list[tuple[PartnerEnvironment, Partner]]:
    query = sa.select(PartnerEnvironment, Partner).join(Partner, Partner.id == PartnerEnvironment.partner_id)
    if environment:
        query = query.where(PartnerEnvironment.environment == environment)
    if partner_id:
        query = query.where(PartnerEnvironment.partner_id == partner_id)
    return list(db.execute(query.order_by(Partner.company_name, PartnerEnvironment.environment)).all())


def _people(db) -> dict[str, str]:
    """actor_id → email, for platform admins and partner users."""
    names = {f"platform_admin:{row.id}": row.email for row in db.scalars(sa.select(PlatformAdmin))}
    names.update({f"partner_user:{row.id}": row.email for row in db.scalars(sa.select(PartnerUser))})
    return names


def _who(actor_id: str | None, people: dict[str, str]) -> str | None:
    if actor_id is None:
        return None
    if actor_id == "unknown_account":
        return "Unknown or inactive account"
    return people.get(actor_id, actor_id.split(":", 1)[0].replace("_", " ") if ":" in actor_id else actor_id)


def _ratio(used: int, limit: int | None) -> float | None:
    return round(used / limit, 4) if limit else None


def _pass_rate(counts: Counter) -> float | None:
    decided = counts.get("PASS", 0) + counts.get("FAIL", 0) + counts.get("REVIEW", 0)
    return round(counts.get("PASS", 0) / decided, 4) if decided else None


# --- Partner management ---

@router.get("/partner-status")
def partner_status(admin: Superadmin, page: Page = 1, page_size: PageSize = 50):
    """Suspensions and reactivations, newest first, with the note recorded at the time."""
    db = admin.db
    counts = dict(db.execute(sa.select(Partner.status, sa.func.count()).group_by(Partner.status)).all())
    partners = {row.id: row for row in db.scalars(sa.select(Partner))}
    people = _people(db)
    events = db.scalars(sa.select(PartnerAuditLog).where(PartnerAuditLog.action.in_(("PARTNER_SUSPENDED", "PARTNER_REACTIVATED")))
                        .order_by(PartnerAuditLog.created_at.desc()).limit(2000)).all()
    items = [{"id": row.id, "partner": _ref(partners.get(row.partner_id)), "action": row.action,
              "current_status": partners[row.partner_id].status if row.partner_id in partners else None,
              "note": (row.event_metadata or {}).get("note"), "by": _who(row.actor_id, people),
              "at": service.aware(row.created_at)} for row in events]
    suspended = [row for row in partners.values() if row.status == "SUSPENDED"]
    return _paged(items, page, page_size, summary=[
        _tile("Active", counts.get("ACTIVE", 0)), _tile("Suspended", counts.get("SUSPENDED", 0), tone="danger" if suspended else None),
        _tile("Pending", counts.get("PENDING", 0)), _tile("Rejected", counts.get("REJECTED", 0))])


@router.get("/kyb")
def kyb(admin: Superadmin, page: Page = 1, page_size: PageSize = 50):
    """Business details each partner registered with, and the registration decision."""
    db = admin.db
    latest = {}
    for row in db.scalars(sa.select(PartnerApplication).order_by(PartnerApplication.created_at)):
        latest[row.partner_id] = row
    people = _people(db)
    items = []
    for partner in db.scalars(sa.select(Partner).order_by(Partner.created_at.desc())):
        application = latest.get(partner.id)
        missing = [name for name, value in (("registration number", partner.registration_number), ("website", partner.website),
                                            ("business address", partner.business_address)) if not value]
        items.append({"id": partner.id, "partner": _ref(partner), "registration_number": partner.registration_number,
                      "country": partner.country, "business_type": partner.business_type, "website": partner.website,
                      "company_email": partner.company_email, "contact_name": partner.contact_name,
                      "status": partner.status, "review_status": application.status if application else None,
                      "reviewed_by": _who(application.reviewed_by, people) if application else None,
                      "reviewed_at": service.aware(application.reviewed_at) if application and application.reviewed_at else None,
                      "estimated_monthly_volume": application.estimated_monthly_volume if application else None,
                      "missing": missing})
    incomplete = sum(1 for item in items if item["missing"])
    return _paged(items, page, page_size, summary=[
        _tile("Partners", len(items)), _tile("Awaiting review", sum(1 for item in items if item["review_status"] == "PENDING")),
        _tile("Incomplete details", incomplete, "registration number, website or address missing", "warning" if incomplete else None)])


def _subscriptions(db) -> list[dict]:
    latest = {}
    for row in db.scalars(sa.select(PartnerSubscription).order_by(PartnerSubscription.created_at)):
        latest[row.partner_id] = row
    rows = []
    for partner in db.scalars(sa.select(Partner).where(Partner.status.in_(("ACTIVE", "SUSPENDED"))).order_by(Partner.company_name)):
        sub = latest.get(partner.id)
        rows.append({"id": partner.id, "partner": _ref(partner), "plan": sub.plan if sub else partner.plan,
                     "status": sub.status if sub else "NONE", "currency": sub.currency if sub else None,
                     "monthly_fee_cents": sub.monthly_fee_cents if sub else None,
                     "included_verifications": sub.included_verifications if sub else None,
                     "price_per_verification_cents": sub.price_per_verification_cents if sub else None,
                     "started_at": service.aware(sub.started_at) if sub and sub.started_at else None,
                     "production_status": partner.production_status})
    return rows


@router.get("/subscriptions")
def subscriptions(admin: Superadmin, page: Page = 1, page_size: PageSize = 50):
    rows = _subscriptions(admin.db)
    plans = Counter(row["plan"] for row in rows)
    return _paged(rows, page, page_size, summary=[_tile(service_label(plan), count) for plan, count in sorted(plans.items())]
                  or [_tile("Subscriptions", 0)])


def service_label(value: str) -> str:
    return value.replace("_", " ").title()


@router.get("/plans")
def plans(admin: Superadmin):
    """Plans in use, with the prices recorded on their subscriptions."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in _subscriptions(admin.db):
        groups[row["plan"]].append(row)
    items = []
    for plan in ("FREE_SANDBOX", "PAY_AS_YOU_GO", "MONTHLY", "ENTERPRISE"):
        rows = groups.get(plan, [])
        fees = sorted({row["monthly_fee_cents"] for row in rows if row["monthly_fee_cents"] is not None})
        prices = sorted({row["price_per_verification_cents"] for row in rows if row["price_per_verification_cents"] is not None})
        items.append({"id": plan, "plan": plan, "partners": len(rows),
                      "active": sum(1 for row in rows if row["status"] == "ACTIVE"),
                      "monthly_fee_cents": fees, "price_per_verification_cents": prices,
                      "currency": next((row["currency"] for row in rows if row["currency"]), None)})
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": len(items),
            "summary": [_tile("Partners on a plan", sum(item["partners"] for item in items))]}


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _usage_rows(db, environment: str | None) -> list[dict]:
    today = _now().date()
    query = sa.select(PartnerQuota, Partner).join(Partner, Partner.id == PartnerQuota.partner_id)
    if environment:
        query = query.where(PartnerQuota.environment == environment)
    month = defaultdict(int)
    for partner_id, env, used in db.execute(sa.select(PartnerUsage.partner_id, PartnerUsage.environment, sa.func.sum(PartnerUsage.requests))
                                            .where(PartnerUsage.metric == TOTAL, PartnerUsage.day >= _month_start(today))
                                            .group_by(PartnerUsage.partner_id, PartnerUsage.environment)):
        month[(partner_id, env)] = int(used or 0)
    day = defaultdict(int)
    for partner_id, env, used in db.execute(sa.select(PartnerUsage.partner_id, PartnerUsage.environment, PartnerUsage.requests)
                                            .where(PartnerUsage.metric == TOTAL, PartnerUsage.day == today)):
        day[(partner_id, env)] = int(used or 0)
    rows = []
    for quota, partner in db.execute(query):
        key = (partner.id, quota.environment)
        month_ratio, day_ratio = _ratio(month[key], quota.monthly_quota), _ratio(day[key], quota.daily_limit)
        worst = max(month_ratio or 0, day_ratio or 0)
        rows.append({"id": f"{partner.id}:{quota.environment}", "partner": _ref(partner), "partner_status": partner.status,
                     "environment": quota.environment, "month_used": month[key], "monthly_quota": quota.monthly_quota,
                     "month_ratio": month_ratio, "today_used": day[key], "daily_limit": quota.daily_limit, "day_ratio": day_ratio,
                     "requests_per_minute": quota.requests_per_minute, "allowed_services": quota.allowed_services or [],
                     "level": "LIMIT_REACHED" if worst >= 1 else "WARNING" if worst >= WARN_RATIO else "OK", "worst": worst})
    rows.sort(key=lambda row: (-row["worst"], row["partner"]["company_name"]))
    return rows


@router.get("/usage")
def usage(admin: Superadmin, environment: Environment | None = None, warnings_only: bool = False,
          page: Page = 1, page_size: PageSize = 50):
    """Each partner environment's use of its quota this month and today, closest to the limit first."""
    rows = _usage_rows(admin.db, environment)
    if warnings_only:
        rows = [row for row in rows if row["level"] != "OK"]
    every = _usage_rows(admin.db, environment) if warnings_only else rows
    return _paged(rows, page, page_size, summary=[
        _tile("Environments", len(every)),
        _tile("Over 80% of quota", sum(1 for row in every if row["level"] == "WARNING"), tone="warning"),
        _tile("Limit reached", sum(1 for row in every if row["level"] == "LIMIT_REACHED"), tone="danger"),
        _tile("Requests this month", sum(row["month_used"] for row in every))])


# --- Applications and credentials ---

@router.get("/applications")
def applications(admin: Superadmin, environment: Environment | None = None, page: Page = 1, page_size: PageSize = 50):
    """Every partner application with its owner, creator and credentials."""
    db = admin.db
    people = _people(db)
    owners = defaultdict(list)
    for user, partner_id in db.execute(sa.select(PartnerUser, PartnerUserRole.partner_id).join(
            PartnerUserRole, PartnerUserRole.user_id == PartnerUser.id).where(PartnerUserRole.role_code == "OWNER")):
        owners[partner_id].append(user.email)
    created = {row.target_id: row.actor_id for row in db.scalars(sa.select(PartnerAuditLog).where(
        PartnerAuditLog.action == "APPLICATION_CREATED"))}
    items = []
    for env, partner in _targets(db, environment):
        enter_environment(db, env.organization_id)
        credentials = dict(db.execute(sa.select(ApiKey.application_id, sa.func.count()).where(
            ApiKey.organization_id == env.organization_id, ApiKey.application_id.is_not(None), ApiKey.revoked_at.is_(None))
            .group_by(ApiKey.application_id)).all())
        for app in db.scalars(sa.select(Application).where(Application.organization_id == env.organization_id)):
            items.append({"id": app.id, "name": app.name, "partner": _ref(partner), "environment": env.environment,
                          "status": "ACTIVE" if app.active else "DISABLED", "workflows": sorted(app.workflows or {}),
                          "return_urls": len(app.return_urls or []), "credentials": credentials.get(app.id, 0),
                          "owners": owners.get(partner.id, []), "created_by": _who(created.get(str(app.id)), people),
                          "created_at": service.aware(app.created_at)})
    items.sort(key=lambda item: item["created_at"], reverse=True)
    return _paged(items, page, page_size, summary=[
        _tile("Applications", len(items)), _tile("Active", sum(1 for item in items if item["status"] == "ACTIVE")),
        _tile("Production", sum(1 for item in items if item["environment"] == "PRODUCTION"))])


def _key_rows(db, environment: str | None, kind: str) -> list[dict]:
    portal = {row.api_key_id: row for row in db.scalars(sa.select(PartnerApiKey))}
    people = _people(db)
    now = _now()
    items = []
    for env, partner in _targets(db, environment):
        enter_environment(db, env.organization_id)
        apps = {row.id: row.name for row in db.scalars(sa.select(Application).where(Application.organization_id == env.organization_id))}
        for key in db.scalars(sa.select(ApiKey).where(ApiKey.organization_id == env.organization_id)):
            source = "APPLICATION" if key.application_id else "PORTAL" if key.id in portal else "OTHER"
            if kind != "ALL" and source != kind:
                continue
            meta = portal.get(key.id)
            items.append({"id": key.id, "organization_id": env.organization_id, "partner": _ref(partner),
                          "environment": env.environment, "name": key.name, "key_prefix": key.key_prefix, "kind": source,
                          "application": apps.get(key.application_id), "scopes": sorted(key.scopes or []),
                          "status": tenancy.key_status(key, now), "rate_limit_per_minute": key.rate_limit_per_minute,
                          "allowed_cidrs": list(key.allowed_cidrs or []),
                          "created_by": _who(f"partner_user:{meta.created_by_user_id}" if meta and meta.created_by_user_id else key.created_by, people),
                          "created_at": service.aware(key.created_at),
                          "expires_at": service.aware(key.expires_at) if key.expires_at else None,
                          "last_used_at": service.aware(key.last_used_at) if key.last_used_at else None})
    items.sort(key=lambda item: item["created_at"], reverse=True)
    return items


@router.get("/keys")
def keys(admin: Superadmin, environment: Environment | None = None,
         kind: Literal["ALL", "PORTAL", "APPLICATION"] = "ALL", status: Literal["ACTIVE", "REVOKED", "EXPIRED"] | None = None,
         page: Page = 1, page_size: PageSize = 50):
    """Every API key and application credential (prefixes only; secrets are never stored)."""
    rows = _key_rows(admin.db, environment, kind)
    counts = Counter(row["status"] for row in rows)
    if status:
        rows = [row for row in rows if row["status"] == status]
    return _paged(rows, page, page_size, summary=[
        _tile("Active", counts.get("ACTIVE", 0)), _tile("Revoked", counts.get("REVOKED", 0)),
        _tile("Expired", counts.get("EXPIRED", 0)),
        _tile("Never used", sum(1 for row in rows if row["status"] == "ACTIVE" and not row["last_used_at"]))])


class RevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    note: str = Field(min_length=3, max_length=500)


@router.post("/keys/{key_id}/revoke")
def revoke_key(key_id: UUID, body: RevokeRequest, admin: Superadmin):
    """Revoke a partner key or credential at once (for example after a leak). Recorded in the partner's audit log."""
    db = admin.db
    env = db.scalar(sa.select(PartnerEnvironment).where(PartnerEnvironment.organization_id == body.organization_id))
    if env is None:
        raise HTTPException(404, detail="API key not found.")
    enter_environment(db, env.organization_id)
    key = tenancy.revoke_key(db, env.organization_id, key_id, admin.actor.actor_id, admin.request_id)
    service.audit(db, env.partner_id, "PLATFORM_ADMIN", admin.actor.actor_id, "API_KEY_REVOKED_BY_ADMIN", request=admin.request,
                  environment=env.environment, target_type="api_key", target_id=key.id, key_prefix=key.key_prefix, note=body.note)
    return {"id": key.id, "status": tenancy.key_status(key)}


@router.get("/permissions")
def permissions(admin: Superadmin, environment: Environment | None = None):
    """What each partner environment may call: enabled verification services and the scopes its active keys hold."""
    db = admin.db
    quotas = {(row.partner_id, row.environment): row for row in db.scalars(sa.select(PartnerQuota))}
    items = []
    for env, partner in _targets(db, environment):
        enter_environment(db, env.organization_id)
        held = Counter()
        active = 0
        for key in db.scalars(sa.select(ApiKey).where(ApiKey.organization_id == env.organization_id, ApiKey.revoked_at.is_(None))):
            if tenancy.key_status(key) != "ACTIVE":
                continue
            active += 1
            held.update(key.scopes or [])
        quota = quotas.get((partner.id, env.environment))
        items.append({"id": f"{partner.id}:{env.environment}", "partner": _ref(partner), "environment": env.environment,
                      "allowed_services": (quota.allowed_services or []) if quota else [], "active_keys": active,
                      "scopes": [{"scope": scope, "keys": count} for scope, count in sorted(held.items())],
                      "identity_access": held.get("results:identity", 0), "erasure_access": held.get("data:erase", 0)})
    return _paged(items, 1, max(len(items), 1), summary=[
        _tile("Environments", len(items)),
        _tile("Keys with identity access", sum(item["identity_access"] for item in items)),
        _tile("Keys with erasure access", sum(item["erasure_access"] for item in items))])


@router.get("/scopes")
def scopes(admin: Superadmin):
    """The API scopes on offer and how many active keys hold each."""
    held = Counter()
    for row in _key_rows(admin.db, None, "ALL"):
        if row["status"] == "ACTIVE":
            held.update(row["scopes"])
    items = [{"id": scope, "scope": scope, "description": text, "active_keys": held.get(scope, 0),
              "partner_grantable": scope in ("sessions:write", "sessions:read", "results:checks", "results:identity",
                                             "webhooks:manage", "usage:read", "data:erase")}
             for scope, text in sorted(SCOPES.items())]
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": len(items),
            "summary": [_tile("Scopes", len(items)), _tile("Held by active keys", sum(1 for item in items if item["active_keys"]))]}


@router.get("/rate-limits")
def rate_limits(admin: Superadmin, environment: Environment | None = None):
    """Per-minute, daily and monthly limits of every partner environment, against the platform defaults."""
    settings = admin.request.app.state.settings
    defaults = {"SANDBOX": (settings.sandbox_requests_per_minute, settings.sandbox_daily_limit, settings.sandbox_monthly_quota),
                "PRODUCTION": (settings.production_requests_per_minute, settings.production_daily_limit, settings.production_monthly_quota)}
    rows = _usage_rows(admin.db, environment)
    for row in rows:
        rpm, daily, monthly = defaults[row["environment"]]
        row["custom"] = (row["requests_per_minute"], row["daily_limit"], row["monthly_quota"]) != (rpm, daily, monthly)
        row["defaults"] = {"requests_per_minute": rpm, "daily_limit": daily, "monthly_quota": monthly}
    return _paged(rows, 1, max(len(rows), 1), summary=[
        _tile("Sandbox default", f"{defaults['SANDBOX'][0]}/min", f"{defaults['SANDBOX'][1]:,}/day · {defaults['SANDBOX'][2]:,}/month"),
        _tile("Production default", f"{defaults['PRODUCTION'][0]}/min",
              f"{defaults['PRODUCTION'][1]:,}/day · {defaults['PRODUCTION'][2]:,}/month"),
        _tile("Custom limits", sum(1 for row in rows if row["custom"])),
        _tile("Platform API ceiling", f"{settings.api_rate_limit_per_minute}/min", "per API key")])


# --- KYC analytics (aggregates only) ---

def _aggregate(admin, environment: str | None, days: int, query_for):
    """Run `query_for(organization_id, since)` in every environment and yield the rows."""
    since = _since(days)
    for env, partner in _targets(admin.db, environment):
        enter_environment(admin.db, env.organization_id)
        for row in admin.db.execute(query_for(env.organization_id, since)).all():
            yield env, partner, row


@router.get("/kyc/documents")
def kyc_documents(admin: Superadmin, environment: Environment | None = None, days: Days = 30):
    """Document check outcomes by check, across every partner."""
    table: dict[str, Counter] = defaultdict(Counter)
    for _, _, (check, result, count) in _aggregate(admin, environment, days, lambda org, since: sa.select(
            DocumentCheck.check_type, DocumentCheck.result, sa.func.count()).where(
            DocumentCheck.organization_id == org, DocumentCheck.created_at >= since).group_by(DocumentCheck.check_type, DocumentCheck.result)):
        table[str(check)][str(result)] += count
    types = Counter()
    for _, _, (kind, count) in _aggregate(admin, environment, days, lambda org, since: sa.select(
            KYCSession.expected_document_type, sa.func.count()).where(
            KYCSession.organization_id == org, KYCSession.created_at >= since).group_by(KYCSession.expected_document_type)):
        types[str(kind)] += count
    items = [{"id": check, "check": check, "total": sum(counts.values()), "pass": counts.get("PASS", 0),
              "review": counts.get("REVIEW", 0), "fail": counts.get("FAIL", 0),
              "other": sum(value for key, value in counts.items() if key not in ("PASS", "REVIEW", "FAIL")),
              "pass_rate": _pass_rate(counts)} for check, counts in table.items()]
    items.sort(key=lambda item: (item["pass_rate"] if item["pass_rate"] is not None else 2, item["check"]))
    every = sum((counts for counts in table.values()), Counter())
    return _paged(items, 1, max(len(items), 1), window_days=days, summary=[
        _tile("Document checks", sum(every.values()), f"last {days} days"), _tile("Pass rate", _fmt_rate(_pass_rate(every))),
        _tile("Failed checks", every.get("FAIL", 0), tone="danger" if every.get("FAIL") else None),
        _tile("Sessions by document", ", ".join(f"{service_label(kind)} {count}" for kind, count in types.most_common(3)) or "—")])


def _fmt_rate(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


@router.get("/kyc/face")
def kyc_face(admin: Superadmin, environment: Environment | None = None, days: Days = 30):
    """Face match results and how the similarity scores are spread, against the thresholds in force."""
    settings = admin.request.app.state.settings
    results, scores = Counter(), []
    for _, _, (result, score) in _aggregate(admin, environment, days, lambda org, since: sa.select(
            FaceComparison.result, FaceComparison.comparison_score).where(
            FaceComparison.organization_id == org, FaceComparison.created_at >= since).limit(50_000)):
        results[str(result)] += 1
        if score is not None:
            scores.append(float(score))
    edges = [round(-0.2 + 0.1 * step, 1) for step in range(13)]  # -0.2 … 1.0
    items = []
    for low, high in zip(edges, edges[1:]):
        count = sum(1 for value in scores if low <= value < high or (high == edges[-1] and value >= high))
        passing, failing = settings.face_match_pass_threshold, settings.face_match_fail_threshold
        if low >= passing:
            band = "PASS"
        elif high <= failing:
            band = "FAIL"
        elif low >= failing and high <= passing:
            band = "REVIEW"
        else:
            band = "REVIEW_OR_PASS" if high > passing else "FAIL_OR_REVIEW"
        items.append({"id": f"{low}", "range": f"{low:.1f} – {high:.1f}", "count": count, "band": band})
    below = sum(1 for value in scores if value < edges[0])
    if below:
        items.insert(0, {"id": "low", "range": f"below {edges[0]:.1f}", "count": below, "band": "FAIL"})
    if not scores:
        items = []  # an empty histogram is noise: the page shows its empty state
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": len(items), "window_days": days,
            "summary": [_tile("Face comparisons", sum(results.values()), f"last {days} days"),
                        _tile("Pass rate", _fmt_rate(_pass_rate(results))),
                        _tile("Average score", f"{sum(scores) / len(scores):.3f}" if scores else "—"),
                        _tile("Thresholds", f"pass ≥ {settings.face_match_pass_threshold:.3f}",
                              f"fail < {settings.face_match_fail_threshold:.3f} · "
                              f"{'calibrated' if settings.face_match_calibrated else 'not calibrated: matches go to review'}",
                              None if settings.face_match_calibrated else "warning")]}


@router.get("/kyc/liveness")
def kyc_liveness(admin: Superadmin, environment: Environment | None = None, days: Days = 30):
    """Liveness results by method, and the attack types detected."""
    table: dict[tuple[str, str], Counter] = defaultdict(Counter)
    attacks = Counter()
    for _, _, (method, result, attack, count) in _aggregate(admin, environment, days, lambda org, since: sa.select(
            LivenessCheck.method, LivenessCheck.result, LivenessCheck.attack_type, sa.func.count()).where(
            LivenessCheck.organization_id == org, LivenessCheck.created_at >= since).group_by(
            LivenessCheck.method, LivenessCheck.result, LivenessCheck.attack_type)):
        table[(str(method), str(result))][str(attack) if attack else ""] += count
        if attack:
            attacks[str(attack)] += count
    items = [{"id": f"{method}:{result}", "method": method, "result": result, "count": sum(counts.values()),
              "attacks": sum(value for key, value in counts.items() if key)} for (method, result), counts in table.items()]
    items.sort(key=lambda item: -item["count"])
    results = Counter()
    for item in items:
        results[item["result"]] += item["count"]
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1), "window_days": days,
            "summary": [_tile("Liveness checks", sum(results.values()), f"last {days} days"),
                        _tile("Pass rate", _fmt_rate(_pass_rate(results))),
                        _tile("Spoof attempts", sum(attacks.values()), ", ".join(f"{service_label(k)} {v}" for k, v in attacks.most_common(3)) or None,
                              "danger" if attacks else None),
                        _tile("Validated", "yes" if admin.request.app.state.settings.liveness_calibrated else "no",
                              None if admin.request.app.state.settings.liveness_calibrated else "unvalidated liveness never passes automatically")]}


@router.get("/kyc/ocr")
def kyc_ocr(admin: Superadmin, environment: Environment | None = None, days: Days = 30):
    """OCR field confidence by field (values themselves are encrypted and never read here)."""
    fields: dict[str, dict] = defaultdict(lambda: {"count": 0, "confidence_sum": 0.0, "scored": 0, "low": 0})
    for _, _, (name, count, total, scored, low) in _aggregate(admin, environment, days, lambda org, since: sa.select(
            DocumentField.field_name, sa.func.count(), sa.func.sum(DocumentField.confidence), sa.func.count(DocumentField.confidence),
            sa.func.sum(sa.case((DocumentField.confidence < 0.6, 1), else_=0))).where(
            DocumentField.organization_id == org, DocumentField.created_at >= since).group_by(DocumentField.field_name)):
        row = fields[str(name)]
        row["count"] += count
        row["confidence_sum"] += float(total or 0)
        row["scored"] += int(scored or 0)
        row["low"] += int(low or 0)
    items = [{"id": name, "field": name, "count": row["count"],
              "average_confidence": round(row["confidence_sum"] / row["scored"], 4) if row["scored"] else None,
              "low_confidence": row["low"], "low_ratio": _ratio(row["low"], row["scored"])} for name, row in fields.items()]
    items.sort(key=lambda item: (-(item["low_ratio"] or 0), item["field"]))
    scored = sum(row["scored"] for row in fields.values())
    average = sum(row["confidence_sum"] for row in fields.values()) / scored if scored else None
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1), "window_days": days,
            "summary": [_tile("Fields read", sum(item["count"] for item in items), f"last {days} days"),
                        _tile("Average confidence", _fmt_rate(average)),
                        _tile("Low confidence (< 60%)", sum(item["low_confidence"] for item in items),
                              tone="warning" if any(item["low_confidence"] for item in items) else None),
                        _tile("OCR languages", admin.request.app.state.settings.ocr_languages)]}


@router.get("/kyc/failures")
def kyc_failures(admin: Superadmin, environment: Environment | None = None, days: Days = 30):
    """Why verifications did not pass: decision reason codes and fraud signals, ranked by volume."""
    reasons, decisions, signals = Counter(), Counter(), Counter()
    for _, _, (decision, codes) in _aggregate(admin, environment, days, lambda org, since: sa.select(
            RiskAssessmentRecord.decision, RiskAssessmentRecord.reason_codes).where(
            RiskAssessmentRecord.organization_id == org, RiskAssessmentRecord.created_at >= since).limit(50_000)):
        decisions[str(decision)] += 1
        if str(decision) != "PASS":
            reasons.update(codes or [])
    for _, _, (signal, severity, count) in _aggregate(admin, environment, days, lambda org, since: sa.select(
            FraudSignal.signal, FraudSignal.severity, sa.func.count()).where(
            FraudSignal.organization_id == org, FraudSignal.created_at >= since).group_by(FraudSignal.signal, FraudSignal.severity)):
        signals[(str(signal), str(severity))] += count
    failed = decisions.get("FAIL", 0) + decisions.get("REVIEW", 0)
    items = [{"id": f"reason:{code}", "code": code, "source": "DECISION", "severity": None, "count": count,
              "share": _ratio(count, failed)} for code, count in reasons.items()]
    items += [{"id": f"signal:{code}:{severity}", "code": code, "source": "FRAUD_SIGNAL", "severity": severity, "count": count,
               "share": None} for (code, severity), count in signals.items()]
    items.sort(key=lambda item: -item["count"])
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1), "window_days": days,
            "summary": [_tile("Decisions", sum(decisions.values()), f"last {days} days"),
                        _tile("Rejected", decisions.get("FAIL", 0), tone="danger" if decisions.get("FAIL") else None),
                        _tile("Sent to review", decisions.get("REVIEW", 0)),
                        _tile("Fraud signals", sum(signals.values()))]}


# --- API & developers ---

VERSION = re.compile(r"^/(v\d+)/")


@router.get("/api-versions")
def api_versions(admin: Superadmin, days: Days = 30):
    """API versions partners call, from the request log."""
    db = admin.db
    stats: dict[str, dict] = defaultdict(lambda: {"requests": 0, "partners": set(), "last": None})
    for endpoint, partner_id, count, last in db.execute(sa.select(PartnerApiLog.endpoint, PartnerApiLog.partner_id, sa.func.count(),
                                                                  sa.func.max(PartnerApiLog.created_at)).where(
            PartnerApiLog.created_at >= _since(days)).group_by(PartnerApiLog.endpoint, PartnerApiLog.partner_id)):
        match = VERSION.match(endpoint or "")
        version = match.group(1) if match else "unversioned"
        row = stats[version]
        row["requests"] += count
        row["partners"].add(partner_id)
        row["last"] = max(filter(None, (row["last"], service.aware(last))), default=None)
    items = [{"id": version, "version": version, "status": "CURRENT" if version == "v1" else "OTHER", "requests": row["requests"],
              "partners": len(row["partners"]), "last_seen": row["last"]} for version, row in sorted(stats.items())]
    if not any(item["version"] == "v1" for item in items):
        items.insert(0, {"id": "v1", "version": "v1", "status": "CURRENT", "requests": 0, "partners": 0, "last_seen": None})
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": len(items), "window_days": days,
            "summary": [_tile("Current API", "v1", "no deprecated versions"), _tile("Server build", __version__),
                        _tile("Database schema", __schema_revision__)]}


@router.get("/api-usage")
def api_usage(admin: Superadmin, environment: Environment | None = None, days: Annotated[int, Query(ge=1, le=92)] = 14):
    """Daily request volume, error rate and latency across every partner."""
    db = admin.db
    day = sa.func.date(PartnerApiLog.created_at)
    query = sa.select(day, sa.func.count(), sa.func.sum(sa.case((PartnerApiLog.status_code >= 400, 1), else_=0)),
                      sa.func.sum(sa.case((PartnerApiLog.status_code >= 500, 1), else_=0)),
                      sa.func.avg(PartnerApiLog.response_time_ms), sa.func.max(PartnerApiLog.response_time_ms)).where(
        PartnerApiLog.created_at >= _since(days))
    if environment:
        query = query.where(PartnerApiLog.environment == environment)
    items = []
    for when, count, errors, server, average, slowest in db.execute(query.group_by(day).order_by(day.desc())):
        items.append({"id": str(when), "day": str(when), "requests": count, "errors": int(errors or 0),
                      "server_errors": int(server or 0), "error_rate": _ratio(int(errors or 0), count),
                      "average_ms": round(float(average or 0)), "slowest_ms": int(slowest or 0)})
    endpoints = db.execute(sa.select(PartnerApiLog.endpoint, sa.func.count()).where(PartnerApiLog.created_at >= _since(days))
                           .group_by(PartnerApiLog.endpoint).order_by(sa.func.count().desc()).limit(3)).all()
    total, errors = sum(item["requests"] for item in items), sum(item["errors"] for item in items)
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1), "window_days": days,
            "summary": [_tile("Requests", total, f"last {days} days"), _tile("Error rate", _fmt_rate(_ratio(errors, total))),
                        _tile("Server errors", sum(item["server_errors"] for item in items),
                              tone="danger" if any(item["server_errors"] for item in items) else None),
                        _tile("Busiest endpoint", endpoints[0][0] if endpoints else "—",
                              f"{endpoints[0][1]:,} requests" if endpoints else None)]}


@router.get("/webhooks")
def webhooks(admin: Superadmin, environment: Environment | None = None, failing_only: bool = False,
             page: Page = 1, page_size: PageSize = 50):
    """Partner webhook endpoints and their delivery health over the last 7 days."""
    db = admin.db
    portal = {(row.organization_id, row.endpoint_id): row for row in db.scalars(sa.select(PartnerWebhook).where(PartnerWebhook.deleted_at.is_(None)))}
    since = _since(7)
    items = []
    for env, partner in _targets(db, environment):
        enter_environment(db, env.organization_id)
        deliveries = defaultdict(Counter)
        for endpoint_id, status, count in db.execute(sa.select(WebhookDelivery.endpoint_id, WebhookDelivery.status, sa.func.count()).where(
                WebhookDelivery.organization_id == env.organization_id, WebhookDelivery.created_at >= since)
                .group_by(WebhookDelivery.endpoint_id, WebhookDelivery.status)):
            deliveries[endpoint_id][str(status)] += count
        for endpoint in db.scalars(sa.select(WebhookEndpoint).where(WebhookEndpoint.organization_id == env.organization_id)):
            meta = portal.get((env.organization_id, endpoint.id))
            counts = deliveries.get(endpoint.id, Counter())
            failed = sum(value for key, value in counts.items() if key not in ("DELIVERED", "PENDING", "SUCCEEDED"))
            item = {"id": endpoint.id, "partner": _ref(partner), "environment": env.environment,
                    "name": meta.name if meta else endpoint.description, "url": endpoint.url,
                    "status": "ACTIVE" if endpoint.active else "DISABLED", "consecutive_failures": endpoint.consecutive_failures or 0,
                    "delivered_7d": counts.get("DELIVERED", 0) + counts.get("SUCCEEDED", 0), "failed_7d": failed,
                    "pending": counts.get("PENDING", 0), "event_types": list(endpoint.event_types or [])}
            if not failing_only or item["failed_7d"] or item["consecutive_failures"]:
                items.append(item)
    items.sort(key=lambda item: (-item["consecutive_failures"], -item["failed_7d"]))
    return _paged(items, page, page_size, summary=[
        _tile("Endpoints", len(items)), _tile("Disabled", sum(1 for item in items if item["status"] == "DISABLED")),
        _tile("Failing now", sum(1 for item in items if item["consecutive_failures"]), tone="danger" if any(
            item["consecutive_failures"] for item in items) else None),
        _tile("Failed deliveries (7 days)", sum(item["failed_7d"] for item in items))])


@router.get("/logs")
def logs(admin: Superadmin, environment: Environment | None = None, partner_id: UUID | None = None,
         outcome: Literal["ALL", "ERRORS", "CLIENT_ERRORS", "SERVER_ERRORS"] = "ALL",
         search: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
         page: Page = 1, page_size: PageSize = 50):
    """API request logs across every partner, newest first (metadata only: bodies are never stored)."""
    db = admin.db
    query = sa.select(PartnerApiLog, Partner).join(Partner, Partner.id == PartnerApiLog.partner_id)
    if environment:
        query = query.where(PartnerApiLog.environment == environment)
    if partner_id:
        query = query.where(PartnerApiLog.partner_id == partner_id)
    if outcome == "ERRORS":
        query = query.where(PartnerApiLog.status_code >= 400)
    elif outcome == "CLIENT_ERRORS":
        query = query.where(PartnerApiLog.status_code.between(400, 499))
    elif outcome == "SERVER_ERRORS":
        query = query.where(PartnerApiLog.status_code >= 500)
    if search:
        term = search.strip()
        try:
            query = query.where(PartnerApiLog.request_id == UUID(term))
        except ValueError:
            query = query.where(sa.or_(PartnerApiLog.endpoint.contains(term), PartnerApiLog.error_code.contains(term.upper())))
    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(PartnerApiLog.created_at.desc()).limit(page_size).offset((page - 1) * page_size)).all()
    since = _since(1)
    day_total = db.scalar(sa.select(sa.func.count()).select_from(PartnerApiLog).where(PartnerApiLog.created_at >= since)) or 0
    day_errors = db.scalar(sa.select(sa.func.count()).select_from(PartnerApiLog).where(
        PartnerApiLog.created_at >= since, PartnerApiLog.status_code >= 500)) or 0
    return {"total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1),
            "summary": [_tile("Requests (24 h)", day_total), _tile("Server errors (24 h)", day_errors, tone="danger" if day_errors else None),
                        _tile("Matching", total)],
            "items": [{"id": log.id, "partner": _ref(partner), "environment": log.environment, "method": log.method,
                       "endpoint": log.endpoint, "status_code": log.status_code, "response_time_ms": log.response_time_ms,
                       "error_code": log.error_code, "request_id": log.request_id, "key": log.api_key_prefix,
                       "at": service.aware(log.created_at)} for log, partner in rows]}


# --- Billing ---

@router.get("/invoices")
def invoices(admin: Superadmin, view: Literal["ALL", "PAID", "OUTSTANDING"] = "ALL", page: Page = 1, page_size: PageSize = 50):
    db = admin.db
    query = sa.select(PartnerInvoice, Partner).join(Partner, Partner.id == PartnerInvoice.partner_id)
    if view == "PAID":
        query = query.where(PartnerInvoice.status == "PAID")
    elif view == "OUTSTANDING":
        query = query.where(PartnerInvoice.status == "ISSUED")
    rows = db.execute(query.order_by(PartnerInvoice.created_at.desc())).all()
    every = db.execute(sa.select(PartnerInvoice.status, sa.func.count(), sa.func.sum(PartnerInvoice.total_cents))
                       .group_by(PartnerInvoice.status)).all()
    totals = {status: (count, int(amount or 0)) for status, count, amount in every}
    today = _now().date()
    items = [{"id": invoice.id, "number": invoice.number, "partner": _ref(partner), "status": invoice.status,
              "period": f"{invoice.period_start} – {invoice.period_end}", "currency": invoice.currency,
              "total_cents": invoice.total_cents, "issued_at": service.aware(invoice.issued_at) if invoice.issued_at else None,
              "paid_at": service.aware(invoice.paid_at) if invoice.paid_at else None, "payment_reference": invoice.payment_reference,
              "overdue_days": max((today - invoice.period_end).days - 30, 0) if invoice.status == "ISSUED" and invoice.period_end else 0}
             for invoice, partner in rows]
    return _paged(items, page, page_size, summary=[
        _tile("Issued, unpaid", totals.get("ISSUED", (0, 0))[0], tone="warning" if totals.get("ISSUED") else None),
        _tile("Paid", totals.get("PAID", (0, 0))[0]), _tile("Drafts", totals.get("DRAFT", (0, 0))[0]),
        _tile("Void", totals.get("VOID", (0, 0))[0])])


@router.get("/billable-usage")
def billable_usage(admin: Superadmin, month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None):
    """Production verifications per partner in a month, against each subscription's included volume and price."""
    db = admin.db
    first = date.fromisoformat(f"{month}-01") if month else _month_start(_now().date())
    following = (first + timedelta(days=32)).replace(day=1)
    start = datetime(first.year, first.month, 1, tzinfo=timezone.utc)
    end = datetime(following.year, following.month, 1, tzinfo=timezone.utc)
    subs = {row["partner"]["id"]: row for row in _subscriptions(db)}
    items = []
    for env, partner in _targets(db, "PRODUCTION"):
        enter_environment(db, env.organization_id)
        created, finished = db.execute(sa.select(sa.func.count(), sa.func.sum(sa.case(
            (KYCSession.status.in_(("VERIFIED", "REJECTED", "MANUAL_REVIEW")), 1), else_=0))).where(
            KYCSession.organization_id == env.organization_id, KYCSession.created_at >= start, KYCSession.created_at < end)).one()
        sub = subs.get(partner.id) or {}
        included = sub.get("included_verifications") or 0
        price = sub.get("price_per_verification_cents")
        fee = sub.get("monthly_fee_cents")
        billable = int(finished or 0)
        overage = max(billable - included, 0)
        estimate = None if price is None and fee is None else (fee or 0) + overage * (price or 0)
        items.append({"id": partner.id, "partner": _ref(partner), "plan": sub.get("plan"), "sessions": int(created or 0),
                      "billable": billable, "included": included, "overage": overage, "currency": sub.get("currency"),
                      "estimate_cents": estimate})
    items.sort(key=lambda item: -item["billable"])
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1), "month": first.isoformat()[:7],
            "summary": [_tile("Month", first.strftime("%B %Y")), _tile("Billable verifications", sum(item["billable"] for item in items),
                                                                       "finished production verifications"),
                        _tile("Partners in production", len(items)),
                        _tile("Without a price", sum(1 for item in items if item["estimate_cents"] is None),
                              "set prices on the subscription to estimate charges")]}


@router.get("/sandbox-limits")
def sandbox_limits(admin: Superadmin):
    settings = admin.request.app.state.settings
    rows = _usage_rows(admin.db, "SANDBOX")
    default = (settings.sandbox_requests_per_minute, settings.sandbox_daily_limit, settings.sandbox_monthly_quota)
    for row in rows:
        row["custom"] = (row["requests_per_minute"], row["daily_limit"], row["monthly_quota"]) != default
    return _paged(rows, 1, max(len(rows), 1), summary=[
        _tile("Free monthly requests", f"{settings.sandbox_monthly_quota:,}", "for every new partner"),
        _tile("Free daily requests", f"{settings.sandbox_daily_limit:,}"),
        _tile("Requests per minute", settings.sandbox_requests_per_minute),
        _tile("Partners with custom limits", sum(1 for row in rows if row["custom"]))])


# --- Security & compliance ---

def _audit_page(db, actions: tuple[str, ...] | None, actor_type: str | None, partner_id: UUID | None, page: int, page_size: int,
                search: str | None = None) -> tuple[int, list[dict]]:
    query = sa.select(PartnerAuditLog)
    if actions:
        query = query.where(PartnerAuditLog.action.in_(actions))
    if actor_type:
        query = query.where(PartnerAuditLog.actor_type == actor_type)
    if partner_id:
        query = query.where(PartnerAuditLog.partner_id == partner_id)
    if search:
        query = query.where(PartnerAuditLog.action.contains(search.strip().upper()))
    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(PartnerAuditLog.created_at.desc()).limit(page_size).offset((page - 1) * page_size)).all()
    partners = {row.id: row for row in db.scalars(sa.select(Partner).where(Partner.id.in_({row.partner_id for row in rows if row.partner_id})))}
    people = _people(db)
    return total, [{"id": row.id, "at": service.aware(row.created_at), "action": row.action, "actor_type": row.actor_type,
                    "actor": _who(row.actor_id, people), "partner": _ref(partners.get(row.partner_id)),
                    "environment": row.environment, "target": f"{row.target_type}:{row.target_id}" if row.target_type else None,
                    "details": {key: value for key, value in (row.event_metadata or {}).items()}} for row in rows]


def _audit_response(total, items, page, page_size, summary):
    return {"total": total, "page": page, "page_size": page_size, "pages": max(math.ceil(total / page_size), 1),
            "items": items, "summary": summary}


@router.get("/audit")
def admin_audit(admin: Superadmin, partner_id: UUID | None = None, search: Annotated[str | None, Query(max_length=60)] = None,
                page: Page = 1, page_size: PageSize = 50):
    """Every superadmin action, newest first."""
    total, items = _audit_page(admin.db, None, "PLATFORM_ADMIN", partner_id, page, page_size, search)
    week = admin.db.scalar(sa.select(sa.func.count()).select_from(PartnerAuditLog).where(
        PartnerAuditLog.actor_type == "PLATFORM_ADMIN", PartnerAuditLog.created_at >= _since(7))) or 0
    return _audit_response(total, items, page, page_size, [_tile("Admin actions", total), _tile("Last 7 days", week)])


SIGN_INS = ("SIGNED_IN", "ADMIN_SIGNED_IN")
FAILED_SIGN_INS = ("LOGIN_FAILED", "ACCOUNT_LOCKED")


@router.get("/logins")
def logins(admin: Superadmin, who: Literal["ALL", "ADMINS", "PARTNERS"] = "ALL", page: Page = 1, page_size: PageSize = 50):
    actions = {"ALL": SIGN_INS, "ADMINS": ("ADMIN_SIGNED_IN",), "PARTNERS": ("SIGNED_IN",)}[who]
    total, items = _audit_page(admin.db, actions, None, None, page, page_size)
    day = admin.db.scalar(sa.select(sa.func.count()).select_from(PartnerAuditLog).where(
        PartnerAuditLog.action.in_(SIGN_INS), PartnerAuditLog.created_at >= _since(1))) or 0
    return _audit_response(total, items, page, page_size, [_tile("Sign-ins", total), _tile("Last 24 hours", day)])


@router.get("/failed-logins")
def failed_logins(admin: Superadmin, page: Page = 1, page_size: PageSize = 50):
    db = admin.db
    total, items = _audit_page(db, FAILED_SIGN_INS, None, None, page, page_size)
    now = _now()
    locked = (db.scalar(sa.select(sa.func.count()).select_from(PartnerUser).where(PartnerUser.locked_until > now)) or 0) + \
        (db.scalar(sa.select(sa.func.count()).select_from(PlatformAdmin).where(PlatformAdmin.locked_until > now)) or 0)
    day = db.scalar(sa.select(sa.func.count()).select_from(PartnerAuditLog).where(
        PartnerAuditLog.action.in_(FAILED_SIGN_INS), PartnerAuditLog.created_at >= _since(1))) or 0
    return _audit_response(total, items, page, page_size, [
        _tile("Failed sign-ins", total), _tile("Last 24 hours", day, tone="warning" if day else None),
        _tile("Accounts locked now", locked, "locked for 15 minutes after repeated failures", "danger" if locked else None)])


@router.get("/rbac")
def rbac(admin: Superadmin):
    """Partner team roles and what each may do, with how many people hold each role."""
    db = admin.db
    held = dict(db.execute(sa.select(PartnerUserRole.role_code, sa.func.count()).group_by(PartnerUserRole.role_code)).all())
    admins = db.scalar(sa.select(sa.func.count()).select_from(PlatformAdmin).where(PlatformAdmin.active.is_(True))) or 0
    items = [{"id": "SUPERADMIN", "role": "SUPERADMIN", "name": "Superadmin", "description": "Platform administration (this console).",
              "members": admins, "permissions": ["Everything in this console"]}]
    items += [{"id": code, "role": code, "name": name, "description": text, "members": held.get(code, 0),
               "permissions": sorted(granted)} for code, (name, text, granted) in ROLES.items()]
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": len(items),
            "catalogue": PERMISSIONS,
            "summary": [_tile("Roles", len(items)), _tile("Permissions", len(PERMISSIONS)), _tile("Superadmins", admins)]}


@router.get("/ip-allowlists")
def ip_allowlists(admin: Superadmin):
    """Company-wide allow-lists and how many active keys are limited to particular networks."""
    db = admin.db
    by_partner = defaultdict(lambda: {"restricted": 0, "open": 0})
    for row in _key_rows(db, None, "ALL"):
        if row["status"] == "ACTIVE":
            by_partner[row["partner"]["id"]]["restricted" if row["allowed_cidrs"] else "open"] += 1
    items = []
    for partner in db.scalars(sa.select(Partner).where(Partner.status.in_(("ACTIVE", "SUSPENDED"))).order_by(Partner.company_name)):
        networks = list((partner.security_settings or {}).get("ip_allowlist") or [])
        counts = by_partner[partner.id]
        items.append({"id": partner.id, "partner": _ref(partner), "company_allowlist": networks,
                      "restricted_keys": counts["restricted"], "open_keys": counts["open"],
                      "two_factor_required": bool((partner.security_settings or {}).get("require_two_factor"))})
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1),
            "summary": [_tile("Partners with an allow-list", sum(1 for item in items if item["company_allowlist"])),
                        _tile("Keys limited to networks", sum(item["restricted_keys"] for item in items)),
                        _tile("Keys usable from anywhere", sum(item["open_keys"] for item in items))]}


@router.get("/rotation")
def rotation(admin: Superadmin, older_than_days: Annotated[int, Query(ge=7, le=730)] = 90):
    """Active keys due for rotation: old, expiring within 30 days, or never used."""
    now = _now()
    items = []
    for row in _key_rows(admin.db, None, "ALL"):
        if row["status"] != "ACTIVE":
            continue
        reasons = []
        age = (now - row["created_at"]).days
        if age >= older_than_days:
            reasons.append(f"OLDER_THAN_{older_than_days}_DAYS")
        if row["expires_at"] and row["expires_at"] - now <= timedelta(days=30):
            reasons.append("EXPIRES_WITHIN_30_DAYS")
        if not row["last_used_at"] and age >= 30:
            reasons.append("UNUSED_FOR_30_DAYS")
        if reasons:
            items.append(row | {"age_days": age, "reasons": reasons})
    items.sort(key=lambda item: -item["age_days"])
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1),
            "summary": [_tile("Keys to rotate", len(items), tone="warning" if items else None),
                        _tile("Expiring within 30 days", sum(1 for item in items if "EXPIRES_WITHIN_30_DAYS" in item["reasons"])),
                        _tile("Unused for 30 days", sum(1 for item in items if "UNUSED_FOR_30_DAYS" in item["reasons"]))]}


# --- Notifications & system ---

@router.get("/health")
def health(admin: Superadmin):
    state = admin.request.app.state
    found = state.health.get(state)
    ok, blocking = readiness(found, state.settings.environment == "production")
    items = [{"id": item["name"], **item} for item in health_json(found)]
    down = [item for item in items if item["status"] == "DOWN"]
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": len(items),
            "summary": [_tile("Status", "Ready" if ok else "Not ready", ", ".join(blocking) or None, None if ok else "danger"),
                        _tile("Dependencies up", sum(1 for item in items if item["status"] == "UP"), f"of {len(items)}"),
                        _tile("Down", len(down), tone="danger" if down else None), _tile("Version", __version__)]}


@router.get("/jobs")
def jobs(admin: Superadmin):
    """The webhook delivery outbox (the platform's background work) per partner environment."""
    db = admin.db
    items = []
    now = _now()
    for env, partner in _targets(db):
        enter_environment(db, env.organization_id)
        counts = Counter({str(status): count for status, count in db.execute(sa.select(WebhookDelivery.status, sa.func.count()).where(
            WebhookDelivery.organization_id == env.organization_id).group_by(WebhookDelivery.status))})
        oldest = db.scalar(sa.select(sa.func.min(WebhookDelivery.created_at)).where(
            WebhookDelivery.organization_id == env.organization_id, WebhookDelivery.status == "PENDING"))
        if not counts:
            continue
        items.append({"id": f"{partner.id}:{env.environment}", "partner": _ref(partner), "environment": env.environment,
                      "pending": counts.get("PENDING", 0), "delivered": counts.get("DELIVERED", 0) + counts.get("SUCCEEDED", 0),
                      "failed": sum(value for key, value in counts.items() if key not in ("PENDING", "DELIVERED", "SUCCEEDED")),
                      "oldest_pending_minutes": int((now - service.aware(oldest)).total_seconds() // 60) if oldest else None})
    items.sort(key=lambda item: (-(item["oldest_pending_minutes"] or 0), -item["failed"]))
    settings = admin.request.app.state.settings
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1),
            "summary": [_tile("Waiting to deliver", sum(item["pending"] for item in items)),
                        _tile("Gave up", sum(item["failed"] for item in items), tone="danger" if any(item["failed"] for item in items) else None),
                        _tile("Delivery mode", settings.webhook_delivery_mode, f"up to {settings.webhook_max_attempts} attempts"),
                        _tile("Document processing", settings.document_processing_mode)]}


# --- Platform settings (read-only: changed through deployment configuration) ---

@router.get("/admins")
def admins(admin: Superadmin):
    now = _now()
    items = [{"id": row.id, "email": row.email, "full_name": row.full_name, "status": "ACTIVE" if row.active else "DISABLED",
              "two_factor_enabled": row.totp_enabled, "locked": bool(row.locked_until and service.aware(row.locked_until) > now),
              "last_login_at": service.aware(row.last_login_at) if row.last_login_at else None,
              "created_at": service.aware(row.created_at), "you": row.id == admin.actor.admin_id}
             for row in admin.db.scalars(sa.select(PlatformAdmin).order_by(PlatformAdmin.created_at))]
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1),
            "summary": [_tile("Superadmins", sum(1 for item in items if item["status"] == "ACTIVE")),
                        _tile("Without two-factor", sum(1 for item in items if not item["two_factor_enabled"]),
                              tone="warning" if any(not item["two_factor_enabled"] for item in items) else None)]}


def _setting(name: str, value, description: str) -> dict:
    if isinstance(value, bool):
        value = "Yes" if value else "No"
    elif value is None:
        value = "Not set"
    return {"id": name, "name": name, "value": str(value), "description": description}


CONFIG_SECTIONS = ("kyc", "rules", "retention", "ocr", "face", "api", "documents", "countries")


@router.get("/config/{section}")
def config(section: Literal[CONFIG_SECTIONS], admin: Superadmin):  # type: ignore[valid-type]
    """Platform configuration in force. Values come from the deployment's settings; no secret is ever included."""
    s = admin.request.app.state.settings
    if section == "kyc":
        items = [_setting("session_ttl_seconds", s.session_ttl_seconds, "How long a verification session stays open."),
                 _setting("integration_capture_ttl_seconds", s.integration_capture_ttl_seconds, "How long a hosted capture link works."),
                 _setting("max_capture_attempts", s.max_capture_attempts, "Document photo attempts per session."),
                 _setting("max_selfie_attempts", s.max_selfie_attempts, "Selfie attempts per session."),
                 _setting("max_liveness_attempts", s.max_liveness_attempts, "Liveness attempts per session."),
                 _setting("liveness_challenge_ttl_seconds", s.liveness_challenge_ttl_seconds, "Time to complete one liveness challenge."),
                 _setting("nfc_enabled", s.nfc_enabled, "Whether the NFC chip verification level is offered."),
                 _setting("require_document_consent", s.require_document_consent, "Ask for consent before document processing."),
                 _setting("document_processing_mode", s.document_processing_mode, "Inline (in the request) or deferred to a worker."),
                 _setting("integration_kyc_production_enabled", s.integration_kyc_production_enabled, "Production hosted verification enabled.")]
    elif section == "rules":
        items = [_setting("face_match_pass_threshold", s.face_match_pass_threshold, "Similarity at or above which faces match."),
                 _setting("face_match_fail_threshold", s.face_match_fail_threshold, "Similarity below which faces do not match; between goes to review."),
                 _setting("face_match_calibrated", s.face_match_calibrated, "Thresholds measured on a calibration set. If not, matches go to review."),
                 _setting("face_match_policy_version", s.face_match_policy_version, "Face match policy in force."),
                 _setting("liveness_calibrated", s.liveness_calibrated, "Liveness validated. If not, liveness never passes automatically."),
                 _setting("liveness_policy_version", s.liveness_policy_version, "Liveness policy in force."),
                 _setting("fraud_duplicate_window_hours", s.fraud_duplicate_window_hours, "Window for spotting the same document used twice."),
                 _setting("fraud_velocity_limit", s.fraud_velocity_limit, "Verifications for one person within the window before it is flagged."),
                 _setting("risk_policy_file", "custom policy" if s.risk_policy_file else None, "Custom decision rules (default rules when not set).")]
    elif section == "retention":
        items = [_setting("partner_api_log_retention_days", s.partner_api_log_retention_days, "API request logs are deleted after this many days."),
                 _setting("webhook_delivery_retention_days", s.webhook_delivery_retention_days, "Webhook delivery records are kept this long."),
                 _setting("session_ttl_seconds", s.session_ttl_seconds, "Unfinished sessions expire after this time."),
                 _setting("data_erasure", "On request", "Partners erase a person's personal and biometric data with the data:erase scope.")]
    elif section == "ocr":
        items = [_setting("ocr_languages", s.ocr_languages, "Tesseract languages read."),
                 _setting("ocr_timeout_seconds", s.ocr_timeout_seconds, "Time limit for reading one document side."),
                 _setting("max_capture_bytes", s.max_capture_bytes, "Largest document photo accepted."),
                 _setting("max_capture_pixels", s.max_capture_pixels, "Largest document photo resolution accepted.")]
    elif section == "face":
        items = [_setting("face_match_policy_version", s.face_match_policy_version, "Face match model and metric."),
                 _setting("face_match_pass_threshold", s.face_match_pass_threshold, "Pass threshold."),
                 _setting("face_match_fail_threshold", s.face_match_fail_threshold, "Fail threshold."),
                 _setting("face_match_calibrated", s.face_match_calibrated, "Calibrated."),
                 _setting("face_recognition_enabled", s.face_recognition_enabled, "Optional face identity (1:N) service."),
                 _setting("max_selfie_bytes", s.max_selfie_bytes, "Largest selfie accepted.")]
    elif section == "api":
        items = [_setting("api_rate_limit_per_minute", s.api_rate_limit_per_minute, "Ceiling per API key."),
                 _setting("client_token_rate_limit_per_minute", s.client_token_rate_limit_per_minute, "Ceiling per session client token."),
                 _setting("sandbox_requests_per_minute", s.sandbox_requests_per_minute, "Default sandbox per-minute limit."),
                 _setting("sandbox_daily_limit", s.sandbox_daily_limit, "Default sandbox daily limit."),
                 _setting("sandbox_monthly_quota", s.sandbox_monthly_quota, "Default sandbox monthly quota."),
                 _setting("production_requests_per_minute", s.production_requests_per_minute, "Default production per-minute limit."),
                 _setting("production_daily_limit", s.production_daily_limit, "Default production daily limit."),
                 _setting("production_monthly_quota", s.production_monthly_quota, "Default production monthly quota."),
                 _setting("webhook_max_attempts", s.webhook_max_attempts, "Delivery attempts before a webhook is given up."),
                 _setting("webhook_timeout_seconds", s.webhook_timeout_seconds, "Time a partner endpoint has to answer."),
                 _setting("portal_session_hours", s.portal_session_hours, "Console sign-in lifetime."),
                 _setting("expose_api_docs", s.expose_api_docs, "Public interactive API docs.")]
    elif section == "documents":
        items = []
        for kind in DocumentType:
            if kind == DocumentType.UNKNOWN:
                continue
            adapter = ADAPTERS.get(kind)
            sides = adapter.required_sides() if adapter else CAPTURE_REQUIREMENTS[kind].sides
            items.append({"id": kind.value, "name": kind.value, "value": "Read and checked" if adapter else "Photo only",
                          "description": f"Sides: {', '.join(side.replace('_', ' ').lower() for side in sides)}"
                                         + (f" · MRZ issuing state {adapter.mrz_issuing_state}" if getattr(adapter, "mrz_issuing_state", None) else "")})
    else:  # countries
        seen = Counter()
        for _, _, (country, count) in _aggregate(admin, None, 365, lambda org, since: sa.select(KYCSession.country, sa.func.count()).where(
                KYCSession.organization_id == org, KYCSession.created_at >= since).group_by(KYCSession.country)):
            seen[str(country)] += count
        cambodia = [kind.value for kind, adapter in ADAPTERS.items() if kind.value.startswith("KH_")]
        items = [{"id": "KH", "name": "KH · Cambodia", "value": "Full support",
                  "description": f"Dedicated readers: {', '.join(cambodia)}. Sessions in the last year: {seen.get('KH', 0):,}."},
                 {"id": "ANY", "name": "Other countries", "value": "Passport (MRZ)",
                  "description": "Any ICAO passport is read from its machine-readable zone; national IDs and residence cards are read generically."}]
        items += [{"id": code, "name": code, "value": "Seen in sessions", "description": f"{count:,} sessions in the last year."}
                  for code, count in seen.most_common() if code != "KH"]
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1), "section": section,
            "summary": [_tile("Environment", s.environment), _tile("Version", __version__)]}
