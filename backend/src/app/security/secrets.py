"""Encrypted storage for broker tokens.

Fernet symmetric encryption. Key resolution: macOS Keychain -> ENCRYPTION_KEY
env -> hard fail. A stolen portfolio.db alone must be useless.
"""

import base64
import os

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

_KEYCHAIN_SERVICE = "stock-portfolio"
_KEYCHAIN_ITEM = "encryption-key"


class EncryptionKeyMissingError(RuntimeError):
    pass


def _key_from_keychain() -> bytes | None:
    try:
        import keyring

        stored = keyring.get_password(_KEYCHAIN_SERVICE, _KEYCHAIN_ITEM)
    except ImportError:
        return None
    if stored:
        return str(stored).encode()
    return None


def _generate_and_store_key() -> bytes:
    """Generate a key and persist it to the Keychain so restarts keep working."""
    key = Fernet.generate_key()
    try:
        import keyring

        keyring.set_password(_KEYCHAIN_SERVICE, _KEYCHAIN_ITEM, key.decode())
        return key
    except ImportError as exc:
        raise EncryptionKeyMissingError(
            "No ENCRYPTION_KEY set and keyring is unavailable; cannot store broker tokens safely."
        ) from exc


def _load_key() -> bytes:
    env_key = os.environ.get("ENCRYPTION_KEY") or get_settings().encryption_key
    if env_key:
        return env_key.encode()
    keychain_key = _key_from_keychain()
    if keychain_key:
        return keychain_key
    return _generate_and_store_key()


_fernet: Fernet | None = None


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = Fernet(_load_key())
    return _fernet


def encrypt(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise EncryptionKeyMissingError(
            "Stored token cannot be decrypted; encryption key changed?"
        ) from exc


def mask_account_id(raw: str) -> str:
    """Show only the last four characters of a broker account identifier."""
    if len(raw) <= 4:
        return "****"
    return f"****{raw[-4:]}"


def reset_fernet_for_tests() -> None:
    global _fernet
    _fernet = None


def b64_key_hint() -> str:
    return base64.urlsafe_b64encode(_load_key())[:8].decode()
