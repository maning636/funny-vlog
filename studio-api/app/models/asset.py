from sqlalchemy import Column, Integer, String, DateTime, JSON, ForeignKey, BigInteger
from sqlalchemy.sql import func
from app.core.database import Base


class Asset(Base):
    __tablename__ = "assets"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String(50), nullable=False, doc="image / video / audio / text / font")
    tool = Column(String(100), nullable=True)
    file_path = Column(String(500), nullable=False)
    meta = Column(JSON, nullable=True, default=dict)

    # v0.2.0: integrity checksum
    checksum = Column(String(64), nullable=True, doc="SHA-256")

    # Upload API fields (P1-4)
    filename = Column(String(255), nullable=True, doc="Stored safe filename")
    original_name = Column(String(255), nullable=True, doc="Original uploaded filename")
    mime_type = Column(String(100), nullable=True)
    size = Column(BigInteger, nullable=True, doc="File size in bytes")
    storage_path = Column(String(500), nullable=True, doc="Relative storage path")
    uploader_id = Column(Integer, nullable=True)
    scan_status = Column(
        String(20),
        nullable=False,
        default="pending",
        doc="pending / clean / infected / error",
    )

    created_at = Column(DateTime(timezone=True), server_default=func.now())
