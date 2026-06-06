"""Tests for app.core.auth — token generation, hashing, and header parsing."""

import re
import time

import pytest

from app.core.auth import (
    extract_bearer_token,
    generate_token,
    hash_token,
    is_expired,
    parse_token_timestamp,
    token_prefix,
    verify_hash,
)


class TestGenerateToken:
    def test_returns_string_and_unix_int(self):
        plain, ts = generate_token()
        assert isinstance(plain, str)
        assert isinstance(ts, int)
        assert ts > 1_700_000_000  # sanity: > 2023-11

    def test_format_is_om_random32_timestamp(self):
        plain, _ = generate_token()
        assert re.match(r"^om_[A-Za-z0-9_-]{32}_\d{10,}$", plain)

    def test_each_token_is_unique(self):
        seen = set()
        for _ in range(200):
            plain, _ = generate_token()
            assert plain not in seen
            seen.add(plain)

    def test_random_part_has_high_entropy(self):
        samples = [generate_token()[0] for _ in range(50)]
        # The 32-char random segments should all be distinct and not share long prefixes
        random_parts = [s.split("_")[1] for s in samples]
        assert len(set(random_parts)) == 50


class TestHashAndVerify:
    def test_hash_and_verify_roundtrip(self):
        plain, _ = generate_token()
        h = hash_token(plain)
        assert h != plain
        assert verify_hash(plain, h) is True

    def test_verify_rejects_wrong_token(self):
        plain_a, _ = generate_token()
        plain_b, _ = generate_token()
        h = hash_token(plain_a)
        assert verify_hash(plain_b, h) is False

    def test_verify_rejects_empty(self):
        h = hash_token("om_some_token")
        assert verify_hash("", h) is False
        assert verify_hash("om_some_token", "") is False

    def test_verify_rejects_malformed_hash(self):
        assert verify_hash("om_abc", "not-a-bcrypt-hash") is False


class TestExtractBearerToken:
    def test_extracts_bearer(self):
        assert extract_bearer_token("Bearer om_abc_def_123") == "om_abc_def_123"

    def test_case_insensitive_scheme(self):
        assert extract_bearer_token("bearer om_abc_123") == "om_abc_123"
        assert extract_bearer_token("BEARER om_abc_123") == "om_abc_123"

    def test_returns_none_on_missing_header(self):
        assert extract_bearer_token(None) is None
        assert extract_bearer_token("") is None

    def test_returns_none_on_wrong_scheme(self):
        assert extract_bearer_token("Basic dXNlcjpwYXNz") is None

    def test_returns_none_on_missing_token(self):
        assert extract_bearer_token("Bearer ") is None
        assert extract_bearer_token("Bearer") is None

    def test_handles_extra_whitespace(self):
        assert extract_bearer_token("  Bearer  om_abc_123  ") == "om_abc_123"


class TestIsExpired:
    def test_none_means_no_expiry(self):
        assert is_expired(None) is False
        assert is_expired(None, now_unix=1_000_000) is False

    def test_future_timestamp_not_expired(self):
        assert is_expired(2_000_000_000, now_unix=1_700_000_000) is False

    def test_past_timestamp_expired(self):
        assert is_expired(1_000_000, now_unix=1_700_000_000) is True

    def test_exact_boundary_is_expired(self):
        # expires_at == now means "expired at this instant"
        assert is_expired(1_700_000_000, now_unix=1_700_000_000) is True


class TestTokenPrefix:
    def test_prefix_format(self):
        plain, _ = generate_token()
        p = token_prefix(plain)
        assert p.startswith("om_")
        assert "..." in p

    def test_prefix_garbage_input(self):
        assert token_prefix("not-a-token") == "om_????"

    def test_prefix_omits_timestamp(self):
        plain, _ = generate_token()
        timestamp = plain.split("_")[-1]
        p = token_prefix(plain)
        assert timestamp not in p


class TestParseTokenTimestamp:
    def test_extracts_unix_seconds(self):
        plain, ts = generate_token()
        assert parse_token_timestamp(plain) == ts

    def test_returns_none_for_garbage(self):
        assert parse_token_timestamp("foo") is None
        assert parse_token_timestamp("om_xxx") is None
        assert parse_token_timestamp("om_tooshort_1234567890") is None  # 8 chars
