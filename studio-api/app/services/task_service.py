from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List, Optional
from app.models.task import Task
from app.services.sse_publisher import sse_publisher


class TaskService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_tasks(self, project_id: Optional[int] = None, skip: int = 0, limit: int = 100) -> List[Task]:
        stmt = select(Task).where(Task.deleted_at.is_(None))
        if project_id is not None:
            stmt = stmt.where(Task.project_id == project_id)
        result = await self.db.execute(stmt.offset(skip).limit(limit))
        return result.scalars().all()

    async def get_task(self, task_id: int) -> Optional[Task]:
        result = await self.db.execute(
            select(Task).where(Task.id == task_id, Task.deleted_at.is_(None))
        )
        return result.scalar_one_or_none()

    async def create_task(self, data: dict) -> Task:
        task = Task(**data)
        self.db.add(task)
        await self.db.commit()
        await self.db.refresh(task)
        # Publish SSE event
        await sse_publisher.publish_event(
            task.project_id,
            "task_created",
            {"task_id": task.id, "stage": task.stage, "status": task.status},
        )
        return task

    async def update_progress(self, task_id: int, progress: int, stage: Optional[str] = None) -> Optional[Task]:
        task = await self.get_task(task_id)
        if not task:
            return None
        task.progress = progress
        if stage is not None:
            task.stage = stage
        await self.db.commit()
        await self.db.refresh(task)
        # Publish SSE event (Query-over-Push: notify only, client queries DB)
        await sse_publisher.publish_event(
            task.project_id,
            "progress_updated",
            {"task_id": task.id, "progress": progress, "stage": task.stage},
        )
        return task

    async def update_status(self, task_id: int, status: str, error_message: Optional[str] = None) -> Optional[Task]:
        task = await self.get_task(task_id)
        if not task:
            return None
        task.status = status
        if error_message is not None:
            task.error_message = error_message
        await self.db.commit()
        await self.db.refresh(task)
        event_type = "stage_change" if status == "running" else "completed" if status == "completed" else "error" if status == "failed" else "status_change"
        await sse_publisher.publish_event(
            task.project_id,
            event_type,
            {"task_id": task.id, "status": status, "stage": task.stage, "progress": task.progress},
        )
        return task

    async def soft_delete_task(self, task_id: int) -> bool:
        from datetime import datetime, timezone
        task = await self.get_task(task_id)
        if not task:
            return False
        task.deleted_at = datetime.now(timezone.utc)
        await self.db.commit()
        return True
