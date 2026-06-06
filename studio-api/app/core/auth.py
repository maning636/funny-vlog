"""
API Token generation, hashing, and validation.

Token format: om_{random32}_{timestamp}
- random32: 32 url-safe base64 characters (no padding) — high entropy
- timestamp: unix epoch seconds — used to detect token age, not for validation

Storage:
- token_hash: bcrypt of the full plain token
- We do NOT store the plain token anywhere
- Last 4 chars of random segment are kept in DB as `prefix` for display only

Lookup strategy:
- Query all non-revoked, non-expired token rows
- bcrypt-verify the candidate against each row's hash (constant-time per row)
- This is acceptable for an admin-style API with a small number of tokens per workspace
"""

import re
import secrets
import time
import base64
from typing import Optional, Tuple

import bcrypt as _bcrypt  # use the bcrypt library directly to avoid passlib/bcrypt compat issues


# bcrypt has a 72-byte input limit. We hash tokens that are well under this (46 bytes
# in our format), so we do not need to truncate. We just document the limit.
_BCRYPT_MAX_BYTES = 72

# Token format: om_{32 url-safe chars}_{digits}
_TOKEN_PATTERN = re.compile(r"^om_([A-Za-z0-9_-]{32})_(\d{10,})$")
_TOKEN_PREFIX = "om_"
_RANDOM_BYTES = 24  # 24 bytes -> 32 chars of base64url without padding


def generate_token() -> Tuple[str, int]:
    """
    Generate a new API token.

    Returns:
        (plain_token, created_at_unix) — plain_token is shown to the user exactly once.

    The plain token format is `om_{32 url-safe chars}_{unix_timestamp}`.
    """
    random_part = base64.urlsafe_b64encode(secrets.token_bytes(_RANDOM_BYTES)).rstrip(b"=").decode("ascii")
    if len(random_part) != 32:
        # Should never happen with 24 bytes, but guard against it
        raise RuntimeError(f"Unexpected random part length: {len(random_part)}")
    created_at = int(time.time())
    plain = f"{_TOKEN_PREFIX}{random_part}_{created_at}"
    return plain, created_at


def hash_token(plain_token: str) -> str:
    """Hash a plain token with bcrypt. The result is safe to store in DB."""
    if not plain_token:
        raise ValueError("plain_token is empty")
    token_bytes = plain_token.encode("utf-8")
    if len(token_bytes) > _BCRYPT_MAX_BYTES:
        raise ValueError(
            f"Token is {len(token_bytes)} bytes; bcrypt max is {_BCRYPT_MAX_BYTES}. "
            "Token format guarantees well under this — investigate before raising the limit."
        )
    # 12 rounds is a good default; raise/lower for performance trade-off
    return _bcrypt.hashpw(token_bytes, _bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_hash(plain_token: str, token_hash: str) -> bool:
    """Constant-time verify a plain token against a stored bcrypt hash."""
    if not plain_token or not token_hash:
        return False
    try:
        return _bcrypt.checkpw(plain_token.encode("utf-8"), token_hash.encode("ascii"))
    except (ValueError, TypeError):
        # Malformed hash
        return False


def token_prefix(plain_token: str) -> str:
    """
    Return a short, non-secret prefix of the token for display in lists.

    Format: `om_{first 4 of random}...{last 4 of random}`.
    Does NOT include the timestamp.
    """
    match = _TOKEN_PATTERN.match(plain_token)
    if not match:
        return "om_????"
    random_part = match.group(1)
    return f"om_{random_part[:4]}...{random_part[-4:]}"


def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    """
    Extract a Bearer token from an HTTP Authorization header.

    Returns the token string, or None if the header is missing/malformed.
    """
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2:
        return None
    scheme, token = parts
    if scheme.lower() != "bearer":
        return None
    token = token.strip()
    if not token:
        return None
    return token


def is_expired(expires_at: Optional[int], now_unix: Optional[int] = None) -> bool:
    """Check whether a unix timestamp (or None) is in the past."""
    if expires_at is None:
        return False
    now = now_unix if now_unix is not None else int(time.time())
    return expires_at <= now


def parse_token_timestamp(plain_token: str) -> Optional[int]:
    """Extract the unix timestamp embedded in a token. Returns None if format is invalid."""
    match = _TOKEN_PATTERN.match(plain_token)
    if not match:
        return None
    return int(match.group(2))
