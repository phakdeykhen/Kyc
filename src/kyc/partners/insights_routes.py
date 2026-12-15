"""Partner API logs (`/api/partner/logs`) and usage (`/api/partner/usage`)."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query

from kyc.partners import insights
from kyc.partners.auth import PartnerPortal

router = APIRouter(prefix="/api/partner", tags=["partner portal"])
EnvironmentName = Literal["SANDBOX", "PRODUCTION"]


@router.get("/logs")
def logs(portal: PartnerPortal, environment: EnvironmentName = "SANDBOX",
         status: Annotated[str | None, Query(pattern=r"^(success|error|2xx|3xx|4xx|5xx)$")] = None,
         method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] | None = None,
         endpoint: Annotated[str | None, Query(min_length=1, max_length=160)] = None,
         request_id: UUID | None = None,
         since: Annotated[date | None, Query(alias="from")] = None,
         until: Annotated[date | None, Query(alias="to")] = None,
         page: Annotated[int, Query(ge=1, le=10_000)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 50):
    portal.require("logs:read")
    return insights.search_logs(portal.db, portal.actor.partner_id, environment, status=status, method=method,
                                endpoint=endpoint, request_id=request_id, since=since, until=until,
                                page=page, page_size=page_size)


@router.get("/logs/{log_id}")
def log_detail(log_id: UUID, portal: PartnerPortal):
    portal.require("logs:read")
    return insights.get_log(portal.db, portal.actor.partner_id, log_id)


@router.get("/usage")
def usage(portal: PartnerPortal, environment: EnvironmentName = "SANDBOX"):
    portal.require("usage:read")
    return insights.usage_report(portal.db, portal.actor.partner_id, environment)
