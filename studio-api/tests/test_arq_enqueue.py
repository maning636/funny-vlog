"""Tests for JobQueueService — ARQ enqueue, direct-mode fallback, status query."""
import asyncio
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from app.services.job_queue import JobQueueService, _get_redis_settings
from app.core.config import Settings


def _make_settings(redis_url: str = "redis://localhost:6379") -> Settings:
    return Settings(REDIS_URL=redis_url)


@pytest.fixture
def svc() -> JobQueueService:
    s = JobQueueService()
    # Force unknown state so each test controls it explicitly.
    s._redis_available = None
    return s


def _fake_redis_pool(job_id: str = "abc-123"):
    """Build a mock that quacks like the ARQ Redis pool."""
    pool = MagicMock()
    job = MagicMock()
    job.job_id = job_id
    pool.enqueue_job = AsyncMock(return_value=job)
    pool.close = AsyncMock(return_value=None)
    return pool


def _patched_create_pool(pool: MagicMock):
    """Return a coroutine factory that returns the given pool."""
    async def factory(*args, **kwargs):
        return pool
    return factory


class TestRedisSettingsParsing:
    def test_default_redis_url(self):
        with patch("app.services.job_queue.settings", _make_settings()):
            rs = _get_redis_settings()
            assert rs.host == "localhost"
            assert rs.port == 6379

    def test_custom_host_and_port(self):
        with patch("app.services.job_queue.settings",
                   _make_settings("redis://my-redis:6390")):
            rs = _get_redis_settings()
            assert rs.host == "my-redis"
            assert rs.port == 6390

    def test_no_port_uses_default_port(self):
        # Malformed URL (no port) — the parser requires the "host:port" shape,
        # so the host falls back to "localhost" but the port defaults to 6379.
        # The function must not crash on a port-less URL.
        with patch("app.services.job_queue.settings",
                   _make_settings("redis://my-redis")):
            rs = _get_redis_settings()
            assert rs.port == 6379  # default port preserved


class TestCheckRedis:
    @pytest.mark.asyncio
    async def test_redis_available_caches_true(self, svc: JobQueueService):
        pool = _fake_redis_pool()
        with patch("app.services.job_queue.create_pool",
                   side_effect=_patched_create_pool(pool)):
            assert await svc._check_redis() is True
            assert svc._redis_available is True
            # Second call should use the cache (create_pool not called again).
            pool.close.assert_awaited()

    @pytest.mark.asyncio
    async def test_redis_unavailable_caches_false(self, svc: JobQueueService):
        async def failing(*args, **kwargs):
            raise ConnectionError("redis down")

        with patch("app.services.job_queue.create_pool",
                   side_effect=failing):
            assert await svc._check_redis() is False
            assert svc._redis_available is False

    @pytest.mark.asyncio
    async def test_redis_check_cached(self, svc: JobQueueService):
        # Pre-set the cache and verify create_pool is not called.
        svc._redis_available = True
        with patch("app.services.job_queue.create_pool") as mock_create:
            assert await svc._check_redis() is True
            mock_create.assert_not_called()


class TestEnqueueRender:
    @pytest.mark.asyncio
    async def test_redis_path_enqueues_job(self, svc: JobQueueService):
        pool = _fake_redis_pool("job-42")
        with patch("app.services.job_queue.create_pool",
                   side_effect=_patched_create_pool(pool)):
            with patch("app.services.job_queue.sse_publisher") as mock_sse:
                result = await svc.enqueue_render(
                    project_id=1,
                    stage_id="render",
                    pipeline_def="animated-explainer",
                    render_runtime="hyperframes",
                )
        assert result == {
            "job_id": "job-42",
            "status": "queued",
            "queue": "render",
        }
        # Pool is closed after enqueue.
        pool.close.assert_awaited()
        # Job was enqueued with the right function name and queue.
        pool.enqueue_job.assert_awaited_once()
        call_args = pool.enqueue_job.call_args
        assert call_args.args[0] == "render_task"
        assert call_args.kwargs["_queue_name"] == "render"
        # SSE must not be published on the redis path.
        mock_sse.publish_event.assert_not_called()

    @pytest.mark.asyncio
    async def test_redis_path_closes_pool_on_exception(self, svc: JobQueueService):
        pool = _fake_redis_pool()
        pool.enqueue_job = AsyncMock(side_effect=RuntimeError("enqueue failed"))

        with patch("app.services.job_queue.create_pool",
                   side_effect=_patched_create_pool(pool)):
            with pytest.raises(RuntimeError, match="enqueue failed"):
                await svc.enqueue_render(
                    project_id=1,
                    stage_id="render",
                    pipeline_def="x",
                    render_runtime="hyperframes",
                )
        # Pool must be closed even on exception (via `finally`).
        pool.close.assert_awaited()

    @pytest.mark.asyncio
    async def test_direct_mode_when_redis_unavailable(self, svc: JobQueueService):
        async def failing(*args, **kwargs):
            raise ConnectionError("redis down")

        sse_mock = MagicMock()
        sse_mock.publish_event = AsyncMock()

        with patch("app.services.job_queue.create_pool",
                   side_effect=failing):
            with patch("app.services.job_queue.sse_publisher", sse_mock):
                result = await svc.enqueue_render(
                    project_id=1,
                    stage_id="render",
                    pipeline_def="x",
                    render_runtime="hyperframes",
                )
        assert result["mode"] == "direct"
        assert result["queue"] == "render"
        assert result["status"] == "accepted"
        assert result["job_id"] is None
        # SSE event must be published in direct mode.
        sse_mock.publish_event.assert_awaited()
        sse_call = sse_mock.publish_event.call_args
        assert sse_call.args[0] == 1  # project_id
        assert sse_call.args[1] == "task_queued"
        assert sse_call.args[2]["mode"] == "direct"

    @pytest.mark.asyncio
    async def test_enqueue_passes_correct_args(self, svc: JobQueueService):
        pool = _fake_redis_pool()
        with patch("app.services.job_queue.create_pool",
                   side_effect=_patched_create_pool(pool)):
            await svc.enqueue_render(
                project_id=42,
                stage_id="export",
                pipeline_def="character-animation",
                render_runtime="remotion",
            )
        call_args = pool.enqueue_job.call_args
        # Positional args: function name, then the job's own args.
        assert call_args.args[0] == "render_task"
        assert call_args.args[1] == 42  # project_id
        assert call_args.args[2] == "export"  # stage_id
        assert call_args.args[3] == "character-animation"  # pipeline_def
        assert call_args.args[4] == "remotion"  # render_runtime
        assert call_args.kwargs["_queue_name"] == "render"


class TestEnqueueDownload:
    @pytest.mark.asyncio
    async def test_redis_path_enqueues_download(self, svc: JobQueueService):
        pool = _fake_redis_pool("dl-1")
        with patch("app.services.job_queue.create_pool",
                   side_effect=_patched_create_pool(pool)):
            result = await svc.enqueue_download(
                url="https://example.com/file.mp4",
                output_path="/tmp/file.mp4",
            )
        assert result == {
            "job_id": "dl-1",
            "status": "queued",
            "queue": "download",
        }
        pool.enqueue_job.assert_awaited_once()
        call_args = pool.enqueue_job.call_args
        assert call_args.args[0] == "download_task"
        assert call_args.kwargs["_queue_name"] == "download"

    @pytest.mark.asyncio
    async def test_direct_mode_when_redis_unavailable(self, svc: JobQueueService):
        async def failing(*args, **kwargs):
            raise ConnectionError("redis down")

        with patch("app.services.job_queue.create_pool",
                   side_effect=failing):
            result = await svc.enqueue_download(
                url="https://example.com/x",
                output_path="/tmp/x",
            )
        assert result["mode"] == "direct"
        assert result["status"] == "accepted"


class TestQueueFullDegradation:
    """When the redis path itself fails (e.g. queue full / broker pressure),
    the service must surface a structured failure so the caller can
    decide whether to fall back to direct execution."""

    @pytest.mark.asyncio
    async def test_enqueue_surfaces_redis_error(self, svc: JobQueueService):
        pool = _fake_redis_pool()
        pool.enqueue_job = AsyncMock(side_effect=RuntimeError("queue full"))
        with patch("app.services.job_queue.create_pool",
                   side_effect=_patched_create_pool(pool)):
            with pytest.raises(RuntimeError, match="queue full"):
                await svc.enqueue_render(
                    project_id=1,
                    stage_id="render",
                    pipeline_def="x",
                    render_runtime="hyperframes",
                )
        # Pool is cleaned up via the `finally` block.
        pool.close.assert_awaited()


class TestModuleLevelSingleton:
    def test_job_queue_is_module_singleton(self):
        from app.services.job_queue import job_queue
        assert isinstance(job_queue, JobQueueService)
