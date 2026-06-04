from sqlalchemy import Column, Integer, String, DateTime, JSON
from sqlalchemy.sql import func
from app.core.database import Base


class Project(Base):
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    description = Column(String(1000), nullable=True)

    # v0.2.0: pipeline_type split into three fields
    pipeline_def = Column(String(100), nullable=False, default="animated-explainer")
    render_runtime = Column(String(50), nullable=False, default="hyperframes")
    renderer_family = Column(String(50), nullable=False, default="motion-graphics")

    status = Column(
        String(20),
        nullable=False,
        default="draft",
        doc="draft / ready / rendering / completed / failed",
    )
    stages_config = Column(JSON, nullable=True, default=dict)
    edit_decisions = Column(JSON, nullable=True, default=list)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
