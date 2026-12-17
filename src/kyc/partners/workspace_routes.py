"""Partner portal: verification management (`/api/partner/verifications`) and applications (`/api/partner/applications`)."""

from datetime import date
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response

from kyc.partners import applications, verifications
from kyc.partners.auth import PartnerPortal

verifications_router = APIRouter(prefix="/api/partner/verifications", tags=["partner portal"])
applications_router = APIRouter(prefix="/api/partner/applications", tags=["partner portal"])
EnvironmentName = Literal["SANDBOX", "PRODUCTION"]
Env = Annotated[EnvironmentName, Query()]


@verifications_router.get("")
def list_verifications(portal: PartnerPortal, environment: Env = "SANDBOX",
                       search: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
                       status: Annotated[str | None, Query(max_length=32)] = None,
                       document_type: Annotated[str | None, Query(max_length=40)] = None,
                       date_from: Annotated[date | None, Query(alias="from")] = None,
                       date_to: Annotated[date | None, Query(alias="to")] = None,
                       page: Annotated[int, Query(ge=1, le=10_000)] = 1,
                       page_size: Annotated[int, Query(ge=1, le=100)] = 25):
    """Search by reference ID (your user_id) or session ID; filter by status, document type and date."""
    return verifications.list_verifications(portal, environment, search, status, document_type, date_from, date_to,
                                            page, page_size)


@verifications_router.get("/{session_id}")
def verification_detail(session_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    return verifications.detail(portal, environment, session_id)


@verifications_router.get("/{session_id}/report")
def verification_report(session_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    """Download the full verification report (identity included). Needs verifications:report; audited."""
    body = verifications.report(portal, environment, session_id)
    return Response(json.dumps(body, indent=2, default=str), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="verification-{session_id}.json"',
                             "Cache-Control": "no-store"})


@applications_router.get("")
def list_applications(portal: PartnerPortal, environment: Env = "SANDBOX"):
    return applications.list_applications(portal, environment)


@applications_router.post("", status_code=201)
def create_application(body: applications.ApplicationSettings, portal: PartnerPortal, environment: Env = "SANDBOX"):
    return applications.create(portal, environment, body)


@applications_router.put("/{application_id}")
def update_application(application_id: UUID, body: applications.ApplicationSettings, portal: PartnerPortal,
                       environment: Env = "SANDBOX"):
    return applications.update(portal, environment, application_id, body)


@applications_router.post("/{application_id}/disable")
def disable_application(application_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    return applications.set_active(portal, environment, application_id, False)


@applications_router.post("/{application_id}/enable")
def enable_application(application_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    return applications.set_active(portal, environment, application_id, True)


@applications_router.get("/{application_id}/credentials")
def application_credentials(application_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    return applications.credentials(portal, environment, application_id)


@applications_router.post("/{application_id}/credentials", status_code=201)
def create_application_credential(application_id: UUID, body: applications.CredentialRequest, portal: PartnerPortal,
                                  environment: Env = "SANDBOX"):
    return applications.create_credential(portal, environment, application_id, body)


@applications_router.delete("/{application_id}/credentials/{credential_id}")
def revoke_application_credential(application_id: UUID, credential_id: UUID, portal: PartnerPortal,
                                  environment: Env = "SANDBOX"):
    return applications.revoke_credential(portal, environment, application_id, credential_id)
