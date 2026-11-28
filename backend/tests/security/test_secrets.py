"""Token encryption and the log redaction filter."""

import logging

from cryptography.fernet import Fernet

from app.logging import RedactionFilter
from app.security import secrets


def test_encrypt_decrypt_round_trip(monkeypatch) -> None:
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    secrets.reset_fernet_for_tests()
    token = "kite-access-token-abc123"
    ciphertext = secrets.encrypt(token)
    assert ciphertext != token
    assert token not in ciphertext
    assert secrets.decrypt(ciphertext) == token
    secrets.reset_fernet_for_tests()


def test_mask_account_id() -> None:
    assert secrets.mask_account_id("AB1234") == "****1234"
    assert secrets.mask_account_id("XX") == "****"


def test_redaction_filter_strips_tokens() -> None:
    filt = RedactionFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="auth failed access_token=supersecret123 jwtToken: eyJhbGciOiJIUzUxMiJ9",
        args=(),
        exc_info=None,
    )
    filt.filter(record)
    assert "supersecret123" not in record.msg
    assert "eyJhbGciOiJIUzUxMiJ9" not in record.msg
    assert "<redacted>" in record.msg


def test_redaction_filter_passes_clean_messages() -> None:
    filt = RedactionFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="sync complete for 3 accounts",
        args=(),
        exc_info=None,
    )
    filt.filter(record)
    assert record.msg == "sync complete for 3 accounts"
