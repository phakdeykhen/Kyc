"""Partner webhook routes (`/api/partner/webhooks`). Signing secrets appear only in create and rotate responses."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from kyc.partners import webhooks
from kyc.partners.auth import PartnerPortal
from kyc.webhooks.signing import DEFAULT_TOLERANCE_SECONDS, SIGNATURE_HEADER

router = APIRouter(prefix="/api/partner/webhooks", tags=["partner portal"])
EnvironmentName = Literal["SANDBOX", "PRODUCTION"]
SECRET_NOTICE = "The signing secret is shown only in this response. Store it now; it cannot be shown again."


class WebhookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    environment: EnvironmentName
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=8, max_length=2048, pattern=r"^https?://")
    event_types: list[str] = Field(min_length=1, max_length=20)
    description: str | None = Field(default=None, max_length=200)


class WebhookUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=8, max_length=2048, pattern=r"^https?://")
    event_types: list[str] | None = Field(default=None, min_length=1, max_length=20)
    description: str | None = Field(default=None, max_length=200)


class SecretRotate(BaseModel):
    overlap_hours: int = Field(default=24, ge=0, le=168)


@router.get("/events")
def event_catalog(portal: PartnerPortal):
    portal.require("webhooks:read")
    return {"events": webhooks.event_catalog(), "signature_header": SIGNATURE_HEADER,
            "tolerance_seconds": DEFAULT_TOLERANCE_SECONDS}


@router.get("")
def list_webhooks(portal: PartnerPortal, environment: EnvironmentName = "SANDBOX"):
    portal.require("webhooks:read")
    return {"environment": environment, "items": webhooks.list_webhooks(portal, environment)}


@router.post("", status_code=201)
def create_webhook(body: WebhookCreate, portal: PartnerPortal):
    view, secret = webhooks.create(portal, body.environment, body.name, body.url, body.event_types, body.description)
    return {"webhook": view, "signing_secret": secret, "notice": SECRET_NOTICE}


@router.patch("/{webhook_id}")
def update_webhook(webhook_id: UUID, body: WebhookUpdate, portal: PartnerPortal):
    return webhooks.update(portal, webhook_id, body.model_dump(exclude_unset=True))


@router.delete("/{webhook_id}")
def delete_webhook(webhook_id: UUID, portal: PartnerPortal):
    return webhooks.delete(portal, webhook_id)


@router.post("/{webhook_id}/rotate-secret", status_code=201)
def rotate_secret(webhook_id: UUID, body: SecretRotate, portal: PartnerPortal):
    view, secret = webhooks.rotate(portal, webhook_id, body.overlap_hours)
    return {"webhook": view, "signing_secret": secret, "notice": SECRET_NOTICE}


@router.post("/{webhook_id}/test", status_code=202)
def send_test(webhook_id: UUID, portal: PartnerPortal):
    return webhooks.send_test(portal, webhook_id)


@router.get("/{webhook_id}/deliveries")
def deliveries(webhook_id: UUID, portal: PartnerPortal,
               status: Literal["PENDING", "DELIVERED", "ABANDONED"] | None = None,
               limit: Annotated[int, Query(ge=1, le=200)] = 50):
    return {"items": webhooks.deliveries(portal, webhook_id, status, limit)}


@router.post("/{webhook_id}/deliveries/{delivery_id}/retry", status_code=202)
def retry(webhook_id: UUID, delivery_id: UUID, portal: PartnerPortal):
    return webhooks.retry(portal, webhook_id, delivery_id)


@router.get("/{webhook_id}/deliveries/{delivery_id}/attempts")
def attempts(webhook_id: UUID, delivery_id: UUID, portal: PartnerPortal):
    return {"items": webhooks.attempts(portal, webhook_id, delivery_id)}
