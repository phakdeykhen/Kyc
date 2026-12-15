"""Partner API request logs, usage reports and quota administration.

Log rows hold metadata only (see kyc.partners.usage); nothing here can return a request
or response body, a secret or identity data, because none of it is stored.
"""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import Organization
from kyc.db.partner_models import Partner, PartnerApiLog, PartnerQuota
from kyc.partners import service
from kyc.partners.context import enter_environment
from kyc.partners.dashboard import TOTAL, month_start, month_usage, quota_for, series, usage_rows

MAX_RANGE_DAYS = 92


def log_view(row: PartnerApiLog, full: bool = False) -> dict:
    view = {"id": row.id, "request_id": row.request_id, "environment": row.environment, "method": row.method,
            "endpoint": row.endpoint, "status_code": row.status_code, "response_time_ms": row.response_time_ms,
            "error_code": row.error_code, "service": row.service, "source": row.source,
            "api_key_prefix": row.api_key_prefix, "created_at": service.aware(row.created_at)}
    if full:
        details = row.details or {}
        view |= {"error_message": row.error_message, "credential": details.get("credential"),
                 "client_network": details.get("client_network")}
    return view


def search_logs(db: Session, partner_id: UUID, environment: str, *, status: str | None, method: str | None,
                endpoint: str | None, request_id: UUID | None, since: date | None, until: date | None,
                page: int, page_size: int) -> dict:
    today = datetime.now(timezone.utc).date()
    until = until or today
    since = since or until - timedelta(days=6)
    if since > until:
        raise HTTPException(422, detail="from must not be after to.")
    if (until - since).days >= MAX_RANGE_DAYS:
        raise HTTPException(422, detail=f"Search at most {MAX_RANGE_DAYS} days at a time.")
    query = sa.select(PartnerApiLog).where(
        PartnerApiLog.partner_id == partner_id, PartnerApiLog.environment == environment,
        PartnerApiLog.created_at >= datetime.combine(since, time.min, tzinfo=timezone.utc),
        PartnerApiLog.created_at < datetime.combine(until + timedelta(days=1), time.min, tzinfo=timezone.utc))
    if request_id is not None:
        query = query.where(PartnerApiLog.request_id == request_id)
    if method:
        query = query.where(PartnerApiLog.method == method)
    if endpoint:
        escaped = endpoint.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(PartnerApiLog.endpoint.like(f"%{escaped}%", escape="\\"))
    if status == "success":
        query = query.where(PartnerApiLog.status_code < 400)
    elif status == "error":
        query = query.where(PartnerApiLog.status_code >= 400)
    elif status:
        floor = int(status[0]) * 100
        query = query.where(PartnerApiLog.status_code >= floor, PartnerApiLog.status_code < floor + 100)
    total = db.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(PartnerApiLog.created_at.desc(), PartnerApiLog.id)
                      .offset((page - 1) * page_size).limit(page_size)).all()
    endpoints = db.scalars(sa.select(PartnerApiLog.endpoint).where(
        PartnerApiLog.partner_id == partner_id, PartnerApiLog.environment == environment)
        .group_by(PartnerApiLog.endpoint).order_by(PartnerApiLog.endpoint).limit(100)).all()
    return {"environment": environment, "from": since, "to": until, "page": page, "page_size": page_size,
            "total": int(total), "items": [log_view(row) for row in rows], "endpoints": list(endpoints)}


def get_log(db: Session, partner_id: UUID, log_id: UUID) -> dict:
    row = db.scalar(sa.select(PartnerApiLog).where(PartnerApiLog.id == log_id, PartnerApiLog.partner_id == partner_id))
    if row is None:
        raise HTTPException(404, detail="Log entry not found.")
    return log_view(row, full=True)


def quota_view(quota: PartnerQuota | None) -> dict | None:
    if quota is None:
        return None
    return {"monthly_quota": quota.monthly_quota, "daily_limit": quota.daily_limit,
            "requests_per_minute": quota.requests_per_minute, "allowed_services": sorted(quota.allowed_services or []),
            "updated_at": service.aware(quota.updated_at)}


def usage_report(db: Session, partner_id: UUID, environment: str) -> dict:
    today = datetime.now(timezone.utc).date()
    quota = quota_for(db, partner_id, environment)
    used_month = month_usage(db, partner_id, environment, today)
    rows = usage_rows(db, partner_id, environment, today - timedelta(days=29), today)
    today_row = next((row for row in rows if row.metric == TOTAL and row.day == today), None)
    services: dict[str, dict] = defaultdict(lambda: {"requests": 0, "successes": 0, "errors": 0})
    month_services: dict[str, int] = defaultdict(int)
    for row in rows:
        if row.metric.startswith("service:"):
            name = row.metric.removeprefix("service:")
            for field in ("requests", "successes", "errors"):
                services[name][field] += getattr(row, field)
            if row.day >= month_start(today):
                month_services[name] += row.requests
    used_today = today_row.requests if today_row else 0

    def meter(used: int, limit: int | None) -> dict:
        return {"used": used, "limit": limit, "remaining": None if limit is None else max(limit - used, 0),
                "ratio": None if not limit else round(min(used / limit, 1), 4)}

    tomorrow = datetime.combine(today + timedelta(days=1), time.min, tzinfo=timezone.utc)
    next_month = datetime.combine((month_start(today) + timedelta(days=32)).replace(day=1), time.min, tzinfo=timezone.utc)
    return {"environment": environment, "quota": quota_view(quota),
            "consumption": {"month": meter(used_month, quota.monthly_quota if quota else None) | {"resets_at": next_month},
                            "today": meter(used_today, quota.daily_limit if quota else None) | {"resets_at": tomorrow}},
            "services": [{"service": name, **values, "this_month": month_services.get(name, 0)}
                         for name, values in sorted(services.items())],
            "charts": series(db, partner_id, environment, today)}


def update_quota(db: Session, partner_id: UUID, environment: str, values: dict, actor_id: str, request) -> PartnerQuota:
    """Superadmin quota change. Takes effect on the next API call; audited with old and new values."""
    partner = db.get(Partner, partner_id)
    if partner is None:
        raise HTTPException(404, detail="Partner not found.")
    quota = quota_for(db, partner_id, environment)
    environment_row = service.environments(db, partner_id).get(environment)
    if quota is None or environment_row is None:
        raise HTTPException(404, detail="This partner has no such environment yet.")
    if values["daily_limit"] > values["monthly_quota"]:
        raise HTTPException(422, detail="daily_limit cannot exceed monthly_quota.")
    before = quota_view(quota)
    quota.monthly_quota, quota.daily_limit = values["monthly_quota"], values["daily_limit"]
    quota.requests_per_minute = values["requests_per_minute"]
    quota.allowed_services = sorted(set(values["allowed_services"]))
    quota.updated_by = actor_id
    enter_environment(db, environment_row.organization_id)
    organization = db.get(Organization, environment_row.organization_id)
    organization.daily_session_quota = values["daily_limit"]
    changed = [key for key in ("monthly_quota", "daily_limit", "requests_per_minute", "allowed_services")
               if before[key] != (sorted(set(values[key])) if key == "allowed_services" else values[key])]
    service.audit(db, partner_id, "PLATFORM_ADMIN", actor_id, "QUOTA_UPDATED", request=request, environment=environment,
                  target_type="quota", target_id=quota.id, changed=changed,
                  **{f"old_{key}": before[key] for key in changed}, **{f"new_{key}": values[key] for key in changed})
    db.flush()
    return quota
