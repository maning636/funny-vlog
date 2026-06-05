"""
ARQ Worker configuration for OpenMontage Studio.

Queues:
- render_queue: CPU-intensive video rendering (max_jobs=2)
- download_queue: I/O-intensive asset downloads (max_jobs=8)
"""

import os
from arq import create_pool
from arq.connections import RedisSettings
from app.core.config import get_settings
from app.services.pipeline_runner import PipelineRunner

settings = get_settings()


def get_redis_settings() -> RedisSettings:
    """Parse REDIS_URL into RedisSettings."""
    url = settings.REDIS_URL
    # Default fallback
    host = "localhost"
    port = 6379
    if url.startswith("redis://"):
        parts = url.replace("redis://", "").split(":")
        if len(parts) == 2:
            host = parts[0]
            port = int(parts[1])
    return RedisSettings(host=host, port=port)


# ---- Worker Functions ----

async def render_task(ctx, project_id: int, stage_id: str, pipeline_def: str, render_runtime: str):
    """Render task - CPU intensive. Runs in worker process."""
    runner = PipelineRunner()
    result = await runner.run_stage(
        project_id=project_id,
        stage_id=stage_id,
        pipeline_def=pipeline_def,
        render_runtime=render_runtime,
        timeout_seconds=settings.REMOTION_TIMEOUT_SECONDS if render_runtime == "remotion" else 300,
    )
    return {
        "project_id": project_id,
        "stage_id": stage_id,
        "status": "completed" if result.get("success") else "failed",
        "output_path": result.get("output_path"),
        "error": result.get("error"),
        "result": result,
    }


async def download_task(ctx, url: str, output_path: str):
    """Download task - I/O intensive. Runs in worker process."""
    # Phase 4: integrate actual download logic
    return {"url": url, "output_path": output_path, "status": "completed"}


# ---- Worker Settings ----

class WorkerSettings:
    """ARQ Worker settings for render queue."""

    redis_settings = get_redis_settings()
    functions = [render_task, download_task]
    # CPU-intensive: limit concurrent renders
    max_jobs = 2
    job_timeout = 900  # 15 minutes
    retry_jobs = True
    max_tries = 3


class DownloadWorkerSettings:
    """ARQ Worker settings for download queue."""

    redis_settings = get_redis_settings()
    functions = [download_task]
    # I/O-intensive: higher concurrency
    max_jobs = 8
    job_timeout = 300  # 5 minutes
    retry_jobs = True
    max_tries = 3


# ---- Enqueue Helpers ----

async def enqueue_render(project_id: int, stage_id: str, pipeline_def: str, render_runtime: str):
    """Enqueue a render task."""
    redis = await create_pool(get_redis_settings())
    job = await redis.enqueue_job(
        "render_task",
        project_id,
        stage_id,
        pipeline_def,
        render_runtime,
        _queue_name="render",
    )
    await redis.close()
    return job


async def enqueue_download(url: str, output_path: str):
    """Enqueue a download task."""
    redis = await create_pool(get_redis_settings())
    job = await redis.enqueue_job(
        "download_task",
        url,
        output_path,
        _queue_name="download",
    )
    await redis.close()
    return job
