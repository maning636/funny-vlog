from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Any
from app.core.database import get_db
from app.services.project_service import ProjectService
from app.services.task_service import TaskService
from app.services.pipeline_runner import PipelineRunner
from app.services.job_queue import job_queue
from app.services.pipeline_parser import (
    PipelineParseError,
    parse_pipeline_def,
)
from pydantic import BaseModel, Field, field_validator
from datetime import datetime

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(None, max_length=1000)
    # v0.2.0: pipeline_type is the name used to look up the YAML default.
    pipeline_type: str = Field(default="animated-explainer", max_length=100)
    # v0.2.0: full pipeline definition as JSON. When set, overrides the YAML
    # default referenced by pipeline_type.
    pipeline_def: dict | None = None
    render_runtime: str = Field(default="hyperframes", max_length=50)
    renderer_family: str = Field(default="motion-graphics", max_length=50)
    stages_config: dict | None = None

    @field_validator("pipeline_def")
    @classmethod
    def _validate_pipeline_def(cls, v: dict | None) -> dict | None:
        if v is None:
            return v
        try:
            parse_pipeline_def(v)
        except PipelineParseError as exc:
            raise ValueError(str(exc))
        return v


class ProjectUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = Field(None, max_length=1000)
    pipeline_type: str | None = Field(None, max_length=100)
    pipeline_def: dict | None = None
    render_runtime: str | None = Field(None, max_length=50)
    renderer_family: str | None = Field(None, max_length=50)
    status: str | None = Field(None, max_length=20)
    stages_config: dict | None = None
    edit_decisions: list | None = None

    @field_validator("pipeline_def")
    @classmethod
    def _validate_pipeline_def(cls, v: dict | None) -> dict | None:
        if v is None:
            return v
        try:
            parse_pipeline_def(v)
        except PipelineParseError as exc:
            raise ValueError(str(exc))
        return v


class ProjectOut(BaseModel):
    id: int
    name: str
    description: str | None
    pipeline_type: str
    pipeline_def: dict | None
    render_runtime: str
    renderer_family: str
    status: str
    stages_config: dict | None
    edit_decisions: list | None
    created_at: datetime
    updated_at: datetime | None

    class Config:
        from_attributes = True


@router.get("/", response_model=List[ProjectOut])
async def list_projects(skip: int = 0, limit: int = 100, db: AsyncSession = Depends(get_db)):
    svc = ProjectService(db)
    return await svc.list_projects(skip=skip, limit=limit)


@router.post("/", response_model=ProjectOut, status_code=201)
async def create_project(payload: ProjectCreate, db: AsyncSession = Depends(get_db)):
    svc = ProjectService(db)
    return await svc.create_project(payload.model_dump(exclude_unset=True))


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: int, db: AsyncSession = Depends(get_db)):
    svc = ProjectService(db)
    project = await svc.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.put("/{project_id}", response_model=ProjectOut)
async def update_project(project_id: int, payload: ProjectUpdate, db: AsyncSession = Depends(get_db)):
    svc = ProjectService(db)
    project = await svc.update_project(project_id, payload.model_dump(exclude_unset=True))
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.delete("/{project_id}", status_code=204)
async def delete_project(project_id: int, db: AsyncSession = Depends(get_db)):
    svc = ProjectService(db)
    ok = await svc.delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Project not found")
    return None


# ---- Pipeline execution ----

async def _run_pipeline_background(project_id: int, pipeline_type: str, render_runtime: str):
    """Background task: run pipeline and update project status."""
    from app.core.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        svc = ProjectService(db)
        runner = PipelineRunner()
        await svc.update_project(project_id, {"status": "rendering"})
        result = await runner.run_pipeline(
            project_id=project_id,
            pipeline_def=pipeline_type,
            render_runtime=render_runtime,
        )
        final_status = "completed" if result.get("all_succeeded") else "failed"
        await svc.update_project(project_id, {"status": final_status})


@router.post("/{project_id}/render", status_code=202)
async def render_project(project_id: int, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    """Trigger full pipeline render for a project. Returns 202 immediately."""
    svc = ProjectService(db)
    project = await svc.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    pipeline_name = (
        (project.pipeline_def or {}).get("name")
        if project.pipeline_def
        else project.pipeline_type
    )

    # Try ARQ enqueue first
    job_info = await job_queue.enqueue_render(
        project_id=project_id,
        stage_id="__full_pipeline__",
        pipeline_def=pipeline_name,
        render_runtime=project.render_runtime,
    )

    if job_info.get("mode") == "direct":
        # No Redis: run in background task
        background_tasks.add_task(
            _run_pipeline_background,
            project_id,
            pipeline_name,
            project.render_runtime,
        )

    return {
        "project_id": project_id,
        "status": "accepted",
        "pipeline_def": pipeline_name,
        "render_runtime": project.render_runtime,
        "job": job_info,
    }


@router.post("/{project_id}/render/{stage_id}", status_code=202)
async def render_stage(project_id: int, stage_id: str, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    """Trigger single stage render for a project. Returns 202 immediately."""
    svc = ProjectService(db)
    project = await svc.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    pipeline_name = (
        (project.pipeline_def or {}).get("name")
        if project.pipeline_def
        else project.pipeline_type
    )

    job_info = await job_queue.enqueue_render(
        project_id=project_id,
        stage_id=stage_id,
        pipeline_def=pipeline_name,
        render_runtime=project.render_runtime,
    )

    if job_info.get("mode") == "direct":
        async def _run_stage_bg(pid: int, sid: str, pdef: str, rt: str):
            from app.core.database import AsyncSessionLocal
            async with AsyncSessionLocal() as db2:
                runner = PipelineRunner()
                await runner.run_stage(pid, sid, pdef, rt)

        background_tasks.add_task(_run_stage_bg, project_id, stage_id, pipeline_name, project.render_runtime)

    return {
        "project_id": project_id,
        "stage_id": stage_id,
        "status": "accepted",
        "job": job_info,
    }
