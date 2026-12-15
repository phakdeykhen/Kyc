"""Two-factor authentication (TOTP) for partner users and superadmins.

The shared secret is sealed with the PII keyring (AES-256-GCM, bound to the account) and is
shown once, at setup. Without PII_ENCRYPTION_KEYS two-factor setup answers 503.
"""

from fastapi import HTTPException

from kyc.partners.security import new_totp_secret, provisioning_uri, verify_password, verify_totp


def _cipher(state):
    cipher = getattr(state, "field_cipher", None)
    if cipher is None:
        raise HTTPException(503, detail="Two-factor authentication needs PII_ENCRYPTION_KEYS to be configured.")
    return cipher


def _context(account) -> str:
    return f"portal-totp:{type(account).__name__}:{account.id}"


def begin_setup(account, state) -> dict:
    if account.totp_enabled:
        raise HTTPException(409, detail="Two-factor authentication is already on.")
    secret = new_totp_secret()
    account.totp_secret_ciphertext, account.totp_key_version = _cipher(state).seal(secret, _context(account))
    account.totp_last_step = None
    return {"secret": secret, "otpauth_uri": provisioning_uri(secret, account.email)}


def check_code(account, code: str, state) -> bool:
    """Consume one TOTP time step. False when wrong or already used."""
    if account.totp_secret_ciphertext is None:
        return False
    secret = _cipher(state).open(account.totp_secret_ciphertext, account.totp_key_version, _context(account))
    step = verify_totp(secret, code, account.totp_last_step)
    if step is None:
        return False
    account.totp_last_step = step
    return True


def enable(account, code: str, state) -> None:
    if account.totp_enabled:
        raise HTTPException(409, detail="Two-factor authentication is already on.")
    if not check_code(account, code, state):
        raise HTTPException(422, detail="That code is not valid. Check your authenticator's clock and try again.")
    account.totp_enabled = True


def disable(account, code: str, password: str, state) -> None:
    if not account.totp_enabled:
        raise HTTPException(409, detail="Two-factor authentication is not on.")
    if not verify_password(password, account.password_hash) or not check_code(account, code, state):
        raise HTTPException(422, detail="Password or code is not valid.")
    account.totp_enabled = False
    account.totp_secret_ciphertext = None
    account.totp_key_version = None
    account.totp_last_step = None
