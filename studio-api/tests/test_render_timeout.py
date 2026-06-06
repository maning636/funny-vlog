"""Tests for render-timeout behavior in PipelineRunner.

The runner wraps each stage in asyncio.wait_for(timeout=timeout_seconds).
When the timeout fires, the stage must:
  - return {success: False, error: "...timeout..."}
  - publish an SSE error event
  - NOT leak the in-flight task

These tests mock the inner runtime methods (_run_hyperframes, etc.) and
the remotion_renderer / ffmpeg_pipeline call sites to inject TimeoutError
at the point where the real code would catch it. This isolates the
timeout-handling code from the real subprocess / npx machinery.
"""
import asyncio
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from pathlib import Path

from app.services.pipeline_runner import PipelineRunner


def _make_runner(tmp_path: Path) -> PipelineRunner:
    runner = PipelineRunner(project_root=tmp_path)
    runner.loader = MagicMock()
    runner.loader.get_pipeline = MagicMock(return_value={
        "stages": {
            "render": {"tools_available": ["hyperframes_compose"]},
        },
    })
    runner.loader.get_stages = MagicMock(return_value=[
        {"id": "render", "tools_available": ["hyperframes_compose"]},
    ])
    return runner


class TestHyperframesTimeout:
    @pytest.mark.asyncio
    async def test_timeout_returns_failed_result(self, tmp_path: Path):
        """When asyncio.wait_for inside _run_hyperframes fires, the method
        must catch the TimeoutError, publish an SSE error event, and return
        a failed result without propagating the exception."""
        runner = _make_runner(tmp_path)

        async def raise_timeout(awaitable, *args, **kwargs):
            # Close the inner awaitable (a Future) to avoid leaks, then raise.
            if hasattr(awaitable, "close"):
                awaitable.close()
            raise asyncio.TimeoutError()

        # Patch wait_for to simulate the timeout firing.
        with patch(
            "app.services.pipeline_runner.asyncio.wait_for",
            side_effect=raise_timeout,
        ):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ) as mock_sse:
                # Patch ProcessPoolExecutor to return a MagicMock context
                # manager whose submit returns a real Future that never
                # resolves. This lets wait_for receive an awaitable and
                # simulates a long-running render that finally times out.
                pool_mock = MagicMock()
                future = asyncio.get_event_loop().create_future()
                pool_mock.__enter__ = MagicMock(return_value=pool_mock)
                pool_mock.__exit__ = MagicMock(return_value=False)
                pool_mock.submit = MagicMock(return_value=future)

                with patch(
                    "app.services.pipeline_runner.ProcessPoolExecutor",
                    return_value=pool_mock,
                ):
                    result = await runner._run_hyperframes(
                        project_id=1,
                        stage_id="render",
                        tool_name="hyperframes_compose",
                        stage_config={"tools_available": ["hyperframes_compose"]},
                        timeout_seconds=1,
                    )
                    assert result["success"] is False
                    assert "timeout" in result["error"].lower()

                    error_calls = [
                        c for c in mock_sse.call_args_list if c.args[1] == "error"
                    ]
                    assert error_calls, "expected an SSE error event"
                    payload = error_calls[0].args[2]
                    assert payload["status"] == "failed"
                    assert "timeout" in payload["error"].lower()

    @pytest.mark.asyncio
    async def test_timeout_does_not_propagate_exception(self, tmp_path: Path):
        """A timeout inside _run_hyperframes must be caught and returned
        as a result, not propagated to the caller."""
        runner = _make_runner(tmp_path)

        async def raise_timeout(awaitable, *args, **kwargs):
            if hasattr(awaitable, "close"):
                awaitable.close()
            raise asyncio.TimeoutError()

        with patch(
            "app.services.pipeline_runner.asyncio.wait_for",
            side_effect=raise_timeout,
        ):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ):
                pool_mock = MagicMock()
                future = asyncio.get_event_loop().create_future()
                pool_mock.__enter__ = MagicMock(return_value=pool_mock)
                pool_mock.__exit__ = MagicMock(return_value=False)
                pool_mock.submit = MagicMock(return_value=future)

                with patch(
                    "app.services.pipeline_runner.ProcessPoolExecutor",
                    return_value=pool_mock,
                ):
                    # Must not raise.
                    result = await runner._run_hyperframes(
                        project_id=1,
                        stage_id="render",
                        tool_name="hyperframes_compose",
                        stage_config={"tools_available": ["hyperframes_compose"]},
                        timeout_seconds=1,
                    )
                    assert result["success"] is False

    @pytest.mark.asyncio
    async def test_fast_stage_completes(self, tmp_path: Path):
        runner = _make_runner(tmp_path)

        async def fake_run_hyperframes(*args, **kwargs):
            return {"success": True, "output_path": "x.mp4", "tool": "hyperframes_compose"}

        with patch.object(runner, "_run_hyperframes", side_effect=fake_run_hyperframes):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ):
                result = await runner.run_stage(
                    project_id=1,
                    stage_id="render",
                    pipeline_def="test",
                    render_runtime="hyperframes",
                    timeout_seconds=10,
                )
                assert result["success"] is True
                assert result["output_path"] == "x.mp4"


class TestRemotionTimeout:
    @pytest.mark.asyncio
    async def test_timeout_returns_failed_result(self, tmp_path: Path):
        runner = _make_runner(tmp_path)
        runner.loader.get_pipeline = MagicMock(return_value={
            "stages": {
                "render": {
                    "tools_available": ["remotion_render"],
                    "composition": {"composition_id": "Main", "props": {}},
                },
            },
        })

        # The remotion path uses remotion_renderer.render_async directly.
        # Make it raise TimeoutError to simulate a render timeout.
        with patch.object(
            runner.remotion_renderer,
            "render_async",
            new_callable=AsyncMock,
            side_effect=asyncio.TimeoutError(),
        ):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ) as mock_sse:
                result = await runner.run_stage(
                    project_id=1,
                    stage_id="render",
                    pipeline_def="test",
                    render_runtime="remotion",
                    timeout_seconds=1,
                )
                assert result["success"] is False
                assert "Remotion timeout" in result["error"]
                error_calls = [
                    c for c in mock_sse.call_args_list if c.args[1] == "error"
                ]
                assert error_calls

    @pytest.mark.asyncio
    async def test_render_failure_marks_error(self, tmp_path: Path):
        runner = _make_runner(tmp_path)
        runner.loader.get_pipeline = MagicMock(return_value={
            "stages": {
                "render": {
                    "tools_available": ["remotion_render"],
                    "composition": {"composition_id": "Bad", "props": {}},
                },
            },
        })

        with patch.object(
            runner.remotion_renderer,
            "render_async",
            new_callable=AsyncMock,
            return_value={"success": False, "error": "composition missing"},
        ):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ) as mock_sse:
                result = await runner.run_stage(
                    project_id=1,
                    stage_id="render",
                    pipeline_def="test",
                    render_runtime="remotion",
                    timeout_seconds=10,
                )
                assert result["success"] is False
                error_calls = [
                    c for c in mock_sse.call_args_list if c.args[1] == "error"
                ]
                assert any("composition missing" in str(c) for c in error_calls)


class TestFFmpegTimeout:
    @pytest.mark.asyncio
    async def test_timeout_returns_failed_result(self, tmp_path: Path):
        runner = _make_runner(tmp_path)
        runner.loader.get_pipeline = MagicMock(return_value={
            "stages": {
                "export": {
                    "tools_available": ["ffmpeg_concat"],
                    "input": "render_output.mp4",
                },
            },
        })

        with patch.object(
            runner.ffmpeg_pipeline,
            "process_async",
            new_callable=AsyncMock,
            side_effect=asyncio.TimeoutError(),
        ):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ) as mock_sse:
                result = await runner.run_stage(
                    project_id=1,
                    stage_id="export",
                    pipeline_def="test",
                    render_runtime="ffmpeg",
                    timeout_seconds=1,
                )
                assert result["success"] is False
                assert "FFmpeg timeout" in result["error"]
                error_calls = [
                    c for c in mock_sse.call_args_list if c.args[1] == "error"
                ]
                assert error_calls


class TestPipelineStopsOnTimeout:
    @pytest.mark.asyncio
    async def test_run_pipeline_stops_after_failed_stage(self, tmp_path: Path):
        """If a stage fails (including timeout), the pipeline must not attempt
        later stages."""
        runner = _make_runner(tmp_path)
        runner.loader.get_stages = MagicMock(return_value=[
            {"id": "render", "tools_available": ["hyperframes_compose"]},
            {"id": "export", "tools_available": ["ffmpeg_concat"]},
        ])

        second_called = {"n": False}

        async def second_should_not_run(*args, **kwargs):
            second_called["n"] = True
            return {"success": True}

        with patch.object(
            runner, "run_stage", new_callable=AsyncMock, side_effect=[
                {"success": False, "error": "Timeout after 60s", "stage_id": "render"},
                second_should_not_run,
            ]
        ):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ):
                result = await runner.run_pipeline(
                    project_id=1,
                    pipeline_def="test",
                    render_runtime="hyperframes",
                )
                assert result["all_succeeded"] is False
                assert second_called["n"] is False, (
                    "pipeline must not call later stages after a failure"
                )
                assert len(result["results"]) == 1
                assert result["results"][0]["error"] == "Timeout after 60s"

    @pytest.mark.asyncio
    async def test_run_pipeline_records_failed_stage(self, tmp_path: Path):
        runner = _make_runner(tmp_path)
        runner.loader.get_stages = MagicMock(return_value=[
            {"id": "render", "tools_available": ["hyperframes_compose"]},
        ])

        with patch.object(
            runner, "run_stage",
            new_callable=AsyncMock,
            return_value={"success": False, "error": "Timeout after 60s", "stage_id": "render"},
        ):
            with patch(
                "app.services.pipeline_runner.sse_publisher.publish_event",
                new_callable=AsyncMock,
            ):
                result = await runner.run_pipeline(
                    project_id=1,
                    pipeline_def="test",
                    render_runtime="hyperframes",
                )
                assert result["all_succeeded"] is False
                assert result["results"][0]["error"] == "Timeout after 60s"
