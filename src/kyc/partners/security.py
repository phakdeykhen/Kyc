"""Portal credentials: scrypt password hashes, opaque session tokens and RFC 6238 TOTP.

Standard library only. Passwords are hashed with scrypt (memory-hard, per-password salt);
session cookies and invitation tokens carry 256 random bits and are stored as SHA-256,
like API keys. TOTP secrets are sealed with the PII keyring and each time step is accepted
once (replay protection).
"""

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time

SESSION_PREFIX = "pps_"
INVITE_PREFIX = "pin_"
_SCRYPT_R, _SCRYPT_P = 8, 1
_COMMON = {"password", "passw0rd", "123456789012", "qwertyuiopas", "letmein12345", "welcome12345", "administrator",
           "changeme1234", "kycportal123", "password1234", "iloveyou1234"}


def hash_password(password: str, n: int) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=_SCRYPT_R, p=_SCRYPT_P, maxmem=256 * 1024 * 1024, dklen=32)
    return f"scrypt${n}${_SCRYPT_R}${_SCRYPT_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                                maxmem=256 * 1024 * 1024, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, base64.b64decode(expected))


# Spending the same time on unknown accounts keeps sign-in from revealing which emails exist.
_DUMMY_HASH: dict[int, str] = {}


def burn_password_check(password: str, n: int) -> None:
    if n not in _DUMMY_HASH:
        _DUMMY_HASH[n] = hash_password(secrets.token_urlsafe(16), n)
    verify_password(password, _DUMMY_HASH[n])


def password_problem(password: str, email: str = "", name: str = "") -> str | None:
    """A reason the password is too weak, or None."""
    if len(password) < 12:
        return "Use at least 12 characters."
    if len(password) > 128:
        return "Use at most 128 characters."
    lowered = password.lower()
    if lowered in _COMMON or len(set(password)) < 6:
        return "This password is too common or repetitive."
    classes = sum(bool(re.search(pattern, password)) for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if classes < 3:
        return "Use at least three of: lowercase, uppercase, digits, symbols."
    local = email.split("@")[0].lower()
    if len(local) >= 4 and local in lowered:
        return "The password must not contain your email address."
    for part in name.lower().split():
        if len(part) >= 4 and part in lowered:
            return "The password must not contain your name."
    return None


def new_token(prefix: str) -> tuple[str, str]:
    token = prefix + secrets.token_urlsafe(32)
    return token, token_digest(token)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- TOTP (RFC 6238: HMAC-SHA1, 30-second steps, 6 digits) ---
TOTP_STEP = 30
TOTP_DIGITS = 6


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** TOTP_DIGITS
    return str(value).zfill(TOTP_DIGITS)


def verify_totp(secret: str, code: str, last_step: int | None, now: float | None = None) -> int | None:
    """The matched time step (one step of clock drift allowed), or None. A step is never accepted twice."""
    if not re.fullmatch(r"[0-9]{6}", code or ""):
        return None
    current = int((now if now is not None else time.time()) // TOTP_STEP)
    for step in (current, current - 1, current + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp_code(secret, step), code):
            return step
    return None


def provisioning_uri(secret: str, account: str, issuer: str = "KYC Partner Portal") -> str:
    from urllib.parse import quote
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"
