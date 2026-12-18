"""Request validation for the partner portal. Unknown fields are refused everywhere."""

from datetime import date
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from kyc.documents.iso3166 import ALPHA3_TO_ALPHA2


BUSINESS_TYPES = ("BANK", "FINTECH", "PAYMENT_PROVIDER", "MICROFINANCE", "INSURANCE", "TELECOM", "ECOMMERCE",
                  "GOVERNMENT", "HR_PAYROLL", "EDUCATION", "SOFTWARE_DEVELOPER", "OTHER")
VERIFICATION_SERVICES = ("OCR", "MRZ", "NFC", "FACE_MATCH", "LIVENESS", "FACE_RECOGNITION")
Environment = Literal["SANDBOX", "PRODUCTION"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


COUNTRIES = frozenset(ALPHA3_TO_ALPHA2.values())
EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")


def _email(value: str) -> str:
    if not EMAIL.fullmatch(value) or ".." in value:
        raise ValueError("Enter a valid email address.")
    return value.lower()


def _country(value: str) -> str:
    value = value.upper()
    if value not in COUNTRIES:
        raise ValueError("Use a two-letter ISO 3166 country code.")
    return value


def _website(value: str | None) -> str | None:
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
        raise ValueError("Enter a website such as https://example.com.")
    return value


Phone = Annotated[str, Field(min_length=6, max_length=32, pattern=r"^\+?[0-9 ()-]{6,32}$")]
Email = Annotated[str, Field(min_length=3, max_length=254), AfterValidator(_email)]


class Registration(Strict):
    company_name: str = Field(min_length=2, max_length=200)
    registration_number: str = Field(min_length=2, max_length=80, pattern=r"^[A-Za-z0-9./ -]+$")
    country: str
    business_type: Literal[BUSINESS_TYPES]  # type: ignore[valid-type]
    website: str | None = Field(default=None, max_length=300)
    company_email: Email
    contact_name: str = Field(min_length=2, max_length=120)
    contact_phone: Phone
    business_address: str = Field(min_length=5, max_length=500)
    use_case: str = Field(min_length=20, max_length=2000)
    estimated_monthly_volume: int = Field(ge=0, le=100_000_000)
    requested_services: list[Literal[VERIFICATION_SERVICES]] = Field(min_length=1, max_length=5)  # type: ignore[valid-type]
    accept_terms: bool
    # The partner owner account created with the application.
    owner_name: str = Field(min_length=2, max_length=120)
    owner_email: Email
    # Omitted when the owner signs up with Google (the server then requires its signed sign-up ticket).
    password: str | None = Field(default=None, min_length=1, max_length=128)

    _country = field_validator("country")(classmethod(lambda cls, value: _country(value)))
    _website = field_validator("website")(classmethod(lambda cls, value: _website(value)))

    @field_validator("accept_terms")
    @classmethod
    def terms_accepted(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("You must accept the partner terms and conditions.")
        return value

    @field_validator("requested_services")
    @classmethod
    def unique_services(cls, value: list[str]) -> list[str]:
        return sorted(set(value))


class Login(Strict):
    email: Email
    password: str = Field(min_length=1, max_length=128)


class MfaCode(Strict):
    code: str = Field(pattern=r"^[0-9]{6}$")


class PasswordChange(Strict):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class ProfileUpdate(Strict):
    company_name: str | None = Field(default=None, min_length=2, max_length=200)
    website: str | None = Field(default=None, max_length=300)
    contact_name: str | None = Field(default=None, min_length=2, max_length=120)
    contact_phone: Phone | None = None
    business_address: str | None = Field(default=None, min_length=5, max_length=500)

    _website = field_validator("website")(classmethod(lambda cls, value: _website(value)))


class NotificationPreferences(Strict):
    application_updates: bool = True
    api_key_events: bool = True
    webhook_failures: bool = True
    quota_warnings: bool = True
    billing: bool = True


class SecuritySettings(Strict):
    require_two_factor: bool = False
    ip_allowlist: list[str] = Field(default_factory=list, max_length=20)
    session_hours: int = Field(default=12, ge=1, le=72)


class ApplicationDecision(Strict):
    note: str = Field(min_length=3, max_length=1000)


class PartnerDates(Strict):
    start: date | None = None
    end: date | None = None


class QuotaUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly_quota: int = Field(ge=0, le=100_000_000)
    daily_limit: int = Field(ge=0, le=10_000_000)
    requests_per_minute: int = Field(ge=1, le=100_000)
    allowed_services: list[Literal[VERIFICATION_SERVICES]] = Field(max_length=6)  # type: ignore[valid-type]
