"""Sign in / sign up with Google for the partner portal (OpenID Connect authorization code flow).

The browser is sent to Google; Google returns it to our callback with a one-time code; the server
swaps the code for an ID token directly with Google over TLS (with the client secret and a PKCE
verifier), so no Google script runs on our pages and the page CSP stays strict. Per OIDC Core 3.1.3.7
an ID token received this way may skip signature checks; its issuer, audience, expiry, nonce and
email verification are still enforced.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
FLOW_COOKIE = "kyc_google_flow"
SIGNUP_COOKIE = "kyc_google_signup"
FLOW_SECONDS = 600
SIGNUP_SECONDS = 1800
CALLBACK_PATH = "/api/partner/auth/google/callback"


class GoogleSignInError(Exception):
    """The Google answer cannot be trusted or used; the message is safe to show."""


@dataclass(frozen=True)
class GoogleIdentity:
    email: str
    name: str
    subject: str


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def configured(settings) -> bool:
    return bool(settings.partner_google_client_id and settings.partner_google_client_secret)


def redirect_uri(settings) -> str:
    override = getattr(settings, "partner_google_redirect_uri", None)
    return override or settings.integration_public_base_url.rstrip("/") + CALLBACK_PATH


def start(settings, intent: str) -> tuple[str, str]:
    """Return (Google authorization URL, flow cookie value) for a new sign-in attempt."""
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    query = urllib.parse.urlencode({
        "client_id": settings.partner_google_client_id, "redirect_uri": redirect_uri(settings), "response_type": "code",
        "scope": "openid email profile", "state": state, "nonce": nonce, "code_challenge": challenge,
        "code_challenge_method": "S256", "prompt": "select_account",
    })
    cookie = _b64(json.dumps({"state": state, "nonce": nonce, "verifier": verifier, "intent": intent,
                              "exp": int(time.time()) + FLOW_SECONDS}, separators=(",", ":")).encode())
    return f"{AUTHORIZE_URL}?{query}", cookie


def read_flow(cookie: str | None, state: str | None) -> dict:
    try:
        flow = json.loads(_unb64(cookie or ""))
    except (ValueError, TypeError):
        raise GoogleSignInError("Your Google sign-in expired. Try again.") from None
    if not isinstance(flow, dict) or flow.get("exp", 0) < time.time():
        raise GoogleSignInError("Your Google sign-in expired. Try again.")
    if not state or not hmac.compare_digest(str(flow.get("state", "")), state):
        raise GoogleSignInError("Google sign-in could not be confirmed. Try again.")
    return flow


def _post_form(url: str, fields: dict) -> dict:
    request = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 (fixed https URL)
            return json.loads(response.read(65536))
    except Exception as error:  # network, HTTP 4xx/5xx or bad JSON: never trust a partial answer
        raise GoogleSignInError("Google did not confirm the sign-in. Try again.") from error


def exchange(settings, code: str, flow: dict, post=None) -> GoogleIdentity:
    """Swap the authorization code for an ID token and return the verified identity."""
    answer = (post or _post_form)(TOKEN_URL, {
        "code": code, "client_id": settings.partner_google_client_id,
        "client_secret": settings.partner_google_client_secret.get_secret_value(),
        "redirect_uri": redirect_uri(settings), "grant_type": "authorization_code", "code_verifier": flow["verifier"],
    })
    token = answer.get("id_token") if isinstance(answer, dict) else None
    try:
        claims = json.loads(_unb64(token.split(".")[1]))
    except (AttributeError, IndexError, ValueError):
        raise GoogleSignInError("Google did not confirm the sign-in. Try again.") from None
    now = time.time()
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    if claims.get("iss") not in ISSUERS or settings.partner_google_client_id not in audiences \
            or not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < now - 60 \
            or not hmac.compare_digest(str(claims.get("nonce", "")), str(flow.get("nonce", ""))):
        raise GoogleSignInError("Google did not confirm the sign-in. Try again.")
    email = str(claims.get("email") or "").strip().lower()
    if not email or claims.get("email_verified") not in (True, "true"):
        raise GoogleSignInError("Your Google account email is not verified. Verify it with Google, or sign up with a password.")
    return GoogleIdentity(email=email, name=str(claims.get("name") or "").strip()[:120], subject=str(claims.get("sub") or ""))


# --- Sign-up ticket: carries the Google-verified email from the callback to the registration form ---

_PROCESS_KEY = secrets.token_bytes(32)  # development only, when no PII HMAC key is configured


def _signing_key(settings) -> bytes:
    key = settings.pii_hmac_key.get_secret_value() if settings.pii_hmac_key is not None else ""
    material = key.encode() if key else _PROCESS_KEY
    return hmac.new(material, b"kyc-partner-google-signup-v1", hashlib.sha256).digest()



def signup_ticket(settings, identity: GoogleIdentity) -> str:
    body = _b64(json.dumps({"email": identity.email, "name": identity.name, "sub": identity.subject,
                            "exp": int(time.time()) + SIGNUP_SECONDS}, separators=(",", ":")).encode())
    signature = _b64(hmac.new(_signing_key(settings), body.encode(), hashlib.sha256).digest())
    return f"{body}.{signature}"


def read_signup_ticket(settings, ticket: str | None) -> GoogleIdentity | None:
    if not ticket or ticket.count(".") != 1:
        return None
    body, signature = ticket.split(".")
    expected = _b64(hmac.new(_signing_key(settings), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        data = json.loads(_unb64(body))
    except ValueError:
        return None
    if data.get("exp", 0) < time.time():
        return None
    return GoogleIdentity(email=data["email"], name=data.get("name", ""), subject=data.get("sub", ""))
