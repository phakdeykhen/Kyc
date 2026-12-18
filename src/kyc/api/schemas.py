from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kyc.domain.enums import CheckResult, DocumentType, RiskDecision, SessionStatus, VerificationLevel

# ISO 3166-1 alpha-2. Core validation is country-neutral; adapters stay separate.
COUNTRY_CODES = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ
CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR
GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO
JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR
MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO
RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV
TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
""".split())


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    user_id: str = Field(min_length=1, max_length=128)
    country: str = Field(min_length=2, max_length=2)
    expected_document_type: DocumentType
    verification_level: VerificationLevel = VerificationLevel.DOCUMENT_FACE_LIVENESS

    @field_validator("country")
    @classmethod
    def validate_country(cls, value: str) -> str:
        value = value.upper()
        if value not in COUNTRY_CODES:
            raise ValueError("Use an ISO 3166-1 alpha-2 country code.")
        return value

    @model_validator(mode="after")
    def country_document_consistency(self):
        if self.expected_document_type.value.startswith("KH_") and self.country != "KH":
            raise ValueError("Cambodian document types require country KH.")
        return self


DocumentSide = Literal["FRONT", "BACK", "DATA_PAGE"]


class DocumentCaptureFeedback(BaseModel):
    state: Literal["READY", "PROCESSING", "RECAPTURE", "TECHNICAL_ERROR", "COMPLETE"]
    sides: dict[DocumentSide, Literal["ACCEPTED", "REQUIRED"]]
    required_sides: list[DocumentSide]
    reason_codes: list[str]
    instructions: list[str]
    attempts_remaining: int = Field(ge=0)
    retry_allowed: bool
    retry_processing_allowed: bool


class SessionResponse(BaseModel):
    session_id: UUID
    organization_id: UUID
    user_id: str
    country: str
    expected_document_type: DocumentType
    verification_level: VerificationLevel
    status: SessionStatus
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    version: int
    document_capture: DocumentCaptureFeedback | None = None


class ClientTokenResponse(BaseModel):
    session_id: UUID
    client_token: str = Field(description="Shown once. Give it to the device; it works only for this session.")
    scope: str
    expires_at: datetime


class ResultDocument(BaseModel):
    country: str | None
    type: DocumentType
    document_number_masked: str | None
    expiry_status: Literal["VALID", "EXPIRED", "UNKNOWN", "NOT_APPLICABLE"]


class ResultIdentity(BaseModel):
    full_name: str | None = None
    full_name_local: str | None = None
    date_of_birth: str | None = None
    sex: str | None = None
    nationality: str | None = None
    # Printed card data beyond the MRZ (Khmer ID: number, height, place of birth, address, validity).
    document_number: str | None = None
    height: str | None = None
    place_of_birth: str | None = None
    address: str | None = None
    issue_date: str | None = None
    expiry_date: str | None = None


class MRZCheckDigit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected: str = Field(min_length=1, max_length=1)
    computed: str = Field(pattern=r"^[0-9]$")
    valid: bool


class ResultMRZ(BaseModel):
    """Internal consistency evidence; raw MRZ and optional personal data stay encrypted."""

    model_config = ConfigDict(extra="forbid")
    format: Literal["TD1", "TD2", "TD3", "UNKNOWN"]
    mrz_valid: bool
    check_digit_results: dict[str, MRZCheckDigit]
    field_consistency: dict[str, Literal["MATCH", "MISMATCH", "MRZ_ONLY", "VIZ_ONLY", "NOT_COMPARED"]]


class FaceComparisonSummary(BaseModel):
    score: float | None = Field(default=None, ge=-1, le=1, allow_inf_nan=False,
                                description="Withheld from client results: a raw similarity is not an identity probability.")
    metric: Literal["COSINE_SIMILARITY"]
    result: CheckResult
    policy_version: str
    model_name: str
    model_version: str
    calibrated: bool


class FraudSignalSummary(BaseModel):
    signal: str
    severity: Literal["LOW", "MEDIUM", "HIGH"]
    category: str


class ResultDecision(BaseModel):
    result: RiskDecision
    reason_codes: list[str]
    policy_version: str
    assessed_at: datetime


class ResultReview(BaseModel):
    """The human outcome of MANUAL_REVIEW. Reviewer identity and notes stay inside the review system."""

    action: Literal["APPROVE", "REJECT", "REQUEST_RECAPTURE"]
    reason_code: str
    decided_at: datetime


class VerifyResponse(BaseModel):
    session_id: UUID
    status: SessionStatus
    decision: ResultDecision


class CheckResultItem(BaseModel):
    check_name: str
    group: str
    status: Literal["PASS", "FAIL", "REVIEW", "NOT_SUPPORTED", "NOT_APPLICABLE", "NOT_RUN", "ERROR"]
    reason_codes: list[str] = Field(default_factory=list)


class ResultGovernmentVerification(BaseModel):
    provider: Literal["VERIFY_GOV_KH"] = "VERIFY_GOV_KH"
    status: Literal["PENDING", "LINK_AVAILABLE", "LINK_RESTRICTED", "NO_OFFICIAL_QR", "UNAVAILABLE", "LINK_EXPIRED", "ERASED"]
    verified: Literal[False] = Field(default=False, description="A decoded link is not an official verification result.")
    verification_url: str | None = Field(default=None, description="Private official QR link; shown only to the applicant or a caller with identity access.")
    portal_url: Literal["https://verify.gov.kh/"] = "https://verify.gov.kh/"


class SessionResult(BaseModel):
    session_id: UUID
    status: SessionStatus
    document: ResultDocument | None = None
    identity: ResultIdentity | None = None
    identity_masked: bool = Field(default=False, description="True when the credential lacks the results:identity scope.")
    mrz: ResultMRZ | None = None
    government_verification: ResultGovernmentVerification | None = None
    face_comparison: FaceComparisonSummary | None = None
    checks: dict[str, str] = Field(default_factory=dict)
    review_flags: list[str] = Field(default_factory=list, description="Reason codes that a reviewer or the risk engine must consider.")
    fraud_signals: list[FraudSignalSummary] = Field(default_factory=list, description="Signals from the fraud engine (Phase 12). Evidence, not a verdict.")
    decision: ResultDecision | None = Field(default=None, description="Set only by the deterministic risk engine (Phase 13).")
    review: ResultReview | None = Field(default=None, description="Latest manual review outcome (Phase 14), if any.")
    erased_at: datetime | None = Field(default=None, description="Set when personal and biometric data was erased (Phase 17).")
    final_result: Literal["VERIFIED", "MANUAL_REVIEW", "REJECTED", "EXPIRED", "TECHNICAL_ERROR", "IN_PROGRESS"] = Field(
        default="IN_PROGRESS", description="TECHNICAL_ERROR is a system failure, never an identity decision; the session stays retryable.")
    outcome: Literal["PASS", "REVIEW", "FAIL"] | None = Field(default=None, description="Identity decision; None while undecided, expired or after a technical error.")
    retry_allowed: bool = False
    end_user_message: str | None = Field(default=None, description="Plain message safe to show the person; never accuses them of fraud.")
    end_user_message_code: str | None = None
    check_results: list[CheckResultItem] = Field(default_factory=list, description="Every check with PASS / FAIL / REVIEW / NOT_SUPPORTED / NOT_APPLICABLE / NOT_RUN / ERROR. NOT_RUN is never PASS.")
    identity_verification_status: Literal["PENDING", "PROCESSING", "VERIFIED", "MANUAL_REVIEW", "RESUBMISSION_REQUIRED",
                                          "REJECTED", "EXPIRED"] = Field(
        default="PENDING", description="OPS identity verification. Only the engine and OPS reviewers change it.")
    partner_acceptance_status: Literal["NOT_REVIEWED", "APPROVED", "REJECTED", "ON_HOLD"] = Field(
        default="NOT_REVIEWED", description="The partner's own customer acceptance decision; independent of identity verification.")
    verification_reference_id: str | None = Field(default=None, description="Stable OPS reference for this verification.")
    verification_completed_at: datetime | None = None
    review_reason: str | None = Field(default=None, description="OPS reviewer's reason code, if a reviewer decided. Never the note.")


class ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["DOCUMENT_PROCESSING"] = "DOCUMENT_PROCESSING"
    granted: Literal[True] = Field(description="Send only after the person agreed to the notice on their device.")

    @field_validator("granted", mode="before")
    @classmethod
    def explicit_boolean(cls, value):
        if value is not True:
            raise ValueError("Consent must be the explicit JSON boolean true.")
        return value


class ConsentResponse(BaseModel):
    session_id: UUID
    scope: str
    policy_version: str
    granted_at: datetime




class CaptureQuality(BaseModel):
    blur_score: float
    glare_score: float
    brightness_score: float
    shadow_score: float
    document_coverage: float
    perspective_score: float
    resolution_score: float
    overall_quality: float
    policy_version: str


class CaptureGeometry(BaseModel):
    document_detected: bool
    orientation: Literal["LANDSCAPE", "PORTRAIT"] | None = None
    rotation_hint_degrees: int | None = None
    skew_degrees: float | None = None
    corners: list[list[float]] | None = Field(default=None, description="Normalized [x, y] corners: top-left, top-right, bottom-right, bottom-left.")


class CaptureResponse(BaseModel):
    session_id: UUID
    status: SessionStatus
    side: DocumentSide
    capture_status: Literal["ACCEPTED", "RECAPTURE"]
    quality: CaptureQuality
    geometry: CaptureGeometry
    reason_codes: list[str]
    instructions: list[str]
    sides: dict[str, Literal["ACCEPTED", "REQUIRED"]]
    next_step: str
    attempts_remaining: int


class CaptureError(BaseModel):
    detail: str
    reason_code: str
    attempts_remaining: int | None = None
    result: Literal["TECHNICAL_ERROR"] | None = None
    retry_allowed: bool | None = None


class SelfieComparisonReceipt(BaseModel):
    """Confirms a comparison was recorded; the score and result are never sent to the capturing device."""
    recorded: bool
    metric: Literal["COSINE_SIMILARITY"]
    policy_version: str
    model_name: str
    model_version: str
    calibrated: bool


class SelfieResponse(BaseModel):
    session_id: UUID
    status: SessionStatus
    capture_status: Literal["ACCEPTED", "RECAPTURE"]
    quality: dict[str, float | int | str | list[str]]
    reason_codes: list[str]
    instructions: list[str]
    next_step: str
    attempts_remaining: int
    comparison: SelfieComparisonReceipt | None = None
