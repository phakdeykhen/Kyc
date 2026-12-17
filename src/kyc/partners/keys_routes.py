"""Partner API key routes (`/api/partner/api-keys`). Secrets appear only in create and rotate responses."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, field_validator

from kyc.partners import keys
from kyc.partners.auth import PartnerPortal

router = APIRouter(prefix="/api/partner/api-keys", tags=["partner portal"])
EnvironmentName = Literal["SANDBOX", "PRODUCTION"]


class KeyCreate(BaseModel):
    environment: EnvironmentName
    name: str = Field(min_length=1, max_length=80)
    permissions: list[str] = Field(default_factory=lambda: list(keys.DEFAULT_SCOPES), max_length=len(keys.PARTNER_SCOPES))
    expires_in_days: int | None = Field(default=None, ge=1, le=730)
    allowed_cidrs: list[str] | None = Field(default=None, max_length=50)
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    application_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Give the key a name.")
        return value


class KeyRotate(BaseModel):
    grace_hours: int = Field(default=0, ge=0, le=72)


NO_STORE = "The secret is shown only in this response. Store it now; it cannot be shown again."


@router.get("")
def list_api_keys(portal: PartnerPortal, environment: Annotated[EnvironmentName, Query()] = "SANDBOX"):
    portal.require("keys:read")
    return {"environment": environment, "items": keys.list_keys(portal.db, portal.actor.partner_id, environment)}


@router.get("/scopes")
def api_key_scopes(portal: PartnerPortal):
    portal.require("keys:read")
    return {"scopes": keys.scope_catalog()}


@router.post("", status_code=201)
def create_api_key(body: KeyCreate, portal: PartnerPortal):
    view, secret = keys.create(portal, body.environment, body.name, body.permissions, body.expires_in_days,
                               body.allowed_cidrs, body.rate_limit_per_minute, application_id=body.application_id)
    return {"key": view, "secret": secret, "notice": NO_STORE}


@router.get("/{key_id}/usage")
def api_key_usage(key_id: UUID, portal: PartnerPortal):
    return keys.usage_history(portal, key_id)


@router.post("/{key_id}/rotate", status_code=201)
def rotate_api_key(key_id: UUID, body: KeyRotate, portal: PartnerPortal):
    view, secret, previous = keys.rotate(portal, key_id, body.grace_hours)
    return {"key": view, "secret": secret, "previous": previous, "notice": NO_STORE}


@router.delete("/{key_id}")
def revoke_api_key(key_id: UUID, portal: PartnerPortal):
    return {"key": keys.revoke(portal, key_id)}
