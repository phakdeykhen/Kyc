# Face Recognition & Identity Lookup (partner portal, partner API, superadmin)

Adds face recognition to the existing platform. It reuses partner authentication, API keys, scopes,
rate limits, quotas, API logs, the audit log and the existing biometric engines. It creates no
second identity system.

## What was reused

| Need | Existing piece |
| --- | --- |
| Portal and admin authentication, CSRF, roles | `PartnerPortal`, `Superadmin`, `partners/roles.py` |
| API keys, scopes, rate limit, quota | `api/dependencies.py`, `partners/usage.py` (new service `FACE_RECOGNITION`) |
| Request logs and usage counters | `PartnerApiLog`, `PartnerUsage` (portal camera calls are logged with source `PORTAL`) |
| Audit | `partners.service.audit` |
| Face detection and templates | `app.state.face_engine` (YuNet + SFace) |
| Image safety and quality | `engines.capture_quality.decode_capture`, `biometrics.quality.assess_face_quality` |
| Liveness | `liveness.challenge` + `liveness.active.assess` (random head-movement challenge, identity continuity) |
| Template encryption | `app.state.biometric_cipher` (AES-GCM, context-bound) |
| Production identities | The existing consented face-identity enrollments (`face_identity`, `docs/face-identity.md`) |
| Settings versioning | `platform_setting_versions` (section `face_recognition`) |

## Data (migration `0022_face_recognition`, additive only)

The migration only adds things; it removes nothing:

- **`partner_face_sessions`**: one row per recognition request. It holds:
  - the result and reason codes;
  - quality and liveness summaries;
  - the provider, settings version, duration, error code and audit reference;
  - manual review fields.

  The probe template is sealed and is cleared as soon as the request is decided or expires. Images are never stored.
- **`partner_face_identities`**: sandbox-only mock KYC identities. A database check constraint
  enforces sandbox-only. Each identity holds:
  - the Khmer and English names, plus spellings;
  - the KYC status;
  - the enrollment status;
  - the consent (purpose, notice version, given, withdrawn);
  - revocation and deletion timestamps;
  - the encrypted template.
- **Permissions**:
  - `face_recognition:run` (OWNER, ADMIN, DEVELOPER).
  - `face_recognition:identity`, which allows production identity disclosure (OWNER, ADMIN).
  - `face_recognition:enroll` (OWNER, ADMIN, DEVELOPER).
- **API scopes**: `recognition:write` and `recognition:read`. Production identity fields also need the existing `results:identity` scope.
- **Service `FACE_RECOGNITION`**: enabled for sandbox quotas. Production is opt-in per partner: go-live approval does not copy it.
- `partner_api_logs.source` also accepts `PORTAL`.

Both new tables use forced row-level security with the standard `partner_isolation` policy.

## Flow

1. **`POST …/sessions`** creates a session.
   - It returns a reference (`FR-…`) and a random liveness challenge.
   - The quota is checked here.
2. **`POST …/sessions/{id}/preview`** checks one frame for positioning and quality.
   - It returns `NO_FACE`, `MULTIPLE_FACES`, `POSITION_REQUIRED`, `QUALITY_INSUFFICIENT` or `FACE_DETECTED`.
   - Nothing is stored, and the call is not counted against the quota.
3. **`POST …/sessions/{id}/capture`** takes the challenge frames (multipart) plus `steps`.
   - Runs the quality gate, then active liveness bound to the best frontal frame.
   - Seals only that frame's template.
4. **`POST …/sessions/{id}/verify`** does an exact 1:N comparison against authorized enrollments only.
   - **Sandbox:** the partner's own mock identities that are `ENROLLED`, consented, unexpired and KYC `VERIFIED`.
   - **Production:** the existing face-identity enrollments, which are consented and linked to a `VERIFIED` KYC session.
   - **Decision:**
     - `MATCHED` needs a score ≥ the match threshold **and** a clear margin over the next candidate.
     - Competitors within the margin give `AMBIGUOUS`.
     - A score in the grey zone gives `MANUAL_REVIEW`, or `AMBIGUOUS` if review is turned off.
     - Anything else is `NO_MATCH`.
   - Uncertainty never produces an identification.
5. Results are one of:
   - `MATCHED`, `NO_MATCH`, `AMBIGUOUS`;
   - `LIVENESS_FAILED`, `POOR_QUALITY`;
   - `MANUAL_REVIEW`, `TECHNICAL_ERROR`.

   Identity fields appear only for `MATCHED` and only for permitted viewers. They are the Khmer name, English name, KYC reference and KYC status. Document numbers, addresses and scores are never returned to partners.
6. **Name check:** an optional `claimed_name` is compared separately (`partners/khmer_names.py`).
   - Applies NFC, removes zero-width and deprecated code points, and normalizes romanization variants.
   - Word order does not matter.
   - Possible matches are flagged for human review. Name similarity is never proof of identity.

Partner API paths are `/v1/face-recognition/sessions…`, `/v1/face-recognition/history` and
`/v1/face-recognition/partner-capabilities`. **Deviation from the spec:** the spec asked for `/capabilities`,
but `/v1/face-recognition/capabilities` already belongs to the kiosk/person credential API. The
partner variant therefore lives at `partner-capabilities`. The portal uses `/api/partner/face-recognition/…`.

## Sandbox

Sandbox gives two ways to test:

- **Real camera recognition** against mock identities. Use "Add sample identities" (Sok Dara សុខ ដារា, Chan Sreymom ចាន់ ស្រីមុំ, Keo Vibol កែវ វិបុល — KYC pending), then enroll a test face with explicit consent.
- **Ten labelled simulated scenarios:**
  - `ENROLLED_MATCH`, `NOT_ENROLLED`, `NOT_FOUND`;
  - `POOR_QUALITY`, `LIVENESS_FAILURE`;
  - `MULTIPLE_MATCHES`, `REVOKED_ENROLLMENT`;
  - `KYC_NOT_VERIFIED`, `API_TIMEOUT`, `INSUFFICIENT_PERMISSIONS`.

  They are available on the Face recognition page, the Testing playground and through the API.

Sandbox can never reach production biometric records, for three reasons:

- The sandbox search reads only `partner_face_identities`.
- Production reads only the face-identity database.
- Scenarios are rejected outside the sandbox, and a database constraint backs this up.

## Production gate

Production recognition is refused until **all** of these are true:

- A superadmin has added the `FACE_RECOGNITION` service to the partner's production quota.
- The superadmin settings have `production_enabled` set.
- The existing face-identity release gate (`FACE_RECOGNITION_ENABLED`, approved policy, occlusion provider, keys) reports ready.

When liveness is uncalibrated, a production match goes to manual review by default.

## Voice

After an authorized `MATCHED` result, the browser can say "Welcome, Sok Dara." It uses Khmer
text-to-speech (`km-KH`) when the device has a Khmer voice. Otherwise it uses the configured fallback
(English by default, or none).

- Partners can switch voice on or off, and the default comes from the admin settings.
- The announcement text is only sent when the viewer may see the identity.
- Speech is generated on the device, and nothing is recorded.

## Superadmin (KYC Management)

The new pages are:

- **Face recognition:** overview statistics and production readiness.
- **Face enrollments:**
  - search by KYC reference;
  - consent status;
  - revoke;
  - complete requested deletions.

  Templates are never shown.
- **Face review queue:** confirm or reject, with a note.
- **Face recognition logs:**
  - request ID, partner, environment, time and result;
  - provider, duration, error code and audit reference.
- **Face recognition settings:**
  - enable or disable;
  - providers and thresholds;
  - liveness and quality;
  - timeout and retention;
  - manual review and voice.

  Every change is versioned with a reason and audited.

`POST /api/admin/face-recognition/maintenance/purge` applies retention:

- expired probe templates are removed;
- sessions older than the retention period are deleted;
- expired sandbox enrollments are revoked.

## Revocation and deletion

- **Revoke:** withdraws consent and destroys the template immediately, so the person is excluded from every search.
- **Deletion request:** destroys the template immediately and sets `DELETION_REQUESTED`. A superadmin then completes it. That erases the names and leaves a tombstone with no biometric data, for the audit trail.

## Tests

`tests/test_face_recognition_partner.py` covers:

- Khmer normalization;
- the decision rules;
- the camera flow, using scripted landmark frames, real active liveness and encrypted templates;
- no-match, ambiguous, revoked and deleted cases;
- liveness and quality failures;
- all ten scenarios through the API, with keys, logs and quota;
- scope and service gating;
- production gating;
- the superadmin pages.
