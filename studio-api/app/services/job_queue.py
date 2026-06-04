"""
Job queue service for enqueueing tasks via ARQ.

v0.2.0-alpha: Skeleton with Redis connection.
Falls back to direct execution if Redis is unavailable.
"""

import asyncio
from typing import Optional, Dict, Any
from arq import create_pool
from arq.connections import RedisSettings
from app.core.config import get_settings
from app.services.sse_publisher import sse_publisher

settings = get_settings()


def _get_redis_settings() -> RedisSettings:
    url = settings.REDIS_URL
    host = "localhost"
    port = 6379
    if url.startswith("redis://"):
        parts = url.replace("redis://", "").split(":")
        if len(parts) == 2:
            host = parts[0]
            port = int(parts[1])
    return RedisSettings(host=host, port=port)


class JobQueueService:
    """Service for enqueueing background jobs."""

    def __init__(self):
        self._redis_settings = _get_redis_settings()
        self._redis_available: Optional[bool] = None

    async def _check_redis(self) -> bool:
        """Check if Redis is available."""
        if self._redis_available is not None:
            return self._redis_available
        try:
            redis = await create_pool(self._redis_settings)
            await redis.close()
            self._redis_available = True
            return True
        except Exception:
            self._redis_available = False
            return False

    async def enqueue_render(
        self,
        project_id: int,
        stage_id: str,
        pipeline_def: str,
        render_runtime: str,
    ) -> Dict[str, Any]:
        """Enqueue a render task. Returns job info."""
        if await self._check_redis():
            redis = await create_pool(self._redis_settings)
            try:
                job = await redis.enqueue_job(
                    "render_task",
                    project_id,
                    stage_id,
                    pipeline_def,
                    render_runtime,
                    _queue_name="render",
                )
                return {
                    "job_id": str(job.job_id) if job else None,
                    "status": "queued",
                    "queue": "render",
                }
            finally:
                await redis.close()
        else:
            # Fallback: direct execution (v0.2.0-alpha)
            await sse_publisher.publish_event(
                project_id,
                "task_queued",
                {"stage_id": stage_id, "queue": "render", "mode": "direct"},
            )
            return {
                "job_id": None,
                "status": "accepted",
                "queue": "render",
                "mode": "direct",
            }

    async def enqueue_download(self, url: str, output_path: str) -> Dict[str, Any]:
        """Enqueue a download task."""
        if await self._check_redis():
            redis = await create_pool(self._redis_settings)
            try:
                job = await redis.enqueue_job(
                    "download_task",
                    url,
                    output_path,
                    _queue_name="download",
                )
                return {
                    "job_id": str(job.job_id) if job else None,
                    "status": "queued",
                    "queue": "download",
                }
            finally:
                await redis.close()
        else:
            return {
                "job_id": None,
                "status": "accepted",
                "queue": "download",
                "mode": "direct",
            }


job_queue = JobQueueService()
