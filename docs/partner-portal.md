# Partner Developer & Sandbox Portal

The partner portal lets external companies (banks, fintechs, payment providers, developers)
register, get an isolated sandbox, build their integration against the existing KYC API, and
request production access. A superadmin console reviews partners and controls their access.

It reuses the platform rather than adding a parallel one:

| Need | Reused component |
| --- | --- |
| Tenant isolation | Each partner environment is an existing `Organization` with forced PostgreSQL RLS |
| API credentials | Existing hashed, scoped `api_keys` (`kyc_test_…` / `kyc_live_…` prefixes) |
| Verification engine | Existing OCR, MRZ, face comparison, liveness and NFC engines |
| Webhooks | Existing signed webhook outbox, retries and SSRF checks |
| Encryption | Existing PII keyring (two-factor secrets) |
| UI | Existing React/Vite app, Tailwind setup, lucide icons and recharts |

## Data model and isolation

Migration `0015_partner_portal` adds the partner tables (`partners`, `partner_applications`,
`partner_users`, `partner_roles`, `partner_permissions`, `partner_user_roles`,
`partner_environments`, `partner_api_keys`, `partner_api_key_permissions`, `partner_webhooks`,
`partner_webhook_events`, `partner_webhook_deliveries`, `partner_api_logs`, `partner_usage`,
`partner_quotas`, `partner_test_applicants`, `partner_test_documents`,
`partner_test_verifications`, `partner_go_live_requests`, `partner_subscriptions`,
`partner_invoices`, `partner_audit_logs`) plus `platform_admins`, `portal_sessions` and
`platform_notifications`. `organizations` gains `partner_id` and `environment`.

* Every partner-owned row carries `partner_id`; environment data also carries `environment`.
* PostgreSQL: all 23 partner/platform tables have **forced RLS** (`partner_isolation`) keyed on
  `app.partner_id`. Platform work (registration, sign-in lookup, superadmin review) must opt in
  with `app.partner_scope = 'platform'`, transaction-locally.
* KYC data never sits in partner tables: it stays in the environment's organization, under the
  existing `app.organization_id` RLS. **Sandbox and production are different tenants**, so they
  cannot share sessions, keys, webhooks, captures or encryption contexts.
* `scripts/security_check.py` verifies both policy families and the privilege matrix in
  `kyc/db/privileges.py` (the API role may now insert organizations and update only their
  `active` and `daily_session_quota` columns, for partner approval and suspension).

## Phase 1 — Registration and authentication

* `POST /api/partner/register`: company name, registration number, country, business type,
  website, company email, contact person and phone, address, use case, estimated monthly
  volume, required services, terms acceptance, and the owner account. Creates the partner
  (`PENDING`), its application (`PENDING`), the owner (role `OWNER`), an audit entry and a
  superadmin notification.
* Sign-in: `POST /api/partner/auth/login`, `/auth/mfa`, `/auth/logout`, `GET /auth/me`.
  * Passwords: scrypt (per-password salt; N=32768 by default, enforced in production), at least
    12 characters with three character classes, not containing the email or name.
  * Sessions: opaque 256-bit token in an **HttpOnly, SameSite=Strict** cookie scoped to `/api`
    (Secure in production); only its SHA-256 is stored. JavaScript never sees it.
  * CSRF: mutations need `X-Portal-Request: 1`; a foreign `Origin` is refused.
  * Lockout after 5 failed attempts (15 min), per-IP and per-email throttling, constant-time
    handling of unknown accounts.
  * Two-factor authentication: RFC 6238 TOTP; the secret is sealed with `PII_ENCRYPTION_KEYS`;
    each time step is accepted once. A company can require 2FA for all members.
* Superadmin: accounts are created only by an operator:
  `python scripts/manage_partners.py admin create admin@example.com "Platform Admin"`.
  The console (`/admin`) has its own cookie; partner and admin sessions are not interchangeable.
  * `GET /api/admin/applications`, `POST /api/admin/applications/{id}/approve|reject`
  * `GET /api/admin/partners`, `GET /api/admin/partners/{id}`, `POST …/suspend|reactivate`
  * `GET /api/admin/notifications`, `POST /api/admin/notifications/{id}/read`
* Approval provisions the sandbox tenant, default sandbox quotas and the free sandbox plan.
  Suspension deactivates every environment tenant (API keys stop working at once) and ends
  all partner sessions.

## Phase 2 — Dashboard and environments

* `GET /api/partner/environments`: sandbox and production, availability, key prefix, base URL,
  quotas. Production stays `LOCKED` until Go Live approval.
* `GET /api/partner/dashboard?environment=SANDBOX|PRODUCTION`: total, successful and failed
  requests, test verifications, successful verifications, pending verification sessions,
  remaining monthly quota and success rate; daily/weekly/monthly request charts, verification
  type distribution, API errors and recent activity. All numbers come from recorded logs,
  usage counters, test verifications and the environment tenant's own sessions.
* The UI shows the selected environment in the top bar (selector, badge and a colored strip)
  and never mixes data across environments.

## Phase 3 — API keys and developer documentation

* `GET/POST /api/partner/api-keys`, `POST /api/partner/api-keys/{id}/rotate`,
  `DELETE /api/partner/api-keys/{id}`, `GET /api/partner/api-keys/scopes`.
* Partner keys are ordinary `api_keys` rows in the environment's organization, so the existing
  hashing, scopes, per-key rate limits and CIDR allow-lists apply. Sandbox keys start with
  `kyc_test_`, live keys with `kyc_live_`; an organization that belongs to a partner environment
  refuses the other environment's prefix (`API_KEY_ENVIRONMENT_MISMATCH`).
* The secret is returned once (create or rotate) and never stored or listed. Rotation keeps
  name, scopes, networks and rate limit; the old key is revoked at once or expires after a grace
  period of up to 72 hours. Every action is written to `partner_audit_logs`.
* Production keys need `keys:manage_live` (owner/admin) and an approved Go Live (until then the
  production environment does not exist and creation returns 409). Granting `results:identity`
  or `data:erase` on a live key also needs `keys:manage_live`. A key's rate limit cannot exceed
  the environment's per-minute quota, and keys must stay inside the company IP allow-list.
* `GET /api/partner/documentation` is generated from the running app's OpenAPI schema. Only
  `/v1` routes a partner key can call are listed; the scope of each route is read from its
  `require(...)` dependency. Samples (cURL, JavaScript, Node.js, Python, PHP/Laravel) are
  generated from the same schema. Capture endpoints show the browser sample with a session
  client token, never an API key.

## Phase 4 — Testing playground (sandbox only)

* Test applicants: `GET/POST /api/partner/playground/applicants`, `PUT/DELETE …/{id}`,
  `GET …/applicants/synthetic` (a random fictional person from ICAO's specimen state UTO).
  Saving requires `synthetic_data_confirmed: true`.
* Verification runs (`POST /api/partner/playground/runs`, kinds OCR, MRZ, FACE_MATCH, LIVENESS,
  FULL) create a real KYC session in the partner's sandbox organization and return a session
  client token. The partner captures it in the hosted flow (`/verify/{id}`, link or QR), so the
  production OCR, MRZ, face match, liveness and risk engines produce the result. `GET …/runs`
  and `GET …/runs/{id}` read the outcome from the session result (identity masked, never copied
  into the run). Migration `0016_partner_playground` links runs to sessions.
* NFC (`POST /api/partner/playground/nfc-simulations`) is **simulated** and labelled as such: a
  synthetic ePassport chip is built from the test applicant, signed by a fictional test PKI
  generated for that run, and checked by the real chip verifier (`kyc.nfc.verify`) against a
  trust store holding only that fictional CSCA. Scenarios: GENUINE, TAMPERED_DATA,
  UNTRUSTED_ISSUER, CLONED_CHIP, NO_ACTIVE_AUTHENTICATION. The server trust store is never used.
  The chip builder moved from `tests/nfc_fixtures.py` to `kyc.nfc.simulator`.

## Phase 5 — Webhooks

* `/api/partner/webhooks` wraps the existing signed outbox (`kyc.services.webhooks`): each
  partner endpoint is a `webhook_endpoints` row in that environment's organization, with a
  `partner_webhooks` row (name, environment) and `partner_webhook_events` for the subscription.
* Create and `POST …/{id}/rotate-secret` (overlap 0–168 h, both signatures sent meanwhile) return
  the `whsec_` signing secret once. `PATCH`, `DELETE`, `POST …/{id}/test` (a signed
  `webhook.test` event), `GET …/{id}/deliveries?status=`, `GET …/deliveries/{d}/attempts` and
  `POST …/deliveries/{d}/retry`. Delivery views never include the payload.
* Signing: `KYC-Signature: t=<unix>,v1=<HMAC-SHA256(secret, "t.body")>`; receivers reject
  timestamps older than 5 minutes and de-duplicate on `KYC-Event-ID`. Failed deliveries retry with
  backoff (30 s → 12 h, 8 attempts). Production endpoints must use HTTPS; private targets are refused.

## Phase 6 — API logs and usage

* Every `/v1` request carrying the `X-Organization-ID` of a partner environment is recorded after
  the response (`kyc.partners.usage.record`, called from the request middleware): method, route
  template (never the raw path), status, latency, reason code, key display prefix, credential kind
  and the caller's /24 (/48) network. Bodies, secrets, document images and biometrics are never
  read. Recording failures are logged and never change the response.
* Daily counters per environment: `ALL` and `service:<name>` in `partner_usage`. Calls refused for
  quota or rate (`DAILY_QUOTA_EXCEEDED`, `MONTHLY_QUOTA_EXCEEDED`, `RATE_LIMITED`) are logged but not
  counted, so a refusal never consumes quota.
* `GET /api/partner/logs` (filters: environment, status `success|error|2xx|4xx|5xx`, method,
  endpoint, request_id, `from`/`to` up to 92 days, paging) and `GET /api/partner/logs/{id}`
  (`logs:read`). `GET /api/partner/usage` (`usage:read`): month/today consumption, per-service
  breakdown and daily/weekly/monthly series.
* Retention: `scripts/manage_partners.py logs purge [--days N]` deletes logs older than
  `PARTNER_API_LOG_RETENTION_DAYS` (default 90). Run it daily from cron or a scheduled job.

## Phase 7 — Quotas

* Enforced in `_provisioned_key` for partner organizations, before the request runs:
  services not enabled for the environment → 403 `SERVICE_NOT_ENABLED` (document upload needs OCR
  or MRZ; selfie FACE_MATCH; liveness LIVENESS; NFC NFC), daily limit → 429
  `DAILY_QUOTA_EXCEEDED` with `Retry-After`, monthly quota → 429 `MONTHLY_QUOTA_EXCEEDED`. The
  per-minute limit is the lower of the key's and the environment's `requests_per_minute`.
  Session client tokens (the person capturing in the hosted flow) are logged and counted but not
  refused, so a verification in progress is never cut off.
* Superadmins: `GET /api/admin/partners/{id}/quotas` and
  `PUT /api/admin/partners/{id}/quotas/{SANDBOX|PRODUCTION}` (monthly_quota, daily_limit ≤ monthly,
  requests_per_minute, allowed_services). Changes apply on the next call, also set the
  organization's `daily_session_quota`, and are audited as `QUOTA_UPDATED` with old and new values.
* Portal pages: Webhooks, API logs, Usage & quotas; the admin partner page has a quota editor.

## Running the portal locally

1. Apply migrations and grants: `PYTHONPATH=src .venv/bin/python scripts/bootstrap_local.py`.
2. Create a superadmin: `PYTHONPATH=src .venv/bin/python scripts/manage_partners.py admin create …`.
3. Start the API (see README) and the frontend: `cd Frontend && npm run dev`. Vite proxies
   `/v1` and `/api` to the API. Open `http://localhost:3000/partner/register` and
   `http://localhost:3000/admin`.
4. Set `PII_ENCRYPTION_KEYS` to use two-factor authentication.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORTAL_SESSION_HOURS` | 12 | Portal session lifetime (1–72) |
| `PORTAL_COOKIE_SECURE` | on in production | Secure cookie flag; cannot be disabled in production |
| `PORTAL_PASSWORD_SCRYPT_N` | 32768 | scrypt cost; at least 32768 in production |
| `PARTNER_TERMS_VERSION` | `PARTNER-TERMS-2026.12` | Recorded with each application |
| `SANDBOX_MONTHLY_QUOTA`, `SANDBOX_DAILY_LIMIT`, `SANDBOX_REQUESTS_PER_MINUTE` | 1000 / 200 / 60 | Default free sandbox limits |
| `PRODUCTION_MONTHLY_QUOTA`, `PRODUCTION_DAILY_LIMIT`, `PRODUCTION_REQUESTS_PER_MINUTE` | 10000 / 1000 / 600 | Defaults when production is approved |

## Tests

`tests/test_partner_accounts.py` covers registration validation and duplicates, CSRF, cookie
flags, sign-in, lockout, forged/cross-type cookies, TOTP (RFC 6238 vector, replay refusal),
password change ending other sessions, superadmin approval/rejection, suspension, notifications
and cross-partner isolation.

`tests/test_partner_keys.py` covers key prefixes, show-once secrets, environment separation,
IP restrictions, rotation with and without grace, revocation, roles, IDOR and the generated
documentation. `tests/test_partner_playground.py` covers test applicants, real sandbox session
runs, run completion from the session outcome, every NFC simulation scenario and isolation.
`tests/test_partner_webhooks.py` covers show-once secrets, validation, signed test deliveries,
attempts, retry and isolation. `tests/test_partner_usage.py` covers logging without secrets or raw
paths, counters, log search and detail, daily/monthly/service/per-minute quotas, audited admin
quota changes, permissions, isolation and retention.

Live PostgreSQL: `TEST_DATABASE_URL=…/<name>_test python -m unittest tests.test_partner_postgres` checks
partner RLS directly. The HTTP partner tests can also run against a migrated database with the
app running as the restricted role (RLS enforced): set `PORTAL_TEST_APP_URL` (kyc_app) and
`PORTAL_TEST_OWNER_URL` (migrator, used only for seeding and assertions). Two assertions in
`test_partner_accounts` count platform notifications and applications globally, so run that
module on an empty database.
