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
                       decision: Annotated[str | None, Query(max_length=16)] = None,
                       application_id: UUID | None = None,
                       document_type: Annotated[str | None, Query(max_length=40)] = None,
                       date_from: Annotated[date | None, Query(alias="from")] = None,
                       date_to: Annotated[date | None, Query(alias="to")] = None,
                       page: Annotated[int, Query(ge=1, le=10_000)] = 1,
                       page_size: Annotated[int, Query(ge=1, le=100)] = 25,
                       identity_verification_status: Annotated[str | None, Query(max_length=32)] = None,
                       partner_acceptance_status: Annotated[str | None, Query(max_length=16)] = None):
    """Search by reference ID (your user_id) or session ID; filter by application, status, decision, document type and date.

    `identity_verification_status` filters on the OPS identity result; `partner_acceptance_status` on your own
    customer acceptance (NOT_REVIEWED, APPROVED, REJECTED, ON_HOLD, or PENDING: verified and awaiting your decision).
    """
    return verifications.list_verifications(portal, environment, search, status, document_type, date_from, date_to,
                                            page, page_size, application_id=application_id, decision=decision,
                                            identity=identity_verification_status, acceptance=partner_acceptance_status)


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


@verifications_router.get("/{session_id}/report.pdf")
def verification_pdf_report(session_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    """Download the verification report as PDF. Needs verifications:report; audited."""
    pdf_bytes = verifications.pdf_report(portal, environment, session_id)
    return Response(pdf_bytes, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="verification-{session_id}.pdf"',
                             "Cache-Control": "no-store"})


@verifications_router.post("/{session_id}/cancel")
def cancel_verification(session_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    return verifications.cancel_verification(portal, environment, session_id)


@verifications_router.post("/{session_id}/retry", status_code=201)
def retry_verification(session_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    """Start a new verification attempt linked to the original session without overwriting prior evidence."""
    return verifications.start_retry_attempt(portal, environment, session_id)


@verifications_router.get("/{session_id}/acceptance")
def verification_acceptance(session_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    """Your customer acceptance status and history for this verification, with the decisions you may record."""
    return verifications.acceptance(portal, environment, session_id)


@verifications_router.post("/{session_id}/acceptance", status_code=201)
def decide_verification_acceptance(session_id: UUID, body: verifications.AcceptanceDecision, portal: PartnerPortal,
                                   environment: Env = "SANDBOX"):
    """Approve, reject or hold the customer for your business (needs customers:accept; audited).

    This is your own acceptance record. It never changes the OPS identity verification status.
    """
    return verifications.decide_acceptance(portal, environment, session_id, body)


@verifications_router.post("/{session_id}/issues", status_code=201)
def submit_verification_issue(session_id: UUID, body: verifications.SupportIssueCreate, portal: PartnerPortal,
                              environment: Env = "SANDBOX"):
    return verifications.submit_issue(portal, environment, session_id, body)


@applications_router.get("")
def list_applications(portal: PartnerPortal, environment: Env = "SANDBOX"):
    return applications.list_applications(portal, environment)


@applications_router.get("/{application_id}")
def application_detail(application_id: UUID, portal: PartnerPortal, environment: Env = "SANDBOX"):
    return applications.detail(portal, environment, application_id)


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
