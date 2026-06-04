from sqlalchemy import Column, Integer, String, DateTime, ForeignKey
from sqlalchemy.sql import func
from app.core.database import Base


class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    stage = Column(String(100), nullable=False)
    status = Column(
        String(20),
        nullable=False,
        default="pending",
        doc="pending / running / completed / failed / cancelled",
    )
    progress = Column(Integer, nullable=False, default=0, doc="0-100")
    output_path = Column(String(500), nullable=True)
    error_message = Column(String(2000), nullable=True)

    # v0.2.0: retry counters + soft delete
    retry_count = Column(Integer, nullable=False, default=0)
    max_retries = Column(Integer, nullable=False, default=3)
    deleted_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)
