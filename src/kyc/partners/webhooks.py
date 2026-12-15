"""Partner webhooks: the existing signed, retried outbox, managed per environment from the portal.

Endpoints are ordinary `webhook_endpoints` rows in the environment's organization, so signing
(HMAC-SHA256 over "<timestamp>.<body>"), retries with backoff, SSRF checks and the delivery log
are the production implementation. `partner_webhooks` adds the name, creator and environment;
`partner_webhook_deliveries` records who asked for a test or a retry. Signing secrets are shown
once (create and rotate) and are never listed.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
import sqlalchemy as sa

from kyc.api.dependencies import TenantContext
from kyc.db.models import WebhookAttempt, WebhookDelivery
from kyc.db.partner_models import PartnerWebhook, PartnerWebhookDelivery, PartnerWebhookEvent
from kyc.partners.context import enter_environment
from kyc.partners.service import audit, aware, environment_or_404
from kyc.services import webhooks as service
from kyc.webhooks.events import EVENT_TYPES

DELIVERY_STATUSES = ("PENDING", "DELIVERED", "ABANDONED")


def _tenant(organization_id: UUID, portal) -> TenantContext:
    return TenantContext(organization_id, actor_id=f"partner_user:{portal.actor.user_id}")


def _manage(portal, environment: str) -> None:
    portal.require_active()
    portal.require("webhooks:manage")
    if environment == "PRODUCTION":
        portal.require("keys:manage_live")


def view(meta: PartnerWebhook, endpoint) -> dict:
    base = service.endpoint_view(endpoint)
    return {"id": meta.id, "environment": meta.environment, "name": meta.name, "url": base["url"],
            "description": base["description"], "event_types": base["event_types"], "active": base["active"],
            "created_at": aware(meta.created_at), "disabled_at": base["disabled_at"],
            "consecutive_failures": base["consecutive_failures"],
            "previous_secret_expires_at": base["previous_secret_expires_at"]}


def _sync_events(db, meta: PartnerWebhook, event_types: list[str]) -> None:
    db.execute(sa.delete(PartnerWebhookEvent).where(PartnerWebhookEvent.partner_id == meta.partner_id,
                                                    PartnerWebhookEvent.partner_webhook_id == meta.id))
    db.add_all([PartnerWebhookEvent(partner_id=meta.partner_id, partner_webhook_id=meta.id, event_type=name)
                for name in sorted(set(event_types))])


def _get(portal, webhook_id: UUID, lock: bool = False):
    meta = portal.db.scalar(sa.select(PartnerWebhook).where(PartnerWebhook.partner_id == portal.actor.partner_id,
                                                            PartnerWebhook.id == webhook_id))
    if meta is None:
        raise HTTPException(404, detail="Webhook not found.")
    enter_environment(portal.db, meta.organization_id)
    return meta, service.get_endpoint(portal.db, meta.organization_id, meta.endpoint_id, lock=lock)


def list_webhooks(portal, environment: str) -> list[dict]:
    rows = portal.db.scalars(sa.select(PartnerWebhook).where(
        PartnerWebhook.partner_id == portal.actor.partner_id, PartnerWebhook.environment == environment,
        PartnerWebhook.deleted_at.is_(None)).order_by(PartnerWebhook.created_at)).all()
    if not rows:
        return []
    enter_environment(portal.db, rows[0].organization_id)
    return [view(row, service.get_endpoint(portal.db, row.organization_id, row.endpoint_id)) for row in rows]


def _allow_private(portal) -> bool:
    return portal.request.app.state.settings.webhook_allow_private_targets


def create(portal, environment: str, name: str, url: str, event_types: list[str], description: str | None) -> tuple[dict, str]:
    _manage(portal, environment)
    db, actor = portal.db, portal.actor
    env = environment_or_404(db, actor.partner_id, environment)
    if environment == "PRODUCTION" and not url.startswith("https://"):
        raise HTTPException(422, detail="url: production webhooks must use HTTPS.")
    enter_environment(db, env.organization_id)
    endpoint, secret = service.create_endpoint(db, _tenant(env.organization_id, portal), url, event_types, description,
                                               portal.request.app.state.webhook_cipher, _allow_private(portal),
                                               portal.request_id)
    meta = PartnerWebhook(partner_id=actor.partner_id, environment=environment, organization_id=env.organization_id,
                          endpoint_id=endpoint.id, name=name, created_by_user_id=actor.user_id)
    db.add(meta)
    db.flush()
    _sync_events(db, meta, endpoint.event_types)
    audit(db, actor.partner_id, "PARTNER_USER", actor.actor_id, "WEBHOOK_CREATED", request=portal.request,
          environment=environment, target_type="webhook", target_id=meta.id, events=sorted(endpoint.event_types))
    return view(meta, endpoint), secret


def update(portal, webhook_id: UUID, changes: dict) -> dict:
    meta, endpoint = _get(portal, webhook_id, lock=True)
    _manage(portal, meta.environment)
    if meta.deleted_at is not None:
        raise HTTPException(409, detail="This webhook was deleted; create a new one.")
    if "name" in changes:
        meta.name = changes.pop("name")
    if meta.environment == "PRODUCTION" and "url" in changes and not changes["url"].startswith("https://"):
        raise HTTPException(422, detail="url: production webhooks must use HTTPS.")
    if changes:
        endpoint = service.update_endpoint(portal.db, _tenant(meta.organization_id, portal), endpoint.id, changes,
                                           _allow_private(portal), portal.request_id)
    if "event_types" in changes:
        _sync_events(portal.db, meta, endpoint.event_types)
    audit(portal.db, meta.partner_id, "PARTNER_USER", portal.actor.actor_id, "WEBHOOK_UPDATED", request=portal.request,
          environment=meta.environment, target_type="webhook", target_id=meta.id, fields=sorted(changes) or ["name"])
    return view(meta, endpoint)


def delete(portal, webhook_id: UUID) -> dict:
    meta, endpoint = _get(portal, webhook_id, lock=True)
    _manage(portal, meta.environment)
    if meta.deleted_at is None:
        endpoint = service.delete_endpoint(portal.db, _tenant(meta.organization_id, portal), endpoint.id, portal.request_id)
        meta.deleted_at = datetime.now(timezone.utc)
        audit(portal.db, meta.partner_id, "PARTNER_USER", portal.actor.actor_id, "WEBHOOK_DELETED", request=portal.request,
              environment=meta.environment, target_type="webhook", target_id=meta.id)
    return view(meta, endpoint)


def rotate(portal, webhook_id: UUID, overlap_hours: int) -> tuple[dict, str]:
    meta, endpoint = _get(portal, webhook_id)
    _manage(portal, meta.environment)
    endpoint, secret = service.rotate_secret(portal.db, _tenant(meta.organization_id, portal), endpoint.id,
                                             portal.request.app.state.webhook_cipher, overlap_hours, portal.request_id)
    audit(portal.db, meta.partner_id, "PARTNER_USER", portal.actor.actor_id, "WEBHOOK_SECRET_ROTATED", request=portal.request,
          environment=meta.environment, target_type="webhook", target_id=meta.id, overlap_hours=overlap_hours)
    return view(meta, endpoint), secret


def _record(portal, meta: PartnerWebhook, delivery: WebhookDelivery, kind: str) -> None:
    existing = portal.db.scalar(sa.select(PartnerWebhookDelivery).where(PartnerWebhookDelivery.partner_id == meta.partner_id,
                                                                        PartnerWebhookDelivery.delivery_id == delivery.id))
    if existing is None:
        portal.db.add(PartnerWebhookDelivery(partner_id=meta.partner_id, environment=meta.environment, partner_webhook_id=meta.id,
                                             delivery_id=delivery.id, event_type=delivery.event_type, kind=kind,
                                             requested_by_user_id=portal.actor.user_id))


def send_test(portal, webhook_id: UUID) -> dict:
    meta, endpoint = _get(portal, webhook_id)
    _manage(portal, meta.environment)
    delivery = service.send_test(portal.db, _tenant(meta.organization_id, portal), endpoint.id, portal.request_id)
    _record(portal, meta, delivery, "TEST")
    audit(portal.db, meta.partner_id, "PARTNER_USER", portal.actor.actor_id, "WEBHOOK_TEST_SENT", request=portal.request,
          environment=meta.environment, target_type="webhook", target_id=meta.id)
    return delivery_view(delivery, {delivery.id: "TEST"})


def retry(portal, webhook_id: UUID, delivery_id: UUID) -> dict:
    meta, endpoint = _get(portal, webhook_id)
    _manage(portal, meta.environment)
    delivery = service.redeliver(portal.db, _tenant(meta.organization_id, portal), endpoint.id, delivery_id, portal.request_id)
    _record(portal, meta, delivery, "RETRY")
    audit(portal.db, meta.partner_id, "PARTNER_USER", portal.actor.actor_id, "WEBHOOK_RETRY_REQUESTED", request=portal.request,
          environment=meta.environment, target_type="webhook", target_id=meta.id, delivery_id=str(delivery.id))
    return delivery_view(delivery, {delivery.id: "RETRY"})


def delivery_view(row: WebhookDelivery, kinds: dict) -> dict:
    # The payload is never returned: it can carry session identifiers the portal does not need.
    return service.delivery_view(row) | {"kind": kinds.get(row.id, "EVENT")}


def deliveries(portal, webhook_id: UUID, status: str | None, limit: int) -> list[dict]:
    portal.require("webhooks:read")
    meta, endpoint = _get(portal, webhook_id)
    rows = service.list_deliveries(portal.db, meta.organization_id, endpoint.id, status, limit)
    kinds = dict(portal.db.execute(sa.select(PartnerWebhookDelivery.delivery_id, PartnerWebhookDelivery.kind).where(
        PartnerWebhookDelivery.partner_id == meta.partner_id, PartnerWebhookDelivery.partner_webhook_id == meta.id,
        PartnerWebhookDelivery.delivery_id.in_([row.id for row in rows]))).all()) if rows else {}
    return [delivery_view(row, kinds) for row in rows]


def attempts(portal, webhook_id: UUID, delivery_id: UUID) -> list[dict]:
    portal.require("webhooks:read")
    meta, endpoint = _get(portal, webhook_id)
    delivery = portal.db.scalar(sa.select(WebhookDelivery).where(WebhookDelivery.organization_id == meta.organization_id,
                                                                 WebhookDelivery.endpoint_id == endpoint.id,
                                                                 WebhookDelivery.id == delivery_id))
    if delivery is None:
        raise HTTPException(404, detail="Delivery not found.")
    rows = portal.db.scalars(sa.select(WebhookAttempt).where(WebhookAttempt.organization_id == meta.organization_id,
                                                             WebhookAttempt.delivery_id == delivery_id)
                             .order_by(WebhookAttempt.created_at.desc()).limit(100))
    return [{"attempt_number": row.attempt_number, "status_code": row.status_code, "error": row.error,
             "created_at": aware(row.created_at)} for row in rows]


def event_catalog() -> list[dict]:
    return [{"type": name, "description": text} for name, text in EVENT_TYPES.items()]
