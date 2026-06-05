from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.core.database import get_db
from app.services.task_service import TaskService
from app.services.project_service import ProjectService
from app.services.job_queue import job_queue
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
    svc = TaskService(db)
    task = await svc.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    # Resolve pipeline_def and render_runtime from project
    project_svc = ProjectService(db)
    project = await project_svc.get_project(task.project_id)
    pipeline_def = project.pipeline_def if project else "animated-explainer"
    render_runtime = project.render_runtime if project else "hyperframes"

    # Update status to running
    await svc.update_status(task_id, "running")
    # Try to enqueue via ARQ; fallback to direct execution
    job_info = await job_queue.enqueue_render(
        project_id=task.project_id,
        stage_id=task.stage,
        pipeline_def=pipeline_def,
        render_runtime=render_runtime,
    )
    # If direct mode (no Redis), simulate progress
    if job_info.get("mode") == "direct":
        await svc.update_progress(task_id, 25, task.stage)
        await svc.update_progress(task_id, 50, task.stage)
        await svc.update_progress(task_id, 75, task.stage)
        await svc.update_progress(task_id, 100, task.stage)
        await svc.update_status(task_id, "completed")
    return {"task_id": task_id, "status": "accepted", "job": job_info}


@router.post("/{task_id}/cancel", status_code=200)
async def cancel_task(task_id: int, db: AsyncSession = Depends(get_db)):
    svc = TaskService(db)
    task = await svc.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    await svc.update_status(task_id, "cancelled")
    return {"task_id": task_id, "status": "cancelled"}
