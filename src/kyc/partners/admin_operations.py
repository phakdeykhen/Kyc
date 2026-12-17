"""Superadmin operations (`/api/admin/console/*`): price list, security incidents, partner announcements,
email templates, and the computed system alerts and API outage monitor.

Every change is recorded in the audit log as a PLATFORM_ADMIN action. Incident details are internal, so they are
never written to a partner's audit log (which the partner can read). Partners read only their own announcements
and broadcasts, through `/api/partner/announcements`; row-level security enforces the same.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
import sqlalchemy as sa

from kyc.db.partner_models import (BillingPrice, EmailTemplate, Partner, PartnerAnnouncement, PartnerApplication,
                                   PartnerApiLog, PartnerAuditLog, PartnerGoLiveRequest, PartnerUser, PlatformAdmin,
                                   SecurityIncident)
from kyc.partners import admin_console as console
from kyc.partners import service
from kyc.partners.auth import PartnerPortal, Superadmin

router = APIRouter(prefix="/api/admin/console", tags=["partner administration"])
partner_router = APIRouter(prefix="/api/partner/announcements", tags=["partner portal"])

Plan = Literal["FREE_SANDBOX", "MONTHLY", "PAY_AS_YOU_GO", "ENTERPRISE"]
Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
IncidentStatus = Literal["OPEN", "INVESTIGATING", "CONTAINED", "RESOLVED"]
Kind = Literal["GENERAL", "MAINTENANCE", "OUTAGE", "SECURITY", "BILLING"]
Level = Literal["INFO", "WARNING", "CRITICAL"]
ADMIN = "PLATFORM_ADMIN"
SEVERITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "WARNING": 1, "MEDIUM": 2, "INFO": 3, "LOW": 3}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _list(items: list, summary: list) -> dict:
    return {"items": items, "total": len(items), "page": 1, "pages": 1, "page_size": max(len(items), 1), "summary": summary}


def _partner(db, partner_id: UUID | None) -> Partner | None:
    if partner_id is None:
        return None
    partner = db.get(Partner, partner_id)
    if partner is None:
        raise HTTPException(404, detail="Partner not found.")
    return partner


def _partners(db, ids) -> dict:
    ids = {value for value in ids if value}
    return {row.id: row for row in db.scalars(sa.select(Partner).where(Partner.id.in_(ids)))} if ids else {}


# --- Price list (monthly / yearly pricing) ---

class PriceIn(Strict):
    plan: Plan
    interval: Literal["MONTH", "YEAR"]
    currency: str = Field("USD", pattern=r"^[A-Z]{3}$")
    amount_cents: int = Field(ge=0, le=100_000_000)
    included_verifications: int = Field(0, ge=0, le=100_000_000)
    overage_cents: int = Field(0, ge=0, le=1_000_000)
    active: bool = True


def _price_view(row: BillingPrice, monthly: dict, people: dict) -> dict:
    view = {"id": row.id, "plan": row.plan, "interval": row.interval, "currency": row.currency,
            "amount_cents": row.amount_cents, "included_verifications": row.included_verifications,
            "overage_cents": row.overage_cents, "active": row.active, "status": "ACTIVE" if row.active else "INACTIVE",
            "per_month_cents": row.amount_cents if row.interval == "MONTH" else round(row.amount_cents / 12),
            "yearly_saving": None, "updated_at": service.aware(row.updated_at), "updated_by": console._who(row.updated_by, people)}
    month = monthly.get((row.plan, row.currency))
    if row.interval == "YEAR" and month:
        view["yearly_saving"] = round(1 - row.amount_cents / (12 * month), 4)
    return view


@router.get("/prices")
def prices(admin: Superadmin, interval: Literal["MONTH", "YEAR"] | None = None):
    """The price list per plan, monthly and yearly. Partners are not charged automatically from it."""
    db = admin.db
    rows = list(db.scalars(sa.select(BillingPrice).order_by(BillingPrice.plan, BillingPrice.interval, BillingPrice.currency)))
    monthly = {(row.plan, row.currency): row.amount_cents for row in rows if row.interval == "MONTH" and row.active and row.amount_cents}
    people = console._people(db)
    items = [_price_view(row, monthly, people) for row in rows if interval is None or row.interval == interval]
    active = [row for row in rows if row.active]
    return _list(items, [console._tile("Active prices", len(active)),
                         console._tile("Plans priced", len({row.plan for row in active}), "of 4 plans"),
                         console._tile("Yearly prices", sum(1 for row in active if row.interval == "YEAR")),
                         console._tile("Currencies", ", ".join(sorted({row.currency for row in active})) or None)])


def _save_price(admin, row: BillingPrice | None, body: PriceIn) -> dict:
    db = admin.db
    clash = db.scalar(sa.select(BillingPrice.id).where(BillingPrice.plan == body.plan, BillingPrice.interval == body.interval,
                                                       BillingPrice.currency == body.currency))
    if clash is not None and (row is None or clash != row.id):
        raise HTTPException(409, detail="A price for this plan, interval and currency already exists. Edit that one instead.")
    created = row is None
    if created:
        row = BillingPrice(updated_by=admin.actor.actor_id)
        db.add(row)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    row.updated_by, row.updated_at = admin.actor.actor_id, _now()
    db.flush()
    service.audit(db, None, ADMIN, admin.actor.actor_id, "PRICE_CREATED" if created else "PRICE_UPDATED", request=admin.request,
                  target_type="price", target_id=row.id, plan=row.plan, interval=row.interval, currency=row.currency,
                  amount_cents=row.amount_cents, active=row.active)
    return {"id": row.id}


@router.post("/prices", status_code=201)
def create_price(body: PriceIn, admin: Superadmin):
    return _save_price(admin, None, body)


@router.put("/prices/{price_id}")
def update_price(price_id: UUID, body: PriceIn, admin: Superadmin):
    row = admin.db.get(BillingPrice, price_id)
    if row is None:
        raise HTTPException(404, detail="Price not found.")
    return _save_price(admin, row, body)


# --- Security incidents ---

class IncidentIn(Strict):
    title: str = Field(min_length=3, max_length=200)
    severity: Severity
    description: str = Field(min_length=3, max_length=4000)
    partner_id: UUID | None = None


class IncidentUpdate(Strict):
    status: IncidentStatus
    severity: Severity
    resolution: str | None = Field(None, max_length=2000)


def _incident_view(row: SecurityIncident, partners: dict, people: dict) -> dict:
    return {"id": row.id, "title": row.title, "severity": row.severity, "status": row.status,
            "partner": console._ref(partners.get(row.partner_id)), "description": row.description,
            "opened_by": console._who(row.opened_by, people), "opened_at": service.aware(row.created_at),
            "updated_at": service.aware(row.updated_at), "updated_by": console._who(row.updated_by, people),
            "resolved_at": service.aware(row.resolved_at), "resolution": row.resolution}


@router.get("/incidents")
def incidents(admin: Superadmin, view: Literal["OPEN", "RESOLVED", "ALL"] = "OPEN"):
    db = admin.db
    query = sa.select(SecurityIncident)
    if view == "OPEN":
        query = query.where(SecurityIncident.status != "RESOLVED")
    elif view == "RESOLVED":
        query = query.where(SecurityIncident.status == "RESOLVED")
    rows = list(db.scalars(query.order_by(SecurityIncident.created_at.desc())))
    rows.sort(key=lambda row: (row.status == "RESOLVED", SEVERITY_ORDER[row.severity]))
    partners, people = _partners(db, [row.partner_id for row in rows]), console._people(db)
    counts = Counter((row.status, row.severity) for row in db.scalars(sa.select(SecurityIncident)))
    open_total = sum(count for (status, _), count in counts.items() if status != "RESOLVED")
    serious = sum(count for (status, severity), count in counts.items() if status != "RESOLVED" and severity in ("HIGH", "CRITICAL"))
    resolved = db.scalar(sa.select(sa.func.count()).select_from(SecurityIncident).where(
        SecurityIncident.status == "RESOLVED", SecurityIncident.resolved_at >= console._since(30))) or 0
    return _list([_incident_view(row, partners, people) for row in rows], [
        console._tile("Open", open_total, tone="warning" if open_total else None),
        console._tile("High or critical open", serious, tone="danger" if serious else None),
        console._tile("Resolved (30 days)", resolved)])


@router.post("/incidents", status_code=201)
def open_incident(body: IncidentIn, admin: Superadmin):
    db = admin.db
    _partner(db, body.partner_id)
    row = SecurityIncident(title=body.title, severity=body.severity, description=body.description, partner_id=body.partner_id,
                           status="OPEN", opened_by=admin.actor.actor_id, updated_by=admin.actor.actor_id)
    db.add(row)
    db.flush()
    service.audit(db, None, ADMIN, admin.actor.actor_id, "INCIDENT_OPENED", request=admin.request,
                  target_type="security_incident", target_id=row.id, severity=row.severity)
    return {"id": row.id}


@router.put("/incidents/{incident_id}")
def update_incident(incident_id: UUID, body: IncidentUpdate, admin: Superadmin):
    db = admin.db
    row = db.get(SecurityIncident, incident_id)
    if row is None:
        raise HTTPException(404, detail="Incident not found.")
    if body.status == "RESOLVED" and not (body.resolution or "").strip() and not row.resolution:
        raise HTTPException(422, detail="Describe how the incident was resolved.")
    previous = row.status
    row.status, row.severity, row.updated_by, row.updated_at = body.status, body.severity, admin.actor.actor_id, _now()
    if body.resolution:
        row.resolution = body.resolution
    row.resolved_at = (row.resolved_at or _now()) if body.status == "RESOLVED" else None
    service.audit(db, None, ADMIN, admin.actor.actor_id, "INCIDENT_UPDATED", request=admin.request,
                  target_type="security_incident", target_id=row.id, status=row.status, previous_status=previous,
                  severity=row.severity)
    return {"id": row.id}


# --- Partner announcements (partner notifications) ---

class AnnouncementIn(Strict):
    partner_id: UUID | None = None
    kind: Kind = "GENERAL"
    severity: Level = "INFO"
    title: str = Field(min_length=3, max_length=160)
    body: str = Field(min_length=3, max_length=2000)
    expires_in_days: int | None = Field(None, ge=1, le=365)


def _announcement_state(row: PartnerAnnouncement, now: datetime) -> str:
    if row.withdrawn_at:
        return "WITHDRAWN"
    if row.expires_at and service.aware(row.expires_at) <= now:
        return "EXPIRED"
    return "ACTIVE"


def _announcement_view(row: PartnerAnnouncement, now: datetime) -> dict:
    return {"id": row.id, "kind": row.kind, "severity": row.severity, "title": row.title, "body": row.body,
            "sent_at": service.aware(row.created_at), "expires_at": service.aware(row.expires_at)}


@router.get("/announcements")
def announcements(admin: Superadmin, view: Literal["ACTIVE", "ALL"] = "ACTIVE"):
    db, now = admin.db, _now()
    rows = list(db.scalars(sa.select(PartnerAnnouncement).order_by(PartnerAnnouncement.created_at.desc()).limit(500)))
    partners, people = _partners(db, [row.partner_id for row in rows]), console._people(db)
    items = []
    for row in rows:
        state = _announcement_state(row, now)
        if view == "ACTIVE" and state != "ACTIVE":
            continue
        items.append(_announcement_view(row, now) | {
            "state": state, "audience": "All partners" if row.partner_id is None else None,
            "partner": console._ref(partners.get(row.partner_id)), "created_by": console._who(row.created_by, people),
            "withdrawn_at": service.aware(row.withdrawn_at)})
    states = Counter(_announcement_state(row, now) for row in rows)
    return _list(items, [console._tile("Showing to partners now", states.get("ACTIVE", 0)),
                         console._tile("Broadcasts active", sum(1 for row in rows if row.partner_id is None
                                                                 and _announcement_state(row, now) == "ACTIVE")),
                         console._tile("Sent (all time)", len(rows))])


@router.post("/announcements", status_code=201)
def send_announcement(body: AnnouncementIn, admin: Superadmin):
    db = admin.db
    partner = _partner(db, body.partner_id)
    row = PartnerAnnouncement(partner_id=body.partner_id, kind=body.kind, severity=body.severity, title=body.title, body=body.body,
                              created_by=admin.actor.actor_id,
                              expires_at=_now() + timedelta(days=body.expires_in_days) if body.expires_in_days else None)
    db.add(row)
    db.flush()
    service.audit(db, partner.id if partner else None, ADMIN, admin.actor.actor_id, "ANNOUNCEMENT_SENT", request=admin.request,
                  target_type="announcement", target_id=row.id, kind=row.kind, title=row.title,
                  audience="partner" if partner else "all_partners")
    return {"id": row.id}


@router.post("/announcements/{announcement_id}/withdraw")
def withdraw_announcement(announcement_id: UUID, admin: Superadmin):
    db = admin.db
    row = db.get(PartnerAnnouncement, announcement_id)
    if row is None:
        raise HTTPException(404, detail="Announcement not found.")
    if row.withdrawn_at is None:
        row.withdrawn_at = _now()
        service.audit(db, row.partner_id, ADMIN, admin.actor.actor_id, "ANNOUNCEMENT_WITHDRAWN", request=admin.request,
                      target_type="announcement", target_id=row.id, title=row.title)
    return {"id": row.id}


@partner_router.get("")
def partner_announcements(portal: PartnerPortal):
    """Notices for this partner and every-partner broadcasts that are still showing."""
    now = _now()
    rows = portal.db.scalars(sa.select(PartnerAnnouncement).where(
        sa.or_(PartnerAnnouncement.partner_id.is_(None), PartnerAnnouncement.partner_id == portal.actor.partner_id),
        PartnerAnnouncement.withdrawn_at.is_(None),
        sa.or_(PartnerAnnouncement.expires_at.is_(None), PartnerAnnouncement.expires_at > now))
        .order_by(PartnerAnnouncement.created_at.desc()).limit(20))
    return {"items": [_announcement_view(row, now) for row in rows]}


# --- Email templates ---

TEMPLATES: dict[str, dict] = {
    "PARTNER_APPLICATION_APPROVED": {
        "name": "Partner application approved", "variables": ["company_name", "contact_name", "portal_url"],
        "subject": "{{company_name}} is approved for KYC sandbox access",
        "body": "Hello {{contact_name}},\n\nYour partner application for {{company_name}} is approved. Your sandbox is ready: "
                "sign in at {{portal_url}} to create an application and your first API credential.\n\nThe KYC platform team"},
    "PARTNER_APPLICATION_REJECTED": {
        "name": "Partner application rejected", "variables": ["company_name", "contact_name", "reason"],
        "subject": "Your KYC partner application for {{company_name}}",
        "body": "Hello {{contact_name}},\n\nWe could not approve the partner application for {{company_name}}.\n\nReason: {{reason}}\n\n"
                "Reply to this email if you have questions.\n\nThe KYC platform team"},
    "GO_LIVE_APPROVED": {
        "name": "Production access approved", "variables": ["company_name", "contact_name", "portal_url"],
        "subject": "{{company_name}} is live on KYC production",
        "body": "Hello {{contact_name}},\n\nProduction access for {{company_name}} is approved. Switch to Production in the portal "
                "({{portal_url}}) to create live credentials.\n\nThe KYC platform team"},
    "GO_LIVE_REJECTED": {
        "name": "Production access not approved", "variables": ["company_name", "contact_name", "reason"],
        "subject": "Your production access request for {{company_name}}",
        "body": "Hello {{contact_name}},\n\nWe could not approve production access for {{company_name}} yet.\n\nReason: {{reason}}\n\n"
                "You can update your request and submit it again from the Go live page.\n\nThe KYC platform team"},
    "PARTNER_SUSPENDED": {
        "name": "Partner suspended", "variables": ["company_name", "contact_name", "reason"],
        "subject": "KYC access for {{company_name}} is suspended",
        "body": "Hello {{contact_name}},\n\nAccess for {{company_name}} is suspended and its API keys no longer work.\n\n"
                "Reason: {{reason}}\n\nThe KYC platform team"},
    "API_KEY_REVOKED": {
        "name": "API key revoked by the platform", "variables": ["company_name", "contact_name", "key_name", "reason"],
        "subject": "An API key of {{company_name}} was revoked",
        "body": "Hello {{contact_name}},\n\nThe KYC platform team revoked the key \"{{key_name}}\" of {{company_name}}. It no longer "
                "works.\n\nReason: {{reason}}\n\nCreate a new key in the portal and update your servers.\n\nThe KYC platform team"},
    "QUOTA_WARNING": {
        "name": "Quota almost used", "variables": ["company_name", "contact_name", "environment", "used_percent"],
        "subject": "{{company_name}} has used {{used_percent}}% of its {{environment}} quota",
        "body": "Hello {{contact_name}},\n\n{{company_name}} has used {{used_percent}}% of its monthly {{environment}} quota. "
                "Requests are refused once it is used up.\n\nContact us to raise the limit.\n\nThe KYC platform team"},
}
SAMPLE = {"company_name": "Angkor Pay", "contact_name": "Sokha", "portal_url": "https://kyc.opssolution.tech/partner",
          "reason": "The business registration document was not readable.", "key_name": "Backend server",
          "environment": "production", "used_percent": "85"}
PLACEHOLDER = re.compile(r"{{\s*([a-z_]+)\s*}}")


class TemplateIn(Strict):
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=5000)

    @field_validator("subject")
    @classmethod
    def one_line(cls, value: str) -> str:
        if "\n" in value or "\r" in value:
            raise ValueError("The subject must be a single line.")
        return value


def render(text: str) -> str:
    return PLACEHOLDER.sub(lambda match: SAMPLE.get(match.group(1), match.group(0)), text)


@router.get("/email-templates")
def email_templates(admin: Superadmin):
    db = admin.db
    stored = {row.key: row for row in db.scalars(sa.select(EmailTemplate))}
    people = console._people(db)
    items = []
    for key, default in TEMPLATES.items():
        row = stored.get(key)
        subject, body = (row.subject, row.body) if row else (default["subject"], default["body"])
        items.append({"id": key, "key": key, "name": default["name"], "variables": default["variables"],
                      "subject": subject, "body": body, "customized": row is not None,
                      "status": "CUSTOMIZED" if row else "DEFAULT", "preview_subject": render(subject), "preview_body": render(body),
                      "updated_at": service.aware(row.updated_at) if row else None,
                      "updated_by": console._who(row.updated_by, people) if row else None})
    return _list(items, [console._tile("Templates", len(items)), console._tile("Customized", len(stored)),
                         console._tile("Email delivery", "Not configured", "No email provider is set up, so nothing is sent yet",
                                       "warning")])


@router.put("/email-templates/{key}")
def save_email_template(key: str, body: TemplateIn, admin: Superadmin):
    default = TEMPLATES.get(key)
    if default is None:
        raise HTTPException(404, detail="Unknown email template.")
    unknown = sorted({name for text in (body.subject, body.body) for name in PLACEHOLDER.findall(text)} - set(default["variables"]))
    if unknown:
        raise HTTPException(422, detail=f"Unknown placeholder: {', '.join('{{' + name + '}}' for name in unknown)}. "
                                        f"Use only {', '.join('{{' + name + '}}' for name in default['variables'])}.")
    db = admin.db
    row = db.scalar(sa.select(EmailTemplate).where(EmailTemplate.key == key))
    if row is None:
        row = EmailTemplate(key=key, subject=body.subject, body=body.body, updated_by=admin.actor.actor_id)
        db.add(row)
    row.subject, row.body, row.updated_by, row.updated_at = body.subject, body.body, admin.actor.actor_id, _now()
    db.flush()
    service.audit(db, None, ADMIN, admin.actor.actor_id, "EMAIL_TEMPLATE_UPDATED", request=admin.request,
                  target_type="email_template", target_id=key)
    return {"id": key}


@router.post("/email-templates/{key}/reset")
def reset_email_template(key: str, admin: Superadmin):
    if key not in TEMPLATES:
        raise HTTPException(404, detail="Unknown email template.")
    db = admin.db
    row = db.scalar(sa.select(EmailTemplate).where(EmailTemplate.key == key))
    if row is not None:
        db.delete(row)
        service.audit(db, None, ADMIN, admin.actor.actor_id, "EMAIL_TEMPLATE_RESET", request=admin.request,
                      target_type="email_template", target_id=key)
    return {"id": key}


# --- System alerts (computed now from live signals) ---

def _alert(key: str, level: str, area: str, title: str, detail: str | None, link: str | None, since=None) -> dict:
    return {"id": key, "level": level, "area": area, "title": title, "detail": detail, "link": link, "since": since}


@router.get("/alerts")
def alerts(admin: Superadmin):
    """Everything that needs attention right now, worked out from health, traffic, quotas, webhooks and sign-ins."""
    db, state, now = admin.db, admin.request.app.state, _now()
    production = state.settings.environment == "production"
    items = []
    for item in console.health_json(state.health.get(state)):
        if item["status"] == "DOWN" and item.get("critical"):
            items.append(_alert(f"health:{item['name']}", "CRITICAL", "System", f"{item['name']} is down", item.get("reason"),
                                "/admin/system/health"))
        elif item["status"] == "NOT_CONFIGURED" and item.get("critical") and production:
            items.append(_alert(f"health:{item['name']}", "WARNING", "System", f"{item['name']} is not configured",
                                item.get("reason"), "/admin/system/health"))
    hour = now - timedelta(hours=1)
    total = db.scalar(sa.select(sa.func.count()).select_from(PartnerApiLog).where(PartnerApiLog.created_at >= hour)) or 0
    failed = db.scalar(sa.select(sa.func.count()).select_from(PartnerApiLog).where(
        PartnerApiLog.created_at >= hour, PartnerApiLog.status_code >= 500)) or 0
    if total >= 20 and failed / total >= 0.05:
        items.append(_alert("api:errors", "CRITICAL" if failed / total >= 0.2 else "WARNING", "API",
                            f"{failed / total:.0%} of API requests failed in the last hour",
                            f"{failed} server errors out of {total} requests", "/admin/system/outages"))
    for row in console._usage_rows(db, None):
        if row["level"] == "LIMIT_REACHED" and row["partner_status"] == "ACTIVE":
            items.append(_alert(f"quota:{row['id']}", "WARNING", "Quota", f"{row['partner']['company_name']} reached its "
                                f"{row['environment'].lower()} quota", "Requests are being refused until the limit is raised "
                                "or the period resets.", "/admin/system/quota-warnings"))
    for hook in console.webhooks(admin, None, True, 1, 200)["items"]:
        if hook["consecutive_failures"] >= 3:
            items.append(_alert(f"webhook:{hook['id']}", "WARNING", "Webhooks", f"Webhook of {hook['partner']['company_name']} "
                                f"is failing", f"{hook['consecutive_failures']} deliveries in a row failed to {hook['url']}",
                                "/admin/developers/webhooks"))
    failed_sign_ins = db.scalar(sa.select(sa.func.count()).select_from(PartnerAuditLog).where(
        PartnerAuditLog.action.in_(console.FAILED_SIGN_INS), PartnerAuditLog.created_at >= hour)) or 0
    if failed_sign_ins >= 10:
        items.append(_alert("security:sign-ins", "WARNING", "Security", f"{failed_sign_ins} failed sign-ins in the last hour",
                            "This may be someone guessing passwords.", "/admin/security/failed-logins"))
    locked = (db.scalar(sa.select(sa.func.count()).select_from(PartnerUser).where(PartnerUser.locked_until > now)) or 0) + \
        (db.scalar(sa.select(sa.func.count()).select_from(PlatformAdmin).where(PlatformAdmin.locked_until > now)) or 0)
    if locked:
        items.append(_alert("security:locked", "INFO", "Security", f"{locked} account{'s' if locked != 1 else ''} locked now",
                            "Locked for 15 minutes after repeated failed sign-ins.", "/admin/security/failed-logins"))
    for row in db.scalars(sa.select(SecurityIncident).where(SecurityIncident.status != "RESOLVED",
                                                            SecurityIncident.severity.in_(("HIGH", "CRITICAL")))):
        items.append(_alert(f"incident:{row.id}", "CRITICAL" if row.severity == "CRITICAL" else "WARNING", "Security",
                            f"Open {row.severity.lower()} incident: {row.title}", row.status.title(), "/admin/security/incidents",
                            service.aware(row.created_at)))
    stale = now - timedelta(days=3)
    waiting = db.scalar(sa.select(sa.func.count()).select_from(PartnerApplication).where(
        PartnerApplication.status == "PENDING", PartnerApplication.created_at < stale)) or 0
    if waiting:
        items.append(_alert("review:applications", "INFO", "Partners", f"{waiting} partner application{'s' if waiting != 1 else ''} "
                            "waiting more than 3 days", None, "/admin/registrations"))
    go_live = db.scalar(sa.select(sa.func.count()).select_from(PartnerGoLiveRequest).where(
        PartnerGoLiveRequest.status.in_(("SUBMITTED", "UNDER_REVIEW")), PartnerGoLiveRequest.created_at < stale)) or 0
    if go_live:
        items.append(_alert("review:go-live", "INFO", "Partners", f"{go_live} production request{'s' if go_live != 1 else ''} "
                            "waiting more than 3 days", None, "/admin/go-live"))
    items.sort(key=lambda item: SEVERITY_ORDER[item["level"]])
    levels = Counter(item["level"] for item in items)
    return _list(items, [console._tile("Critical", levels.get("CRITICAL", 0), tone="danger" if levels.get("CRITICAL") else None),
                         console._tile("Warnings", levels.get("WARNING", 0), tone="warning" if levels.get("WARNING") else None),
                         console._tile("For information", levels.get("INFO", 0)),
                         console._tile("Checked", now.strftime("%H:%M UTC"), "worked out each time the page loads")])


# --- API outage monitor ---

DEGRADED, OUTAGE = 0.02, 0.2


def _hour(column, dialect: str):
    if dialect == "postgresql":
        return sa.func.date_trunc("hour", column)
    return sa.func.strftime("%Y-%m-%dT%H:00:00", column)


@router.get("/outages")
def outages(admin: Superadmin, hours: Annotated[int, Query(ge=1, le=720)] = 24,
            view: Literal["PROBLEMS", "ALL"] = "ALL"):
    """API health per hour: server-error rate and slow requests. An hour is degraded at 2 % errors, an outage at 20 %."""
    db = admin.db
    bucket = _hour(PartnerApiLog.created_at, db.get_bind().dialect.name).label("hour")
    rows = db.execute(sa.select(bucket, sa.func.count(), sa.func.sum(sa.case((PartnerApiLog.status_code >= 500, 1), else_=0)),
                                sa.func.sum(sa.case((PartnerApiLog.response_time_ms >= 5000, 1), else_=0)),
                                sa.func.count(sa.distinct(PartnerApiLog.partner_id)))
                      .where(PartnerApiLog.created_at >= _now() - timedelta(hours=hours)).group_by(bucket).order_by(bucket.desc())).all()
    items = []
    for hour, total, errors, slow, partners in rows:
        errors, slow = int(errors or 0), int(slow or 0)
        rate = errors / total if total else 0.0
        level = "OUTAGE" if total >= 10 and rate >= OUTAGE else "DEGRADED" if errors and rate >= DEGRADED else "OK"
        start = hour if isinstance(hour, datetime) else datetime.fromisoformat(str(hour))
        start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        if view == "PROBLEMS" and level == "OK":
            continue
        items.append({"id": start.isoformat(), "hour": start, "requests": int(total), "server_errors": errors, "error_rate": rate,
                      "slow": slow, "partners": int(partners), "level": level})
    levels = Counter(item["level"] for item in items)
    current = next((item for item in items if item["hour"] >= _now() - timedelta(hours=1)), None)
    summary = [console._tile("Right now", (current or {}).get("level", "OK").title(),
                             f"{(current or {}).get('server_errors', 0)} server errors this hour",
                             {"OUTAGE": "danger", "DEGRADED": "warning"}.get((current or {}).get("level"))),
               console._tile("Outage hours", levels.get("OUTAGE", 0), f"in the last {hours} h", "danger" if levels.get("OUTAGE") else None),
               console._tile("Degraded hours", levels.get("DEGRADED", 0), f"in the last {hours} h",
                             "warning" if levels.get("DEGRADED") else None)]
    total, errors = sum(int(row[1]) for row in rows), sum(int(row[2] or 0) for row in rows)
    summary.append(console._tile("Error rate", f"{errors / total:.2%}" if total else None, f"{total:,} requests in {hours} h"))
    return _list(items, summary)
