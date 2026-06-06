"""Tests for crypto_service — AES-256-GCM encrypt/decrypt round-trip."""
import os
import base64
import pytest

from app.services import crypto_service
from app.core.config import Settings


# Fixed key for deterministic tests; set once at module import.
_TEST_KEY = base64.urlsafe_b64encode(b"\x00" * 32).decode("ascii")


@pytest.fixture(autouse=True)
def _set_master_key(monkeypatch):
    """Reset module-level master-key cache and inject a known settings object.

    crypto_service captures ``settings`` at import time, so we must patch the
    bound name on that module — not the factory in app.core.config.
    """
    test_settings = Settings(MASTER_KEY=_TEST_KEY)
    monkeypatch.setattr(crypto_service, "settings", test_settings)
    # Reset cached state in the crypto service so each test re-reads MASTER_KEY.
    crypto_service._master_key = None
    yield
    crypto_service._master_key = None


class TestRoundTrip:
    def test_simple_string(self):
        plain = "hello world"
        enc = crypto_service.encrypt_api_key(plain)
        assert enc != plain
        assert crypto_service.decrypt_api_key(enc) == plain

    def test_api_key_shape(self):
        plain = "sk-proj-abc123_DEF456ghi789"
        enc = crypto_service.encrypt_api_key(plain)
        assert crypto_service.decrypt_api_key(enc) == plain

    def test_empty_string(self):
        # AES-GCM accepts empty plaintext; round-trip must yield empty string.
        enc = crypto_service.encrypt_api_key("")
        assert crypto_service.decrypt_api_key(enc) == ""

    def test_unicode(self):
        plain = "密钥🔑αβγ"
        enc = crypto_service.encrypt_api_key(plain)
        assert crypto_service.decrypt_api_key(enc) == plain

    def test_very_long_string(self):
        plain = "x" * 100_000
        enc = crypto_service.encrypt_api_key(plain)
        assert crypto_service.decrypt_api_key(enc) == plain

    def test_whitespace_and_control_chars(self):
        plain = "line1\nline2\tcol\r\n\x00\x01\x02"
        enc = crypto_service.encrypt_api_key(plain)
        assert crypto_service.decrypt_api_key(enc) == plain


class TestCiphertextProperties:
    def test_encrypt_produces_urlsafe_base64(self):
        enc = crypto_service.encrypt_api_key("test")
        # urlsafe base64: only [A-Za-z0-9-_=]
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_=")
        assert all(c in allowed for c in enc)

    def test_encrypt_nondeterministic(self):
        # AES-GCM uses a random nonce, so two encrypts of the same plaintext
        # must produce different ciphertexts.
        a = crypto_service.encrypt_api_key("same input")
        b = crypto_service.encrypt_api_key("same input")
        assert a != b
        # Both must still decrypt to the same plaintext.
        assert crypto_service.decrypt_api_key(a) == "same input"
        assert crypto_service.decrypt_api_key(b) == "same input"

    def test_encrypt_includes_nonce_and_tag(self):
        # nonce(12) + ciphertext(N) + tag(16) = base64 length must be enough
        # for at least nonce + tag. For "x" plaintext, length is 1 byte.
        enc = crypto_service.encrypt_api_key("x")
        raw = base64.urlsafe_b64decode(enc)
        assert len(raw) >= 12 + 16 + 1  # nonce + tag + at least 1 byte


class TestFailureModes:
    def test_missing_master_key_raises(self, monkeypatch):
        monkeypatch.setattr(crypto_service, "settings", Settings(MASTER_KEY=""))
        crypto_service._master_key = None
        with pytest.raises(RuntimeError, match="MASTER_KEY"):
            crypto_service.encrypt_api_key("anything")

    def test_invalid_master_key_length_raises(self, monkeypatch):
        bad_key = base64.urlsafe_b64encode(b"too_short").decode("ascii")
        monkeypatch.setattr(crypto_service, "settings", Settings(MASTER_KEY=bad_key))
        crypto_service._master_key = None
        with pytest.raises(Exception):  # InvalidKey from cryptography
            crypto_service.encrypt_api_key("anything")

    def test_tampered_ciphertext_raises(self):
        enc = crypto_service.encrypt_api_key("important")
        raw = bytearray(base64.urlsafe_b64decode(enc))
        # Flip a byte in the middle (ciphertext region) to break GCM auth.
        raw[15] ^= 0xFF
        tampered = base64.urlsafe_b64encode(bytes(raw)).decode("ascii")
        with pytest.raises(Exception):  # InvalidTag from cryptography
            crypto_service.decrypt_api_key(tampered)

    def test_truncated_ciphertext_raises(self):
        enc = crypto_service.encrypt_api_key("important")
        raw = base64.urlsafe_b64decode(enc)
        truncated = base64.urlsafe_b64encode(raw[:-5]).decode("ascii")
        with pytest.raises(Exception):
            crypto_service.decrypt_api_key(truncated)

    def test_garbage_input_raises(self):
        with pytest.raises(Exception):
            crypto_service.decrypt_api_key("not_valid_base64!!!@@@")
