"""Tests for ARQ worker integration with PipelineRunner."""
import pytest
from unittest.mock import patch, AsyncMock
from app.worker import render_task, download_task, WorkerSettings, DownloadWorkerSettings


class TestRenderTask:
    @pytest.mark.asyncio
    async def test_render_task_success(self):
        mock_result = {
            "success": True,
            "output_path": "projects/1/render_output.mp4",
        }

        with patch("app.worker.PipelineRunner") as MockRunner:
            instance = MockRunner.return_value
            instance.run_stage = AsyncMock(return_value=mock_result)

            result = await render_task(
                {},
                project_id=1,
                stage_id="render",
                pipeline_def="animated-explainer",
                render_runtime="remotion",
            )
            assert result["status"] == "completed"
            assert result["output_path"] == "projects/1/render_output.mp4"
            instance.run_stage.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_render_task_failure(self):
        mock_result = {
            "success": False,
            "error": "render timeout",
        }

        with patch("app.worker.PipelineRunner") as MockRunner:
            instance = MockRunner.return_value
            instance.run_stage = AsyncMock(return_value=mock_result)

            result = await render_task(
                {},
                project_id=1,
                stage_id="render",
                pipeline_def="animated-explainer",
                render_runtime="remotion",
            )
            assert result["status"] == "failed"
            assert result["error"] == "render timeout"

    @pytest.mark.asyncio
    async def test_render_task_uses_remotion_timeout(self):
        with patch("app.worker.settings") as mock_settings:
            mock_settings.REMOTION_TIMEOUT_SECONDS = 600

            with patch("app.worker.PipelineRunner") as MockRunner:
                instance = MockRunner.return_value
                instance.run_stage = AsyncMock(return_value={"success": True})

                await render_task(
                    {},
                    project_id=1,
                    stage_id="render",
                    pipeline_def="animated-explainer",
                    render_runtime="remotion",
                )
                call_kwargs = instance.run_stage.call_args[1]
                assert call_kwargs["timeout_seconds"] == 600


class TestDownloadTask:
    @pytest.mark.asyncio
    async def test_download_task(self):
        result = await download_task({}, "http://example.com/video.mp4", "/tmp/video.mp4")
        assert result["url"] == "http://example.com/video.mp4"
        assert result["output_path"] == "/tmp/video.mp4"
        assert result["status"] == "completed"


class TestWorkerSettings:
    def test_render_worker_settings(self):
        assert WorkerSettings.max_jobs == 2
        assert WorkerSettings.job_timeout == 900
        assert WorkerSettings.retry_jobs is True
        assert WorkerSettings.max_tries == 3
        assert "render_task" in [f.__name__ for f in WorkerSettings.functions]
        assert "download_task" in [f.__name__ for f in WorkerSettings.functions]

    def test_download_worker_settings(self):
        assert DownloadWorkerSettings.max_jobs == 8
        assert DownloadWorkerSettings.job_timeout == 300
        assert DownloadWorkerSettings.retry_jobs is True
        assert DownloadWorkerSettings.max_tries == 3
        assert "download_task" in [f.__name__ for f in DownloadWorkerSettings.functions]
