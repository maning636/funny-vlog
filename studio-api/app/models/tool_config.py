from sqlalchemy import Column, Integer, String, Boolean, DateTime, JSON
from sqlalchemy.sql import func
from app.core.database import Base


class ToolConfig(Base):
    __tablename__ = "tool_configs"

    id = Column(Integer, primary_key=True, index=True)
    tool_name = Column(String(100), nullable=False, unique=True, index=True)

    # v0.2.0: encrypted API key storage (AES-256-GCM)
    api_key_encrypted = Column(String(1000), nullable=True)

    is_active = Column(Boolean, nullable=False, default=True)
    quota_remaining = Column(Integer, nullable=True)
    config = Column(JSON, nullable=True, default=dict)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
