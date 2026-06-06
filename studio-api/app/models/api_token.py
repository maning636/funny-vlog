"""
API Token database model.

Each row represents one issued API token. The plain token is never stored —
only the bcrypt hash and a short display prefix.
"""

from sqlalchemy import Column, Integer, String, DateTime, JSON, Boolean
from sqlalchemy.sql import func
from app.core.database import Base


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id = Column(Integer, primary_key=True, index=True)
    # bcrypt hash of the plain token (om_xxx_xxx)
    token_hash = Column(String(255), nullable=False, unique=True, index=True)
    # Non-secret display prefix, e.g. "om_abcd...wxyz"
    prefix = Column(String(64), nullable=False)
    # Human-readable name for the token (e.g. "CI deployment")
    name = Column(String(100), nullable=False)
    # List of scopes, e.g. ["projects:read", "projects:write", "tokens:manage"]
    scopes = Column(JSON, nullable=False, default=list)
    # Unix timestamp; null means "no expiry"
    expires_at = Column(Integer, nullable=True)
    # When this token was last successfully used (unix)
    last_used_at = Column(Integer, nullable=True)
    # Who created the token (free-form for now, e.g. "admin" or a member id)
    created_by = Column(String(100), nullable=True)
    # Revoked tokens are kept for audit but refused by validation
    revoked = Column(Boolean, nullable=False, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
