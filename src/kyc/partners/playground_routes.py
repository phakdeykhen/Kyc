"""Sandbox testing playground routes (`/api/partner/playground`). Sandbox only, never production."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kyc.domain.enums import DocumentType
from kyc.partners import playground
from kyc.partners.auth import PartnerPortal

router = APIRouter(prefix="/api/partner/playground", tags=["partner portal"])
SessionKind = Literal["OCR", "MRZ", "FACE_MATCH", "LIVENESS", "FULL"]
RunKind = Literal["OCR", "MRZ", "FACE_MATCH", "LIVENESS", "FULL", "NFC"]
APPLICANT_DOCUMENTS = ("PASSPORT", "NATIONAL_ID", "DRIVING_LICENCE", "RESIDENCE_PERMIT")


class TestApplicant(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    full_name: str = Field(min_length=2, max_length=120)
    date_of_birth: date
    gender: Literal["M", "F", "X"] | None = None
    nationality: str = Field(min_length=3, max_length=3, description="ISO 3166 alpha-3, or UTO (ICAO specimen state)")
    document_type: Literal["PASSPORT", "NATIONAL_ID", "DRIVING_LICENCE", "RESIDENCE_PERMIT"]
    document_number: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9<-]+$")
    expiry_date: date
    test_email: str | None = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    test_phone: str | None = Field(default=None, max_length=32, pattern=r"^\+?[0-9 ()-]{6,32}$")
    synthetic_data_confirmed: Literal[True] = Field(
        description="Confirms the data is synthetic, or explicitly authorised for testing; never real customer data.")

    @field_validator("nationality")
    @classmethod
    def _nationality(cls, value: str) -> str:
        if not value.isalpha():
            raise ValueError("Use a three-letter country code.")
        return value.upper()

    @model_validator(mode="after")
    def _dates(self):
        if self.date_of_birth >= date.today():
            raise ValueError("date_of_birth must be in the past.")
        if self.expiry_date <= self.date_of_birth:
            raise ValueError("expiry_date must be after date_of_birth.")
        return self

    def values(self) -> dict:
        return self.model_dump(exclude={"synthetic_data_confirmed"})


class SessionRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: SessionKind
    document_type: DocumentType
    country: str = Field(min_length=2, max_length=2)
    applicant_id: UUID | None = None


class NfcSimulation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Literal["GENUINE", "TAMPERED_DATA", "UNTRUSTED_ISSUER", "CLONED_CHIP", "NO_ACTIVE_AUTHENTICATION"] = "GENUINE"
    applicant_id: UUID | None = None


@router.get("/catalog")
def catalog(portal: PartnerPortal):
    portal.require("dashboard:read")
    return {"session_kinds": [{"kind": kind, "label": playground.KIND_LABELS[kind], "verification_level": level.value}
                              for kind, level in playground.SESSION_KINDS.items()],
            "document_types": [item.value for item in DocumentType], "applicant_document_types": list(APPLICANT_DOCUMENTS),
            "nfc_scenarios": [{"scenario": name, "description": text} for name, text in playground.NFC_SCENARIOS.items()],
            "face_match_thresholds": {"pass": portal.request.app.state.face_match_policy.pass_threshold,
                                      "fail": portal.request.app.state.face_match_policy.fail_threshold},
            "data_policy": "Use synthetic or explicitly authorised test data only. Sandbox results never touch production."}


@router.get("/applicants")
def list_applicants(portal: PartnerPortal):
    portal.require("dashboard:read")
    return {"items": playground.list_applicants(portal.db, portal.actor.partner_id)}


@router.get("/applicants/synthetic")
def synthetic_applicant(portal: PartnerPortal):
    """A random fictional applicant (ICAO specimen state UTO) to pre-fill the form; nothing is saved."""
    portal.require("playground:run")
    return playground.synthetic_applicant()


@router.post("/applicants", status_code=201)
def create_applicant(body: TestApplicant, portal: PartnerPortal):
    return playground.save_applicant(portal, body.values())


@router.put("/applicants/{applicant_id}")
def update_applicant(applicant_id: UUID, body: TestApplicant, portal: PartnerPortal):
    return playground.save_applicant(portal, body.values(), applicant_id)


@router.delete("/applicants/{applicant_id}")
def delete_applicant(applicant_id: UUID, portal: PartnerPortal):
    playground.delete_applicant(portal, applicant_id)
    return {"deleted": True}


@router.get("/runs")
def list_runs(portal: PartnerPortal, kind: RunKind | None = None,
              limit: Annotated[int, Query(ge=1, le=100)] = 50):
    portal.require("dashboard:read")
    return {"items": playground.list_runs(portal, kind, limit)}


@router.post("/runs", status_code=201)
def start_run(body: SessionRun, portal: PartnerPortal):
    """Start a real sandbox session; capture it with the returned client token in the hosted capture flow."""
    return playground.start_session_run(portal, body.kind, body.document_type, body.country.upper(), body.applicant_id)


@router.get("/runs/{run_id}")
def read_run(run_id: UUID, portal: PartnerPortal):
    portal.require("dashboard:read")
    row = playground.get_run(portal, run_id)
    return playground.refresh(portal, row) if portal.actor.partner_status == "ACTIVE" else playground.run_view(row)


@router.post("/runs/{run_id}/capture-token", status_code=201)
def capture_token(run_id: UUID, portal: PartnerPortal):
    return playground.new_capture_token(portal, run_id)


@router.post("/nfc-simulations", status_code=201)
def simulate_nfc(body: NfcSimulation, portal: PartnerPortal):
    """SIMULATED: verifies a synthetic chip signed by a fictional test PKI with the real chip verifier."""
    return playground.simulate_nfc(portal, body.scenario, body.applicant_id)
