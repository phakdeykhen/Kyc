"""The API role's database privileges: one declared matrix (Phase 17).

scripts/bootstrap_local.py revokes everything from the role and grants exactly this;
scripts/security_check.py verifies the live database against it. A table missing here
is unreachable for the API, which is the safe default.
"""

API_ROLE = "kyc_app"

# table → privileges. Comments say why a write is needed; anything append-only has no UPDATE/DELETE.
TABLE_PRIVILEGES: dict[str, frozenset[str]] = {name: frozenset(privileges.split()) for name, privileges in {
    "alembic_version": "SELECT",                      # readiness check only
    # Provisioned by scripts/manage_tenants.py, or by a superadmin approving a partner environment.
    "organizations": "SELECT INSERT",                 # + column UPDATE below (suspension, quota)
    "kyc_sessions": "SELECT INSERT UPDATE",
    "audit_logs": "SELECT INSERT",                    # append-only
    # Phase 2–3 captures and extraction. DELETE serves recapture replacement, retention and erasure.
    "identity_documents": "SELECT INSERT UPDATE DELETE",
    "document_images": "SELECT INSERT DELETE",
    "document_checks": "SELECT INSERT DELETE",
    "document_fields": "SELECT INSERT DELETE",
    "mrz_results": "SELECT INSERT DELETE",            # Phase 5
    "barcode_results": "SELECT INSERT DELETE",        # Phase 7
    # Phases 8–11: biometric evidence; challenges are marked used (UPDATE).
    "selfie_captures": "SELECT INSERT DELETE",
    "face_quality_checks": "SELECT INSERT DELETE",
    "biometric_templates": "SELECT INSERT DELETE",
    "face_comparisons": "SELECT INSERT DELETE",
    "liveness_challenges": "SELECT INSERT UPDATE DELETE",
    "liveness_checks": "SELECT INSERT DELETE",
    "nfc_challenges": "SELECT INSERT UPDATE DELETE",
    "nfc_results": "SELECT INSERT DELETE",
    "fraud_signals": "SELECT INSERT DELETE",          # Phase 12: replaced on every analysis
    "risk_assessments": "SELECT INSERT",              # Phase 13: append-only decision history
    "reviewers": "SELECT",                            # Phase 14: provisioned by scripts/create_reviewer.py
    "manual_reviews": "SELECT INSERT",                # append-only
    "consents": "SELECT INSERT",                      # + column UPDATE below (revocation, erasure)
    "api_keys": "SELECT INSERT",                      # Phase 15; + column UPDATE below
    "webhook_endpoints": "SELECT INSERT UPDATE",      # Phase 16
    "webhook_deliveries": "SELECT INSERT UPDATE DELETE",
    "webhook_attempts": "SELECT INSERT",
    "applications": "SELECT INSERT UPDATE",
    "external_subjects": "SELECT INSERT UPDATE",
    "verification_bindings": "SELECT INSERT UPDATE",
    "verification_decisions": "SELECT INSERT",  # encryption envelopes may only be cleared/resealed
    "integration_usage": "SELECT INSERT UPDATE DELETE",
    "registered_devices": "SELECT INSERT UPDATE",
    "integration_face_sessions": "SELECT INSERT UPDATE",
    # Only metadata needed by scoped KYC erasure, never enrollment/sample ciphertext.
    "face_subjects": "SELECT",
    "face_enrollments": "SELECT",
    # Partner developer portal (0015). Partner rows are isolated by RLS on app.partner_id.
    "partners": "SELECT INSERT UPDATE",
    "partner_applications": "SELECT INSERT UPDATE",
    "partner_users": "SELECT INSERT UPDATE DELETE",   # DELETE: removing a team member
    "partner_roles": "SELECT",                        # seeded catalogue
    "partner_permissions": "SELECT",
    "partner_user_roles": "SELECT INSERT UPDATE DELETE",
    "partner_environments": "SELECT INSERT UPDATE",
    "partner_api_keys": "SELECT INSERT UPDATE",
    "partner_api_key_permissions": "SELECT INSERT",
    "partner_webhooks": "SELECT INSERT UPDATE",
    "partner_webhook_events": "SELECT INSERT DELETE",
    "partner_webhook_deliveries": "SELECT INSERT",
    "partner_api_logs": "SELECT INSERT DELETE",       # DELETE: log retention
    "partner_usage": "SELECT INSERT UPDATE",
    "partner_quotas": "SELECT INSERT UPDATE",
    "partner_test_applicants": "SELECT INSERT UPDATE DELETE",
    "partner_test_documents": "SELECT INSERT DELETE",
    "partner_test_verifications": "SELECT INSERT UPDATE DELETE",
    "partner_go_live_requests": "SELECT INSERT UPDATE",
    "partner_subscriptions": "SELECT INSERT UPDATE",
    "partner_invoices": "SELECT INSERT UPDATE",
    "partner_audit_logs": "SELECT INSERT",            # append-only
    "partner_face_identities": "SELECT INSERT UPDATE DELETE",  # sandbox mock registry; DELETE: deletion requests
    "partner_face_sessions": "SELECT INSERT UPDATE DELETE",    # DELETE: retention purge
    "platform_admins": "SELECT",                      # created by scripts/manage_partners.py; + column UPDATE below
    "portal_sessions": "SELECT INSERT UPDATE",
    "platform_notifications": "SELECT INSERT",        # + column UPDATE below
    # Platform operations (0020).
    "billing_prices": "SELECT INSERT UPDATE",
    "security_incidents": "SELECT INSERT UPDATE",
    "partner_announcements": "SELECT INSERT",         # + column UPDATE below
    "ocr_resources": "SELECT INSERT UPDATE DELETE",   # superadmin OCR resource library (0023)
    "email_templates": "SELECT INSERT UPDATE DELETE",  # DELETE restores the built-in default
    # Enterprise workflows (0021).
    "verification_attempts": "SELECT INSERT UPDATE",
    "verification_review_tasks": "SELECT INSERT UPDATE",
    "partner_acceptance_decisions": "SELECT INSERT",  # append-only (0024); + column UPDATE below for erasure
    "usage_ledger": "SELECT INSERT UPDATE",
    "invoice_items": "SELECT INSERT",
    "payments": "SELECT INSERT UPDATE",
    "support_issues": "SELECT INSERT UPDATE",
    "partner_notifications": "SELECT INSERT",         # + column UPDATE below (read_at)
    "kyc_ruleset_versions": "SELECT INSERT UPDATE",
    "platform_setting_versions": "SELECT INSERT UPDATE",
}.items()}

# Column-level UPDATE where the row is otherwise immutable for the API.
COLUMN_UPDATES: dict[str, tuple[str, ...]] = {
    "verification_decisions": ("encrypted_fields",),
    "api_keys": ("last_used_at", "revoked_at", "expires_at"),
    "consents": ("revoked_at", "user_id"),            # Phase 17: revocation and pseudonymised erasure
    "organizations": ("active", "daily_session_quota"),  # partner suspension and quota changes
    "platform_admins": ("failed_logins", "locked_until", "last_login_at", "totp_secret_ciphertext",
                        "totp_key_version", "totp_enabled", "totp_last_step", "role", "active"),
    "platform_notifications": ("read_at",),
    "partner_announcements": ("withdrawn_at",),
    "partner_notifications": ("read_at",),
    "partner_acceptance_decisions": ("note_ciphertext", "key_version"),  # erasure clears the partner's note
}

# Records that must never be rewritten or removed by the API role.
APPEND_ONLY = ("audit_logs", "risk_assessments", "manual_reviews", "partner_audit_logs")
SECURITY_DEFINER_FUNCTIONS = ("erase_review_notes(uuid)", "erase_face_identity(uuid)")

# A separate login/connection for the biometric service; never a client credential.
FACE_ROLE = "kyc_biometrics"
FACE_TABLE_PRIVILEGES = {
    "verification_bindings": "SELECT",
    "organizations": "SELECT", "kyc_sessions": "SELECT", "biometric_templates": "SELECT",
    "face_subjects": "SELECT INSERT UPDATE", "face_actors": "SELECT INSERT UPDATE",
    "face_consents": "SELECT INSERT UPDATE", "face_enrollments": "SELECT INSERT UPDATE",
    "face_templates": "SELECT INSERT UPDATE DELETE", "face_capture_sessions": "SELECT INSERT UPDATE DELETE",
    "face_sample_receipts": "SELECT INSERT DELETE", "face_recognition_events": "SELECT INSERT",
    "face_deletions": "SELECT INSERT UPDATE",
}


def face_grant_statements(role=FACE_ROLE, schema="public"):
    namespace, target = _identifier(schema), _identifier(role)
    statements = [f'REVOKE ALL ON ALL TABLES IN SCHEMA {namespace} FROM {target}',
                  f'REVOKE CREATE ON SCHEMA {namespace} FROM {target}',
                  f'GRANT USAGE ON SCHEMA {namespace} TO {target}']
    for table, permissions in FACE_TABLE_PRIVILEGES.items():
        statements.append(f'GRANT {", ".join(permissions.split())} ON {namespace}.{_identifier(table)} TO {target}')
    return statements


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def grant_statements(role: str = API_ROLE, schema: str = "public") -> list[str]:
    """Revoke-then-grant, so a re-run removes privileges added by hand."""
    target, namespace = _identifier(role), _identifier(schema)
    statements = [f'REVOKE ALL ON ALL TABLES IN SCHEMA {namespace} FROM {target}, PUBLIC',
                  f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA {namespace} FROM {target}, PUBLIC',
                  f'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {namespace} FROM {target}, PUBLIC',
                  # Table-level REVOKE leaves separately granted column ACLs
                  # intact. Reset those too, including unknown/new tables.
                  f"""DO $kyc_privileges$
                  DECLARE object record;
                  BEGIN
                    FOR object IN
                      SELECT c.relname, string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum) AS columns
                      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                      JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                      WHERE n.nspname = {_literal(schema)} AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                      GROUP BY c.relname
                    LOOP
                      EXECUTE format('REVOKE ALL (%s) ON TABLE %I.%I FROM %I, PUBLIC',
                                     object.columns, {_literal(schema)}, object.relname, {_literal(role)});
                    END LOOP;
                  END
                  $kyc_privileges$""",
                  f'REVOKE CREATE ON SCHEMA {namespace} FROM {target}, PUBLIC',
                  f'GRANT USAGE ON SCHEMA {namespace} TO {target}']
    for table, privileges in sorted(TABLE_PRIVILEGES.items()):
        statements.append(f'GRANT {", ".join(sorted(privileges))} ON {namespace}.{_identifier(table)} TO {target}')
    for table, columns in sorted(COLUMN_UPDATES.items()):
        statements.append(f'GRANT UPDATE ({", ".join(map(_identifier, columns))}) '
                          f'ON {namespace}.{_identifier(table)} TO {target}')
    for signature in SECURITY_DEFINER_FUNCTIONS:
        name, arguments = signature.split("(", 1)
        statements.append(f'GRANT EXECUTE ON FUNCTION {namespace}.{_identifier(name)}({arguments} TO {target}')
    return statements
