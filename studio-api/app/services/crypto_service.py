import os
import base64
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.core.config import get_settings

settings = get_settings()

# Load master key once at startup and keep in memory only
_master_key: bytes | None = None


def _get_master_key() -> bytes:
    global _master_key
    if _master_key is not None:
        return _master_key
    key_b64 = settings.MASTER_KEY
    if not key_b64:
        raise RuntimeError(
            "MASTER_KEY is not set. "
            "Set a 32-byte base64-encoded key in the MASTER_KEY environment variable."
        )
    _master_key = base64.urlsafe_b64decode(key_b64)
    return _master_key


def encrypt_api_key(plaintext: str) -> str:
    """Encrypt an API key using AES-256-GCM. Returns base64(nonce + ciphertext + tag)."""
    key = _get_master_key()
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
    combined = nonce + ciphertext
    return base64.urlsafe_b64encode(combined).decode("ascii")


def decrypt_api_key(encrypted_b64: str) -> str:
    """Decrypt an API key encrypted with AES-256-GCM."""
    key = _get_master_key()
    aesgcm = AESGCM(key)
    combined = base64.urlsafe_b64decode(encrypted_b64)
    nonce = combined[:12]
    ciphertext = combined[12:]
    plaintext = aesgcm.decrypt(nonce, ciphertext, None)
    return plaintext.decode("utf-8")
