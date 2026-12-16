"""Sign in / sign up with Google for the partner portal (authorization code flow, no network)."""

import asyncio
import base64
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from pydantic import SecretStr

from kyc.partners import google
from tests.partner_helpers import PASSWORD, PortalCase, registration

CLIENT_ID = "1234-test.apps.googleusercontent.com"


def id_token(claims: dict) -> str:
    part = lambda data: base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{part({'alg': 'RS256'})}.{part(claims)}.signature-not-checked"


def claims(nonce: str, email: str, **overrides) -> dict:
    return {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "exp": time.time() + 600, "nonce": nonce,
            "email": email, "email_verified": True, "name": "Dara Google", "sub": "1098"} | overrides


SETTINGS = SimpleNamespace(partner_google_client_id=CLIENT_ID, partner_google_client_secret=SecretStr("shh"),
                           integration_public_base_url="https://kyc.example", pii_hmac_key=SecretStr("k" * 44))


class ExchangeTests(unittest.TestCase):
    def flow(self):
        _, cookie = google.start(SETTINGS, "signin")
        return json.loads(base64.urlsafe_b64decode(cookie + "=" * (-len(cookie) % 4)))

    def test_valid_token_gives_the_verified_identity(self):
        flow, sent = self.flow(), {}
        identity = google.exchange(SETTINGS, "code-1", flow,
                                   post=lambda url, fields: sent.update(fields) or {"id_token": id_token(claims(flow["nonce"], "Dara@Example.com"))})
        self.assertEqual((identity.email, identity.name), ("dara@example.com", "Dara Google"))
        self.assertEqual(sent["code_verifier"], flow["verifier"])
        self.assertEqual(sent["redirect_uri"], "https://kyc.example/api/partner/auth/google/callback")

    def test_untrusted_tokens_are_refused(self):
        flow = self.flow()
        for name, bad in [("audience", {"aud": "someone-else"}), ("issuer", {"iss": "https://evil.example"}),
                          ("expired", {"exp": time.time() - 3600}), ("nonce", {"nonce": "replayed"}),
                          ("unverified email", {"email_verified": False}), ("no email", {"email": ""})]:
            with self.subTest(name), self.assertRaises(google.GoogleSignInError):
                google.exchange(SETTINGS, "c", flow, post=lambda url, fields, bad=bad: {"id_token": id_token({**claims(flow["nonce"], "a@b.co"), **bad})})
        for answer in [{}, {"id_token": "not-a-jwt"}, {"error": "invalid_grant"}]:
            with self.subTest(answer=answer), self.assertRaises(google.GoogleSignInError):
                google.exchange(SETTINGS, "c", flow, post=lambda url, fields, answer=answer: answer)

    def test_local_redirect_override(self):
        from kyc.core.config import Settings
        local = "http://localhost:3000/api/partner/auth/google/callback"
        self.assertEqual(Settings.google_redirect(local), local)
        for bad in ["http://evil.example/api/partner/auth/google/callback", "http://localhost:3000/elsewhere"]:
            with self.assertRaises(ValueError):
                Settings.google_redirect(bad)
        self.assertEqual(google.redirect_uri(SimpleNamespace(**{**vars(SETTINGS), "partner_google_redirect_uri": local})), local)

    def test_flow_state_must_match_and_be_fresh(self):
        url, cookie = google.start(SETTINGS, "signup")
        state = parse_qs(urlsplit(url).query)["state"][0]
        self.assertEqual(google.read_flow(cookie, state)["intent"], "signup")
        for bad_cookie, bad_state in [(cookie, "other"), (cookie, None), ("garbage", state), (None, state)]:
            with self.assertRaises(google.GoogleSignInError):
                google.read_flow(bad_cookie, bad_state)

    def test_signup_ticket_is_tamper_proof_and_expires(self):
        ticket = google.signup_ticket(SETTINGS, google.GoogleIdentity("a@b.co", "A", "1"))
        self.assertEqual(google.read_signup_ticket(SETTINGS, ticket).email, "a@b.co")
        body, signature = ticket.split(".")
        forged = base64.urlsafe_b64encode(json.dumps({"email": "victim@b.co", "exp": time.time() + 60}).encode()).rstrip(b"=").decode()
        self.assertIsNone(google.read_signup_ticket(SETTINGS, f"{forged}.{signature}"))
        other = SimpleNamespace(**{**vars(SETTINGS), "pii_hmac_key": SecretStr("z" * 44)})
        self.assertIsNone(google.read_signup_ticket(other, ticket))
        with patch("kyc.partners.google.time.time", return_value=time.time() + google.SIGNUP_SECONDS + 5):
            self.assertIsNone(google.read_signup_ticket(SETTINGS, ticket))


async def raw_call(app, path, cookies: dict[str, str]):
    """GET that returns every Set-Cookie header (the shared helper keeps only one)."""
    path, _, query = path.partition("?")
    headers = [(b"host", b"test")] + ([(b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode())] if cookies else [])
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http", "path": path,
             "raw_path": path.encode(), "query_string": query.encode(), "root_path": "", "headers": headers,
             "client": ("127.0.0.1", 1234), "server": ("test", 80)}
    sent, done = [], asyncio.Event()

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            done.set()

    await app(scope, receive, send)
    start = next(message for message in sent if message["type"] == "http.response.start")
    location = next((v.decode() for k, v in start["headers"] if k == b"location"), None)
    set_cookies = [v.decode() for k, v in start["headers"] if k == b"set-cookie"]
    return start["status"], location, set_cookies


class GoogleFlowTests(PortalCase):
    extra_settings = {"partner_google_client_id": CLIENT_ID, "partner_google_client_secret": "shh",
                      "integration_public_base_url": "https://kyc.example"}

    async def google_round_trip(self, email: str, intent: str = "signin", **claim_overrides):
        """Start, let 'Google' answer, and return the callback's status, location and cookies."""
        cookies: dict[str, str] = {}
        status, location, set_cookies = await raw_call(self.app, f"/api/partner/auth/google/start?intent={intent}", cookies)
        self.assertEqual(status, 303)
        self.assertTrue(location.startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        query = parse_qs(urlsplit(location).query)
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["client_id"], [CLIENT_ID])
        flow_cookie = next(c for c in set_cookies if c.startswith(google.FLOW_COOKIE))
        self.assertIn("HttpOnly", flow_cookie)
        self.assertIn("SameSite=lax", flow_cookie)
        cookies[google.FLOW_COOKIE] = flow_cookie.split(";")[0].split("=", 1)[1]
        nonce = google.read_flow(cookies[google.FLOW_COOKIE], query["state"][0])["nonce"]
        answer = {"id_token": id_token(claims(nonce, email, **claim_overrides))}
        with patch("kyc.partners.google._post_form", return_value=answer):
            return await raw_call(self.app, f"/api/partner/auth/google/callback?code=abc&state={query['state'][0]}", cookies)

    @staticmethod
    def cookie(set_cookies, name):
        found = next((c for c in set_cookies if c.startswith(name + "=") and "Max-Age=0" not in c), None)
        return found.split(";")[0].split("=", 1)[1] if found else None

    async def test_providers_endpoint_reports_google(self):
        code, body, _ = await self.browser().get("/api/partner/auth/providers")
        self.assertEqual((code, body), (200, {"google": True}))

    async def test_new_email_signs_up_without_a_password_then_signs_in_with_google(self):
        email = "new.owner@fintech.example"
        status, location, set_cookies = await self.google_round_trip(email, "signup")
        self.assertEqual((status, location), (303, "/partner/register?google=1"))
        ticket = self.cookie(set_cookies, google.SIGNUP_COOKIE)
        self.assertIsNotNone(ticket)
        browser = self.browser()
        browser.cookies[google.SIGNUP_COOKIE] = ticket
        code, pending, _ = await browser.get("/api/partner/auth/google/signup")
        self.assertEqual((code, pending["email"]), (200, email))

        body = registration(owner_email=email)
        body.pop("password")
        code, result, _ = await browser.post("/api/partner/register", {**body, "owner_email": "someone.else@fintech.example"})
        self.assertEqual(code, 422, result)
        code, result, _ = await browser.post("/api/partner/register", body)
        self.assertEqual(code, 201, result)

        # A Google-only account has no password to guess.
        code, _, _ = await self.browser().post("/api/partner/auth/login", {"email": email, "password": PASSWORD})
        self.assertEqual(code, 401)
        status, location, set_cookies = await self.google_round_trip(email)
        self.assertEqual((status, location), (303, "/partner"))
        session = next(c for c in set_cookies if c.startswith("kyc_partner_session=") or "SameSite=strict" in c)
        self.assertIn("HttpOnly", session)
        signed_in = self.browser()
        signed_in.cookies.update({session.split(";")[0].split("=", 1)[0]: session.split(";")[0].split("=", 1)[1]})
        code, me, _ = await signed_in.get("/api/partner/auth/me")
        self.assertEqual((code, me["user"]["email"]), (200, email))

    async def test_registration_without_password_needs_a_google_ticket(self):
        body = registration()
        body.pop("password")
        code, result, _ = await self.browser().post("/api/partner/register", body)
        self.assertEqual(code, 422, result)
        browser = self.browser()
        browser.cookies[google.SIGNUP_COOKIE] = "forged.ticket"
        code, result, _ = await browser.post("/api/partner/register", body)
        self.assertEqual(code, 422, result)

    async def test_existing_password_account_signs_in_with_google(self):
        _, body = await self.register()
        status, location, _ = await self.google_round_trip(body["owner_email"].upper())
        self.assertEqual((status, location), (303, "/partner"))

    async def test_failures_return_to_the_form_with_a_message(self):
        status, location, _ = await self.google_round_trip("x@fintech.example", "signup", email_verified=False)
        self.assertEqual(status, 303)
        self.assertTrue(location.startswith("/partner/register?google_error="), location)
        status, location, _ = await raw_call(self.app, "/api/partner/auth/google/callback?code=abc&state=forged", {})
        self.assertTrue(location.startswith("/partner/login?google_error="), location)


class GoogleOffTests(PortalCase):
    async def test_google_is_off_without_client_settings(self):
        code, body, _ = await self.browser().get("/api/partner/auth/providers")
        self.assertEqual(body, {"google": False})
        status, _, _ = await raw_call(self.app, "/api/partner/auth/google/start", {})
        self.assertEqual(status, 404)
