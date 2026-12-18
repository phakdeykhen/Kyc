"""Partner API request logs, daily usage counters and quota enforcement.

Every `/v1` request made in a partner environment's organization is recorded after the
response: method, route template (never the raw path, which can hold identifiers), status,
latency, the key's display prefix, the reason code and a coarse client network. Request and
response bodies, secrets, document images and biometric data are never read or stored.

Quotas (daily, monthly, per-minute and enabled services) are enforced when a partner API key
authenticates. Capture calls made with a session client token are logged and counted but not
refused for quota, so a person already in a verification is not cut off mid-flow. Liveness
guidance frames and the device's status reads are logged only (see `counted`).
"""

from datetime import date, datetime, timedelta, timezone
import logging
import re
import threading
import time
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.db.models import Organization
from kyc.db.partner_models import PartnerApiLog, PartnerQuota, PartnerUsage
from kyc.partners.context import set_partner, set_platform
from kyc.partners.dashboard import TOTAL, month_start
from kyc.tenancy.keys import CLIENT_TOKEN_PREFIX, display_prefix

log = logging.getLogger("kyc.partners.usage")

SERVICES = (("FACE_RECOGNITION", re.compile(r"^/v1/face-recognition/(sessions|history|partner-capabilities)")),
            ("DOCUMENT", re.compile(r"^/v1/kyc/[^/]+/documents")), ("FACE_MATCH", re.compile(r"^/v1/kyc/[^/]+/selfie$")),
            ("LIVENESS", re.compile(r"^/v1/kyc/[^/]+/liveness")), ("NFC", re.compile(r"^/v1/kyc/[^/]+/nfc")),
            ("DECISION", re.compile(r"^/v1/kyc/[^/]+/verify$")), ("SESSION", re.compile(r"^/v1/kyc/sessions$")),
            ("RESULTS", re.compile(r"^/v1/kyc/[^/]+/(result|government-verification)$")),
            ("WEBHOOKS", re.compile(r"^/v1/webhooks")), ("SESSION", re.compile(r"^/v1/kyc/")))
# Which registration services a call needs (any one of them).
SERVICE_REQUIREMENTS = {"DOCUMENT": {"OCR", "MRZ"}, "FACE_MATCH": {"FACE_MATCH"}, "LIVENESS": {"LIVENESS"}, "NFC": {"NFC"},
                        "FACE_RECOGNITION": {"FACE_RECOGNITION"}}
ERROR_MESSAGES = {400: "Bad request", 401: "Not authenticated", 403: "Not allowed", 404: "Not found", 409: "Conflict",
                  411: "Length required", 413: "Upload too large", 415: "Unsupported media type", 422: "Validation failed",
                  429: "Rate or quota limit reached", 500: "Internal error", 503: "Temporarily unavailable"}
CACHE_SECONDS = 60
# Calls refused for quota or rate are logged but not counted: a refusal must not use up the quota.
UNCOUNTED_REASONS = {"DAILY_QUOTA_EXCEEDED", "MONTHLY_QUOTA_EXCEEDED", "RATE_LIMITED"}
# Per-frame liveness and document guidance (≈90 calls a minute while a camera is open) and the capture
# device's own status polling are steps inside one verification, not requests the partner makes.
# They are logged but not counted, or a couple of liveness runs would use up a sandbox day.
UNCOUNTED_ROUTE = re.compile(r"/(liveness|documents)/guide$|/capture-(status|context)$|^/v1/face-recognition/sessions/[^/]+/preview$")


def counted(route: str, method: str, bearer: bool) -> bool:
    if UNCOUNTED_ROUTE.search(route):
        return False
    return not (bearer and method.upper() in ("GET", "HEAD"))


def service_for(path: str) -> str:
    for name, pattern in SERVICES:
        if pattern.search(path):
            return name
    return "OTHER"


class PartnerDirectory:
    """organization_id -> (partner_id, environment), cached briefly; most organizations are not partners."""

    def __init__(self):
        self._items: dict[UUID, tuple[float, tuple[UUID, str] | None]] = {}
        self._lock = threading.Lock()

    def lookup(self, factory, organization_id: UUID) -> tuple[UUID, str] | None:
        now = time.monotonic()
        with self._lock:
            cached = self._items.get(organization_id)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]
        from kyc.db.session import set_tenant
        with factory() as db, db.begin():
            set_tenant(db, organization_id)
            row = db.execute(sa.select(Organization.partner_id, Organization.environment)
                             .where(Organization.id == organization_id)).first()
        value = (row.partner_id, row.environment) if row and row.partner_id else None
        with self._lock:
            if len(self._items) > 10000:
                self._items.clear()
            self._items[organization_id] = (now, value)
        return value


def _bump(db: Session, partner_id: UUID, environment: str, day: date, metric: str, success: bool) -> None:
    values = {"requests": 1, "successes": int(success), "errors": int(not success)}
    dialect = db.get_bind().dialect.name
    if dialect in ("postgresql", "sqlite"):
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        table = PartnerUsage.__table__
        statement = insert(table).values(id=uuid4(), partner_id=partner_id, environment=environment,
                                         day=day, metric=metric, created_at=datetime.now(timezone.utc), **values)
        db.execute(statement.on_conflict_do_update(
            index_elements=["partner_id", "environment", "day", "metric"],
            set_={name: getattr(table.c, name) + value for name, value in values.items()}))
        return
    row = db.scalar(sa.select(PartnerUsage).where(PartnerUsage.partner_id == partner_id, PartnerUsage.environment == environment,
                                                  PartnerUsage.day == day, PartnerUsage.metric == metric).with_for_update())
    if row is None:
        db.add(PartnerUsage(partner_id=partner_id, environment=environment, day=day, metric=metric, **values))
    else:
        for name, value in values.items():
            setattr(row, name, getattr(row, name) + value)


def record(state, *, organization_id: UUID, request_id: UUID, method: str, path: str, route: str, status_code: int,
           elapsed_ms: int, api_key: str | None, bearer: bool, reason: str | None, client: str | None,
           source: str = "API") -> bool:
    """Write one log row and the usage counters; returns False when the organization is not a partner's."""
    owner = state.partner_directory.lookup(state.session_factory, organization_id)
    if owner is None:
        return False
    partner_id, environment = owner
    service = service_for(path)
    success = status_code < 400
    credential = "api_key" if api_key else "session_client_token" if bearer else "none"
    prefix = display_prefix(api_key) if api_key and api_key.startswith("kyc_") else None
    now = datetime.now(timezone.utc)
    with state.session_factory() as db, db.begin():
        set_partner(db, partner_id)
        db.add(PartnerApiLog(partner_id=partner_id, environment=environment, request_id=request_id, method=method[:8],
                             endpoint=route[:160], status_code=status_code, response_time_ms=max(0, elapsed_ms),
                             error_code=(reason or (f"HTTP_{status_code}" if not success else None)),
                             error_message=None if success else ERROR_MESSAGES.get(status_code, "Request failed"),
                             api_key_prefix=prefix, service=service, source=source,
                             details={"credential": credential, "client_network": client}))
        if reason not in UNCOUNTED_REASONS and counted(route, method, bearer and not api_key):
            for metric in (TOTAL, f"service:{service}"):
                _bump(db, partner_id, environment, now.date(), metric, success)
    return True


class QuotaRefusal(Exception):
    def __init__(self, status: int, reason: str, detail: str, retry_after: int | None = None):
        super().__init__(detail)
        self.status, self.reason, self.detail, self.retry_after = status, reason, detail, retry_after


def enforce(db: Session, organization: Organization, path: str, key_rate_limit: int) -> int:
    """Raise QuotaRefusal when a partner key may not make this call; returns the effective per-minute limit."""
    set_partner(db, organization.partner_id)
    quota = db.scalar(sa.select(PartnerQuota).where(PartnerQuota.partner_id == organization.partner_id,
                                                    PartnerQuota.environment == organization.environment))
    if quota is None:
        return key_rate_limit
    needs = SERVICE_REQUIREMENTS.get(service_for(path))
    if needs and not needs & set(quota.allowed_services or []):
        raise QuotaRefusal(403, "SERVICE_NOT_ENABLED",
                           f"{' or '.join(sorted(needs))} is not enabled for this environment. Contact support to enable it.")
    today = datetime.now(timezone.utc).date()
    rows = dict(db.execute(sa.select(PartnerUsage.day, PartnerUsage.requests).where(
        PartnerUsage.partner_id == organization.partner_id, PartnerUsage.environment == organization.environment,
        PartnerUsage.metric == TOTAL, PartnerUsage.day >= month_start(today), PartnerUsage.day <= today)).all())
    if rows.get(today, 0) >= quota.daily_limit:
        tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        raise QuotaRefusal(429, "DAILY_QUOTA_EXCEEDED", "The daily request limit for this environment is reached.",
                           int((tomorrow - datetime.now(timezone.utc)).total_seconds()) + 1)
    if sum(rows.values()) >= quota.monthly_quota:
        raise QuotaRefusal(429, "MONTHLY_QUOTA_EXCEEDED", "The monthly request quota for this environment is reached.")
    return min(key_rate_limit, quota.requests_per_minute)


def credential_headers(request) -> tuple[str | None, bool]:
    api_key = request.headers.get("x-api-key")
    bearer = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip().startswith(CLIENT_TOKEN_PREFIX)
    return api_key, bearer


def purge_logs(factory, older_than_days: int) -> int:
    """Log retention: delete every partner's request logs older than the retention period."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
    with factory() as db, db.begin():
        set_platform(db)
        return db.execute(sa.delete(PartnerApiLog).where(PartnerApiLog.created_at < cutoff)).rowcount or 0
