"""Sandbox testing playground.

Nothing here invents a result. There are two kinds of run:

* Session runs (OCR, MRZ, FACE_MATCH, LIVENESS, FULL) create a real KYC session in the
  partner's SANDBOX organization and hand back a session client token for the hosted
  capture flow. The production engines (document OCR and MRZ, face match, active liveness,
  risk engine) process the capture exactly as they would for an API integration, and the
  run reads the outcome from the session result. Identity fields are masked in responses
  and never copied into the run record.
* NFC runs are SIMULATED, because a browser cannot read a chip. A synthetic ePassport chip
  is built from a test applicant and signed by a fictional test PKI generated in memory for
  this run; the real chip verifier (Passive and Active Authentication) then checks it
  against a trust store holding only that fictional CSCA. The server's CSCA trust store is
  never touched, and the run is labelled simulated everywhere.
"""

from datetime import date, datetime, timezone
import os
import re
import secrets
import time
import unicodedata
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import ValidationError
import sqlalchemy as sa
from sqlalchemy.orm import Session

from kyc.api.dependencies import TenantContext
from kyc.api.schemas import SessionCreate
from kyc.db.partner_models import PartnerTestApplicant, PartnerTestVerification
from kyc.domain.enums import DocumentType, SessionStatus, VerificationLevel
from kyc.domain.state_machine import TERMINAL_STATUSES
from kyc.nfc import simulator
from kyc.nfc.trust import CSCATrustStore
from kyc.nfc.verify import verify_chip
from kyc.partners.context import enter_environment
from kyc.partners.service import audit, aware, environment_or_404
from kyc.services.results import NFC_CHECK, build_result
from kyc.services.sessions import create_session, get_session, issue_client_token

SESSION_KINDS = {"OCR": VerificationLevel.DOCUMENT_ONLY, "MRZ": VerificationLevel.DOCUMENT_ONLY,
                 "FACE_MATCH": VerificationLevel.DOCUMENT_FACE, "LIVENESS": VerificationLevel.DOCUMENT_FACE_LIVENESS,
                 "FULL": VerificationLevel.DOCUMENT_FACE_LIVENESS}
KIND_LABELS = {"OCR": "Document OCR", "MRZ": "MRZ reading", "FACE_MATCH": "Face match", "LIVENESS": "Liveness",
               "FULL": "Full KYC workflow", "NFC": "NFC chip (simulated)"}
NFC_SCENARIOS = {
    "GENUINE": "A genuine chip: valid signature chain, unchanged data, Active Authentication answered by the chip's own key.",
    "TAMPERED_DATA": "DG1 (the MRZ) was altered after the issuer signed the chip.",
    "UNTRUSTED_ISSUER": "Signed by a Document Signer whose CSCA is not in the trust store.",
    "CLONED_CHIP": "Data copied to another chip: Active Authentication is answered with a different key.",
    "NO_ACTIVE_AUTHENTICATION": "A chip without Active Authentication (no DG15).",
}
SESSION_ENGINE = "kyc-pipeline (sandbox session)"
NFC_ENGINE = "kyc.nfc.verify on a simulated chip (fictional test PKI)"
PROGRESS_STATUSES = {SessionStatus.CREATED, SessionStatus.DOCUMENT_REQUIRED, SessionStatus.DOCUMENT_PROCESSING,
                     SessionStatus.SELFIE_REQUIRED, SessionStatus.LIVENESS_REQUIRED, SessionStatus.NFC_REQUIRED,
                     SessionStatus.PROCESSING}
DECISIONS = {"PASS": "PASS", "REVIEW": "REVIEW", "FAIL": "FAIL", "NOT_APPLICABLE": "REVIEW", "UNAVAILABLE": "REVIEW"}


# --- Test applicants (synthetic data only) ---

def applicant_view(row: PartnerTestApplicant) -> dict:
    return {"id": row.id, "full_name": row.full_name, "date_of_birth": row.date_of_birth.isoformat(), "gender": row.gender,
            "nationality": row.nationality, "document_type": row.document_type, "document_number": row.document_number,
            "expiry_date": row.expiry_date.isoformat(), "test_email": row.test_email, "test_phone": row.test_phone,
            "created_at": aware(row.created_at), "environment": row.environment, "synthetic": True}


SURNAMES = ("SOK", "CHAN", "KEO", "LIM", "MEAS", "PICH", "SAN", "TEP", "VANN", "YIM")
GIVEN = ("SOPHEA", "DARA", "BOPHA", "VIBOL", "SREYMOM", "RITHY", "CHANTHA", "PISETH", "MALIS", "NARITH")


def synthetic_applicant() -> dict:
    """A fictional person. Utopia (UTO) is ICAO's specimen state, so the data can never be a real document."""
    rng = secrets.SystemRandom()
    birth = date(rng.randint(1960, 2004), rng.randint(1, 12), rng.randint(1, 28))
    expiry = date(date.today().year + rng.randint(1, 9), rng.randint(1, 12), rng.randint(1, 28))
    return {"full_name": f"{rng.choice(GIVEN)} {rng.choice(SURNAMES)}", "date_of_birth": birth.isoformat(),
            "gender": rng.choice(("M", "F")), "nationality": "UTO", "document_type": "PASSPORT",
            "document_number": "T" + "".join(rng.choice("0123456789") for _ in range(7)),
            "expiry_date": expiry.isoformat(), "test_email": None, "test_phone": None}


def list_applicants(db: Session, partner_id: UUID) -> list[dict]:
    rows = db.scalars(sa.select(PartnerTestApplicant).where(PartnerTestApplicant.partner_id == partner_id)
                      .order_by(PartnerTestApplicant.created_at.desc()).limit(500))
    return [applicant_view(row) for row in rows]


def _applicant(db: Session, partner_id: UUID, applicant_id: UUID) -> PartnerTestApplicant:
    row = db.scalar(sa.select(PartnerTestApplicant).where(PartnerTestApplicant.partner_id == partner_id,
                                                          PartnerTestApplicant.id == applicant_id))
    if row is None:
        raise HTTPException(404, detail="Test applicant not found.")
    return row


def _require_sandbox(portal) -> None:
    portal.require_active()
    portal.require("playground:run")
    environment_or_404(portal.db, portal.actor.partner_id, "SANDBOX")


def save_applicant(portal, values: dict, applicant_id: UUID | None = None) -> dict:
    _require_sandbox(portal)
    db, actor = portal.db, portal.actor
    if applicant_id is None:
        count = db.scalar(sa.select(sa.func.count()).select_from(PartnerTestApplicant)
                          .where(PartnerTestApplicant.partner_id == actor.partner_id))
        if count >= 500:
            raise HTTPException(409, detail="You have 500 test applicants. Delete some before adding more.")
        row = PartnerTestApplicant(partner_id=actor.partner_id, environment="SANDBOX", created_by_user_id=actor.user_id)
        db.add(row)
    else:
        row = _applicant(db, actor.partner_id, applicant_id)
    for field, value in values.items():
        setattr(row, field, value)
    db.flush()
    audit(db, actor.partner_id, "PARTNER_USER", actor.actor_id,
          "TEST_APPLICANT_CREATED" if applicant_id is None else "TEST_APPLICANT_UPDATED", request=portal.request,
          environment="SANDBOX", target_type="test_applicant", target_id=row.id)
    return applicant_view(row)


def delete_applicant(portal, applicant_id: UUID) -> None:
    _require_sandbox(portal)
    row = _applicant(portal.db, portal.actor.partner_id, applicant_id)
    portal.db.delete(row)
    audit(portal.db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "TEST_APPLICANT_DELETED",
          request=portal.request, environment="SANDBOX", target_type="test_applicant", target_id=applicant_id)


# --- Runs ---

def run_view(row: PartnerTestVerification) -> dict:
    return {"id": row.id, "kind": row.kind, "label": KIND_LABELS[row.kind], "status": row.status, "decision": row.decision,
            "simulated": row.simulated, "engine": row.engine, "applicant_id": row.applicant_id,
            "session_id": row.session_id, "organization_id": row.organization_id, "error_code": row.error_code,
            "processing_ms": row.processing_ms, "result": row.result or {}, "created_at": aware(row.created_at),
            "completed_at": aware(row.completed_at), "environment": "SANDBOX"}


def _tenant(organization_id: UUID, actor) -> TenantContext:
    return TenantContext(organization_id, actor_id=f"partner_user:{actor.user_id}")


def start_session_run(portal, kind: str, document_type: DocumentType, country: str, applicant_id: UUID | None) -> dict:
    """Create a real sandbox session and a client token for the hosted capture flow."""
    _require_sandbox(portal)
    db, actor = portal.db, portal.actor
    if applicant_id is not None:
        _applicant(db, actor.partner_id, applicant_id)
    env = environment_or_404(db, actor.partner_id, "SANDBOX")
    open_runs = db.scalar(sa.select(sa.func.count()).select_from(PartnerTestVerification).where(
        PartnerTestVerification.partner_id == actor.partner_id, PartnerTestVerification.status == "IN_PROGRESS"))
    if open_runs >= 20:
        raise HTTPException(409, detail="You have 20 runs in progress. Finish or let some expire first.")
    run_id = uuid4()
    try:
        body = SessionCreate(user_id=f"playground-{run_id}", country=country, expected_document_type=document_type,
                             verification_level=SESSION_KINDS[kind])
    except ValidationError as error:
        message = error.errors()[0]["msg"].removeprefix("Value error, ") if error.errors() else "Invalid document or country."
        raise HTTPException(422, detail=message) from None
    enter_environment(db, env.organization_id)
    tenant = _tenant(env.organization_id, actor)
    settings = portal.request.app.state.settings
    record, _ = create_session(db, tenant, body, settings.session_ttl_seconds, portal.request_id)
    token = issue_client_token(db, tenant, record, portal.request_id)
    row = PartnerTestVerification(id=run_id, partner_id=actor.partner_id, environment="SANDBOX", applicant_id=applicant_id,
                                  kind=kind, status="IN_PROGRESS", simulated=False, engine=SESSION_ENGINE,
                                  result={"session_status": record.status.value, "verification_level": SESSION_KINDS[kind].value,
                                          "document_type": document_type.value, "country": country},
                                  organization_id=env.organization_id, session_id=record.id, created_by_user_id=actor.user_id)
    db.add(row)
    db.flush()
    audit(db, actor.partner_id, "PARTNER_USER", actor.actor_id, "PLAYGROUND_RUN_STARTED", request=portal.request,
          environment="SANDBOX", target_type="test_verification", target_id=row.id, kind=kind, session_id=str(record.id))
    return {"run": run_view(row), "capture": {"session_id": record.id, "organization_id": env.organization_id,
                                              "client_token": token, "expires_at": aware(record.expires_at)}}


def _check(value) -> str | None:
    return DECISIONS.get(value.value if hasattr(value, "value") else value) if value is not None else None


def summarize(kind: str, result, terminal: bool) -> tuple[str | None, dict]:
    """The decision for this kind of run once the engines have produced it (None while still running)."""
    checks = dict(result.checks)
    face = result.face_comparison
    mrz = result.mrz
    summary = {"session_status": result.status.value, "checks": checks, "review_flags": list(result.review_flags),
               "document": None if result.document is None else
               {"type": result.document.type.value, "country": result.document.country,
                "expiry_status": result.document.expiry_status},
               "mrz": None if mrz is None else {"format": mrz.format, "mrz_valid": mrz.mrz_valid,
                                                "check_digits_valid": all(item.valid for item in mrz.check_digit_results.values()),
                                                "field_consistency": dict(mrz.field_consistency)},
               "face_match": None if face is None else {"score": None if face.score is None else round(face.score, 4), "result": face.result.value,
                                                        "policy_version": face.policy_version, "model": face.model_name,
                                                        "calibrated": face.calibrated},
               "liveness": checks.get("liveness"),
               "decision": None if result.decision is None else {"result": result.decision.result.value,
                                                                 "reason_codes": list(result.decision.reason_codes),
                                                                 "policy_version": result.decision.policy_version},
               "fraud_signals": [{"signal": item.signal, "severity": item.severity} for item in result.fraud_signals]}
    decision = None
    if kind == "OCR":
        decision = _check(checks.get("document_data"))
    elif kind == "MRZ":
        if mrz is not None:
            decision = "PASS" if mrz.mrz_valid else "FAIL"
            if decision == "PASS" and "MISMATCH" in mrz.field_consistency.values():
                decision = "REVIEW"
        elif "mrz" in checks:
            decision = _check(checks["mrz"])
    elif kind == "FACE_MATCH":
        decision = None if face is None else _check(face.result)
    elif kind == "LIVENESS":
        decision = _check(checks.get("liveness"))
    elif kind == "FULL":
        decision = None if result.decision is None else result.decision.result.value
    if decision is None and terminal and result.status != SessionStatus.EXPIRED:
        decision = {"VERIFIED": "PASS", "REJECTED": "FAIL", "MANUAL_REVIEW": "REVIEW"}.get(result.status.value)
    return decision, summary


def refresh(portal, row: PartnerTestVerification) -> dict:
    """Bring an in-progress run up to date from its sandbox session."""
    if row.status != "IN_PROGRESS" or row.session_id is None:
        return run_view(row)
    db = portal.db
    enter_environment(db, row.organization_id)
    tenant = _tenant(row.organization_id, portal.actor)
    try:
        record = get_session(db, tenant, row.session_id, portal.request_id, lock=False)
    except HTTPException:
        record = None
    if record is None:  # erased or removed by retention
        row.status, row.error_code, row.completed_at = "FAILED", "SESSION_NOT_FOUND", datetime.now(timezone.utc)
        return run_view(row)
    state = portal.request.app.state
    result = build_result(db, record, state.field_cipher, reveal_identity=False)
    terminal = record.status in TERMINAL_STATUSES or record.status == SessionStatus.MANUAL_REVIEW
    decision, summary = summarize(row.kind, result, terminal)
    policy = state.face_match_policy
    summary["face_match_thresholds"] = {"pass": policy.pass_threshold, "fail": policy.fail_threshold}
    row.result = (row.result or {}) | summary
    if decision is not None:
        row.status, row.decision = "COMPLETED", decision
    elif record.status == SessionStatus.EXPIRED:
        row.status, row.error_code = "FAILED", "SESSION_EXPIRED"
    elif terminal:
        row.status, row.error_code = "FAILED", "CHECK_NOT_PERFORMED"
    if row.status != "IN_PROGRESS":
        row.completed_at = datetime.now(timezone.utc)
        row.processing_ms = int((row.completed_at - aware(row.created_at)).total_seconds() * 1000)
        audit(db, portal.actor.partner_id, "PARTNER_USER", portal.actor.actor_id, "PLAYGROUND_RUN_FINISHED",
              request=portal.request, environment="SANDBOX", target_type="test_verification", target_id=row.id,
              kind=row.kind, status=row.status, decision=row.decision)
    return run_view(row)


def get_run(portal, run_id: UUID) -> PartnerTestVerification:
    row = portal.db.scalar(sa.select(PartnerTestVerification).where(
        PartnerTestVerification.partner_id == portal.actor.partner_id, PartnerTestVerification.id == run_id))
    if row is None:
        raise HTTPException(404, detail="Test run not found.")
    return row


def new_capture_token(portal, run_id: UUID) -> dict:
    """A fresh client token for an in-progress run (the previous one stops working)."""
    _require_sandbox(portal)
    row = get_run(portal, run_id)
    if row.status != "IN_PROGRESS" or row.session_id is None:
        raise HTTPException(409, detail="This run has finished; start a new one.")
    enter_environment(portal.db, row.organization_id)
    tenant = _tenant(row.organization_id, portal.actor)
    record = get_session(portal.db, tenant, row.session_id, portal.request_id)
    token = issue_client_token(portal.db, tenant, record, portal.request_id)
    return {"session_id": record.id, "organization_id": row.organization_id, "client_token": token,
            "expires_at": aware(record.expires_at)}


def list_runs(portal, kind: str | None, limit: int) -> list[dict]:
    query = sa.select(PartnerTestVerification).where(PartnerTestVerification.partner_id == portal.actor.partner_id)
    if kind:
        query = query.where(PartnerTestVerification.kind == kind)
    rows = portal.db.scalars(query.order_by(PartnerTestVerification.created_at.desc()).limit(limit)).all()
    return [refresh(portal, row) if row.status == "IN_PROGRESS" and portal.actor.partner_status == "ACTIVE" else run_view(row)
            for row in rows]


# --- Simulated NFC ---

def _mrz_name(value: str) -> str:
    ascii_only = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z ]", "", ascii_only).strip() or "TEST"


def _yymmdd(value: date) -> str:
    return value.strftime("%y%m%d")


def simulate_nfc(portal, scenario: str, applicant_id: UUID | None) -> dict:
    _require_sandbox(portal)
    db, actor = portal.db, portal.actor
    applicant = _applicant(db, actor.partner_id, applicant_id) if applicant_id else None
    if applicant is not None:
        words = _mrz_name(applicant.full_name).split()
        surname, given = (words[-1], " ".join(words[:-1])) if len(words) > 1 else (words[0], "")
        nationality = (applicant.nationality or "UTO").upper()[:3].ljust(3, "<")
        number = re.sub(r"[^A-Z0-9]", "", applicant.document_number.upper())[:9] or "T0000000"
        mrz = simulator.td3(state=nationality, number=number, nationality=nationality,
                            birth=_yymmdd(applicant.date_of_birth), sex=applicant.gender if applicant.gender in ("M", "F") else "<",
                            expiry=_yymmdd(applicant.expiry_date), surname=surname, given=given)
        expected = {"document_number": number, "surname": surname, "date_of_birth": applicant.date_of_birth,
                    "expiry_date": applicant.expiry_date}
    else:
        mrz = simulator.td3(state="UTO", number="L898902C3", nationality="UTO", birth="740812", sex="F", expiry="340415",
                            surname="ERIKSSON", given="ANNA MARIA")
        expected = None
    started = time.perf_counter()
    pki = simulator.make_pki()
    chip = simulator.make_chip(pki=pki, mrz=mrz, with_aa=scenario != "NO_ACTIVE_AUTHENTICATION")
    if scenario == "TAMPERED_DATA":
        data = bytearray(chip.groups[1])
        data[-5] = ord("X") if data[-5] != ord("X") else ord("Y")
        chip.groups[1] = bytes(data)
    trust = CSCATrustStore([simulator.make_pki().csca if scenario == "UNTRUSTED_ISSUER" else pki.csca])
    challenge = os.urandom(8)
    signer = simulator.aa_rsa_key() if scenario == "CLONED_CHIP" else chip.aa_key
    signature = simulator.aa_sign(signer, challenge) if signer is not None else None
    verification = verify_chip(chip.groups, chip.sod, trust, challenge, signature)
    elapsed = int((time.perf_counter() - started) * 1000)
    passive = verification.passive
    consistency = None
    if expected and verification.mrz is not None:
        chip_mrz = verification.mrz
        consistency = {"document_number": "MATCH" if (chip_mrz.document_number or "").rstrip("<") == expected["document_number"] else "MISMATCH",
                       "surname": "MATCH" if (chip_mrz.surname or "") == expected["surname"] else "MISMATCH",
                       "date_of_birth": "MATCH" if chip_mrz.date_of_birth == expected["date_of_birth"] else "MISMATCH",
                       "expiry_date": "MATCH" if chip_mrz.expiry_date == expected["expiry_date"] else "MISMATCH"}
    decision = DECISIONS[NFC_CHECK[verification.status.value]]
    if decision == "PASS" and consistency and "MISMATCH" in consistency.values():
        decision = "REVIEW"
    result = {"scenario": scenario, "scenario_description": NFC_SCENARIOS[scenario],
              "simulation_notice": "Simulated chip signed by a fictional test PKI created for this run. "
                                   "Real chips are read by the mobile SDK; this checks the server-side verification only.",
              "nfc_status": verification.status.value, "reasons": list(verification.reasons),
              "passive_authentication": None if passive is None else {
                  "sod_parsed": passive.sod_parsed, "signature_valid": passive.signature_valid,
                  "dsc_trusted": passive.dsc_trusted, "dsc_within_validity": passive.dsc_within_validity,
                  "data_group_hashes": dict(passive.data_group_hashes), "digest_algorithm": passive.digest_algorithm},
              "active_authentication": verification.active_authentication,
              "data_groups_read": [f"DG{number}" for number in verification.data_groups_read],
              "mrz_valid": None if verification.mrz is None else verification.mrz.mrz_valid,
              "applicant_consistency": consistency, "portrait_present": verification.portrait is not None}
    row = PartnerTestVerification(partner_id=actor.partner_id, environment="SANDBOX", applicant_id=applicant_id, kind="NFC",
                                  status="COMPLETED", decision=decision, simulated=True, engine=NFC_ENGINE, result=result,
                                  processing_ms=elapsed, created_by_user_id=actor.user_id,
                                  completed_at=datetime.now(timezone.utc))
    db.add(row)
    db.flush()
    audit(db, actor.partner_id, "PARTNER_USER", actor.actor_id, "PLAYGROUND_NFC_SIMULATED", request=portal.request,
          environment="SANDBOX", target_type="test_verification", target_id=row.id, scenario=scenario, decision=decision)
    return run_view(row)

