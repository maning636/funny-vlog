from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.core.database import get_db
from app.services.task_service import TaskService
from app.services.project_service import ProjectService
from app.services.job_queue import job_queue
from app.services.pipeline_parser import (
    PipelineParseError,
    resolve_pipeline_for_project,
)
from app.services.pipeline_loader import PipelineLoader
from pydantic import BaseModel, Field
from datetime import datetime

router = APIRouter(prefix="/tasks", tags=["tasks"])


class TaskCreate(BaseModel):
    project_id: int
    stage: str = Field(..., max_length=100)
    status: str | None = Field(default="pending", max_length=20)
    max_retries: int | None = Field(default=3, ge=0, le=10)


class TaskUpdate(BaseModel):
    stage: str | None = Field(None, max_length=100)
    status: str | None = Field(None, max_length=20)
    progress: int | None = Field(None, ge=0, le=100)
    output_path: str | None = Field(None, max_length=500)
    error_message: str | None = Field(None, max_length=2000)


class TaskOut(BaseModel):
    id: int
    project_id: int
    stage: str
    status: str
    progress: int
    output_path: str | None
    error_message: str | None
    retry_count: int
    max_retries: int
    created_at: datetime
    completed_at: datetime | None

    class Config:
        from_attributes = True


@router.get("/", response_model=List[TaskOut])
async def list_tasks(project_id: int | None = None, skip: int = 0, limit: int = 100, db: AsyncSession = Depends(get_db)):
    svc = TaskService(db)
    return await svc.list_tasks(project_id=project_id, skip=skip, limit=limit)


@router.post("/", response_model=TaskOut, status_code=201)
async def create_task(payload: TaskCreate, db: AsyncSession = Depends(get_db)):
    svc = TaskService(db)
    return await svc.create_task(payload.model_dump(exclude_unset=True))


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(task_id: int, db: AsyncSession = Depends(get_db)):
    svc = TaskService(db)
    task = await svc.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.put("/{task_id}", response_model=TaskOut)
async def update_task(task_id: int, payload: TaskUpdate, db: AsyncSession = Depends(get_db)):
    svc = TaskService(db)
    task = await svc.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(task, key, value)
    await db.commit()
    await db.refresh(task)
    return task


@router.post("/{task_id}/execute", status_code=202)
async def execute_task(task_id: int, db: AsyncSession = Depends(get_db)):
    """Resolve pipeline_def from the project record and dispatch the task.

    Precedence for pipeline resolution:
      1. project.pipeline_def (JSON) — parsed and validated inline.
      2. project.pipeline_type (String) — falls back to the YAML loader.

    Errors:
      404 — task not found
      404 — project referenced by the task does not exist
      400 — pipeline_def is malformed (missing keys, wrong types, …)
      400 — requested stage is not defined in the resolved pipeline
    """
    svc = TaskService(db)
    task = await svc.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # 1. Resolve project
    project_svc = ProjectService(db)
    project = await project_svc.get_project(task.project_id)
    if not project:
        await svc.update_status(
            task_id, "failed", error_message="Project not found"
        )
        raise HTTPException(
            status_code=404,
            detail=f"Project {task.project_id} not found for task {task_id}",
        )

    # 2. Parse pipeline_def (JSON takes precedence over pipeline_type fallback)
    loader = PipelineLoader()
    try:
        parsed = resolve_pipeline_for_project(
            pipeline_def_json=project.pipeline_def,
            pipeline_type=project.pipeline_type,
            loader=loader,
        )
    except PipelineParseError as exc:
        await svc.update_status(task_id, "failed", error_message=str(exc))
        raise HTTPException(status_code=400, detail=f"Invalid pipeline_def: {exc}")

    # 3. Validate stage is defined in the pipeline
    stage_ids = {s["id"] for s in parsed["stages"]}
    if task.stage not in stage_ids:
        await svc.update_status(
            task_id,
            "failed",
            error_message=f"Stage {task.stage!r} not in pipeline {parsed['name']!r}",
        )
        raise HTTPException(
            status_code=400,
            detail=(
                f"Stage {task.stage!r} is not defined in pipeline "
                f"{parsed['name']!r}. Available stages: {sorted(stage_ids)}"
            ),
        )

    pipeline_def_name = parsed["name"]
    render_runtime = project.render_runtime

    # 4. Update status to running and dispatch
    await svc.update_status(task_id, "running")
    try:
        job_info = await job_queue.enqueue_render(
            project_id=task.project_id,
            stage_id=task.stage,
            pipeline_def=pipeline_def_name,
            render_runtime=render_runtime,
        )
    except Exception as exc:  # noqa: BLE001 - report and mark failed
        await svc.update_status(
            task_id, "failed", error_message=f"enqueue failed: {exc}"
        )
        raise HTTPException(status_code=500, detail=f"Failed to enqueue job: {exc}")

    # If direct mode (no Redis), simulate progress
    if job_info.get("mode") == "direct":
        await svc.update_progress(task_id, 25, task.stage)
        await svc.update_progress(task_id, 50, task.stage)
        await svc.update_progress(task_id, 75, task.stage)
        await svc.update_progress(task_id, 100, task.stage)
        await svc.update_status(task_id, "completed")

    return {
        "task_id": task_id,
        "status": "accepted",
        "pipeline_def": pipeline_def_name,
        "render_runtime": render_runtime,
        "stages": [s["id"] for s in parsed["stages"]],
        "job": job_info,
    }


@router.post("/{task_id}/cancel", status_code=200)
async def cancel_task(task_id: int, db: AsyncSession = Depends(get_db)):
    svc = TaskService(db)
    task = await svc.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    await svc.update_status(task_id, "cancelled")
    return {"task_id": task_id, "status": "cancelled"}
