"""Field-level encryption using MultiFernet from Settings.field_encryption_keys."""

from typing import Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.settings import get_settings


def _fernet() -> MultiFernet:
    keys = get_settings().field_encryption_keys
    return MultiFernet([Fernet(k.encode("utf-8") if isinstance(k, str) else k) for k in keys])


def seal_document(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def open_document(data: bytes) -> bytes:
    return _fernet().decrypt(data)


def encrypt_text(plaintext: str) -> str:
    """Encrypt a sensitive string with the primary Fernet key."""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_text(token: str) -> str:
    """Decrypt a Fernet token using any configured key."""
    return _fernet().decrypt(token.encode("utf-8")).decode("utf-8")


def is_encrypted_token(value: Optional[str]) -> bool:
    """Return True if value can be decrypted with the configured Fernet keys."""
    if not value:
        return False
    try:
        decrypt_text(value)
        return True
    except (InvalidToken, ValueError, TypeError):
        return False


def mask_account_number(account_number: str) -> str:
    """Return a masked bank account number such as ``****1234``."""
    cleaned = (account_number or "").strip()
    if len(cleaned) <= 4:
        return "****"
    return "****" + cleaned[-4:]
