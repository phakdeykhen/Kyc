"""Go Live routes: the partner's request (`/api/partner/go-live`) and the superadmin review (`/api/admin/go-live`)."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query

from kyc.partners import golive
from kyc.partners.auth import PartnerPortal, Superadmin

partner_router = APIRouter(prefix="/api/partner/go-live", tags=["partner portal"])
admin_router = APIRouter(prefix="/api/admin/go-live", tags=["partner administration"])


@partner_router.get("")
def go_live_overview(portal: PartnerPortal):
    """Production status, the sandbox readiness checklist and the latest request."""
    portal.require("golive:manage")
    portal.require_active()
    return golive.overview(portal.db, portal.actor.partner_id, portal.actor.user_id)


@partner_router.post("", status_code=201)
def submit_go_live(body: golive.GoLiveSubmission, portal: PartnerPortal):
    portal.require("golive:manage")
    portal.require_active()
    row = golive.submit(portal.db, portal.actor.partner_id, portal.actor.user_id, portal.actor.actor_id,
                        body, portal.request)
    return golive.request_view(row)


@admin_router.get("")
def go_live_requests(admin: Superadmin, status: Literal["SUBMITTED", "UNDER_REVIEW", "APPROVED", "REJECTED"] | None = None,
                     page: Annotated[int, Query(ge=1, le=10_000)] = 1, page_size: Annotated[int, Query(ge=1, le=100)] = 25):
    return golive.admin_list(admin.db, status, page, page_size)


@admin_router.post("/{request_id}/approve")
def approve_go_live(request_id: UUID, body: golive.GoLiveDecision, admin: Superadmin):
    """Approve: the partner's PRODUCTION environment is created with production quotas."""
    row = golive.decide(admin.db, request_id, True, body.note, admin.request.app.state.settings,
                        admin.actor.actor_id, admin.request)
    return golive.request_view(row)


@admin_router.post("/{request_id}/reject")
def reject_go_live(request_id: UUID, body: golive.GoLiveDecision, admin: Superadmin):
    row = golive.decide(admin.db, request_id, False, body.note, admin.request.app.state.settings,
                        admin.actor.actor_id, admin.request)
    return golive.request_view(row)
