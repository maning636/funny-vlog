"""Tests for PipelineRunner with Remotion + FFmpeg integration."""
import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from pathlib import Path
from app.services.pipeline_runner import PipelineRunner


class TestPipelineRunnerRuntimeSelection:
    def test_select_tool_hyperframes(self):
        runner = PipelineRunner()
        tools = ["hyperframes_compose", "ffmpeg_concat"]
        assert runner._select_tool(tools, "hyperframes") == "hyperframes_compose"

    def test_select_tool_remotion(self):
        runner = PipelineRunner()
        tools = ["remotion_render", "ffmpeg_concat"]
        assert runner._select_tool(tools, "remotion") == "remotion_render"

    def test_select_tool_ffmpeg(self):
        runner = PipelineRunner()
        tools = ["ffmpeg_concat", "hyperframes_compose"]
        assert runner._select_tool(tools, "ffmpeg") == "ffmpeg_concat"

    def test_select_tool_fallback(self):
        runner = PipelineRunner()
        tools = ["some_tool"]
        assert runner._select_tool(tools, "unknown") == "some_tool"

    def test_select_tool_empty(self):
        runner = PipelineRunner()
        assert runner._select_tool([], "hyperframes") is None


class TestPipelineRunnerStageExecution:
    @pytest.mark.asyncio
    async def test_run_stage_no_tool_available(self):
        runner = PipelineRunner()
        with patch.object(runner.loader, "get_pipeline", return_value={
            "stages": {"render": {"tools_available": []}}
        }):
            result = await runner.run_stage(
                project_id=1,
                stage_id="render",
                pipeline_def="test",
                render_runtime="hyperframes",
            )
            assert result["success"] is False
            assert "No tool available" in result["error"]

    @pytest.mark.asyncio
    async def test_run_stage_unknown_runtime(self):
        runner = PipelineRunner()
        with patch.object(runner.loader, "get_pipeline", return_value={
            "stages": {"render": {"tools_available": ["some_tool"]}}
        }):
            result = await runner.run_stage(
                project_id=1,
                stage_id="render",
                pipeline_def="test",
                render_runtime="unknown_runtime",
            )
            assert result["success"] is False
            assert "Unknown runtime" in result["error"]


class TestPipelineRunnerRemotion:
    @pytest.mark.asyncio
    async def test_run_remotion_stage(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)
        mock_render_result = {
            "success": True,
            "output_path": str(tmp_path / "projects" / "1" / "render_output.mp4"),
        }

        with patch.object(runner.remotion_renderer, "render_async", new_callable=AsyncMock, return_value=mock_render_result):
            with patch.object(runner.loader, "get_pipeline", return_value={
                "stages": {
                    "render": {
                        "tools_available": ["remotion_render"],
                        "composition": {"composition_id": "Main", "props": {}},
                    }
                }
            }):
                with patch("app.services.pipeline_runner.sse_publisher.publish_event", new_callable=AsyncMock) as mock_sse:
                    result = await runner.run_stage(
                        project_id=1,
                        stage_id="render",
                        pipeline_def="test",
                        render_runtime="remotion",
                    )
                    assert result["success"] is True
                    assert "output_path" in result

    @pytest.mark.asyncio
    async def test_run_remotion_stage_failure(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)
        mock_render_result = {
            "success": False,
            "error": "Composition not found",
        }

        with patch.object(runner.remotion_renderer, "render_async", new_callable=AsyncMock, return_value=mock_render_result):
            with patch.object(runner.loader, "get_pipeline", return_value={
                "stages": {
                    "render": {
                        "tools_available": ["remotion_render"],
                        "composition": {"composition_id": "Bad", "props": {}},
                    }
                }
            }):
                with patch("app.services.pipeline_runner.sse_publisher.publish_event", new_callable=AsyncMock) as mock_sse:
                    result = await runner.run_stage(
                        project_id=1,
                        stage_id="render",
                        pipeline_def="test",
                        render_runtime="remotion",
                    )
                    assert result["success"] is False
                    assert "not found" in result["error"].lower()


class TestPipelineRunnerFFmpeg:
    @pytest.mark.asyncio
    async def test_run_ffmpeg_stage(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)
        mock_process_result = {
            "success": True,
            "output_path": str(tmp_path / "projects" / "1" / "export_output.mp4"),
            "steps": [{"step": "transcode", "result": {"success": True}}],
        }

        with patch.object(runner.ffmpeg_pipeline, "process_async", new_callable=AsyncMock, return_value=mock_process_result):
            with patch.object(runner.loader, "get_pipeline", return_value={
                "stages": {
                    "export": {
                        "tools_available": ["ffmpeg_concat"],
                        "input": "render_output.mp4",
                    }
                }
            }):
                with patch("app.services.pipeline_runner.sse_publisher.publish_event", new_callable=AsyncMock) as mock_sse:
                    result = await runner.run_stage(
                        project_id=1,
                        stage_id="export",
                        pipeline_def="test",
                        render_runtime="ffmpeg",
                    )
                    assert result["success"] is True
                    assert "output_path" in result

    @pytest.mark.asyncio
    async def test_run_ffmpeg_stage_failure(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)
        mock_process_result = {
            "success": False,
            "error": "Input file not found",
            "steps": [],
        }

        with patch.object(runner.ffmpeg_pipeline, "process_async", new_callable=AsyncMock, return_value=mock_process_result):
            with patch.object(runner.loader, "get_pipeline", return_value={
                "stages": {
                    "export": {
                        "tools_available": ["ffmpeg_concat"],
                        "input": "missing.mp4",
                    }
                }
            }):
                with patch("app.services.pipeline_runner.sse_publisher.publish_event", new_callable=AsyncMock) as mock_sse:
                    result = await runner.run_stage(
                        project_id=1,
                        stage_id="export",
                        pipeline_def="test",
                        render_runtime="ffmpeg",
                    )
                    assert result["success"] is False
                    assert "not found" in result["error"].lower()


class TestPipelineRunnerChain:
    @pytest.mark.asyncio
    async def test_run_remotion_ffmpeg_chain_success(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)

        mock_remotion_result = {
            "success": True,
            "output_path": str(tmp_path / "projects" / "1" / "render_output.mp4"),
        }
        mock_ffmpeg_result = {
            "success": True,
            "output_path": str(tmp_path / "projects" / "1" / "export_output.mp4"),
            "steps": [{"step": "transcode", "result": {"success": True}}],
        }

        with patch.object(runner.remotion_renderer, "render_async", new_callable=AsyncMock, return_value=mock_remotion_result):
            with patch.object(runner.ffmpeg_pipeline, "process_async", new_callable=AsyncMock, return_value=mock_ffmpeg_result):
                with patch("app.services.pipeline_runner.sse_publisher.publish_event", new_callable=AsyncMock) as mock_sse:
                    result = await runner.run_remotion_ffmpeg_chain(
                        project_id=1,
                        pipeline_def="animated-explainer",
                        composition_config={"composition_id": "Main", "props": {}},
                    )
                    assert result["success"] is True
                    assert "render_output" in result
                    assert "final_output" in result

    @pytest.mark.asyncio
    async def test_run_remotion_ffmpeg_chain_remotion_fails(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)

        mock_remotion_result = {
            "success": False,
            "error": "npx not found",
        }

        with patch.object(runner.remotion_renderer, "render_async", new_callable=AsyncMock, return_value=mock_remotion_result):
            with patch("app.services.pipeline_runner.sse_publisher.publish_event", new_callable=AsyncMock) as mock_sse:
                result = await runner.run_remotion_ffmpeg_chain(
                    project_id=1,
                    pipeline_def="animated-explainer",
                    composition_config={"composition_id": "Main", "props": {}},
                )
                assert result["success"] is False
                assert result["stage"] == "render"
                assert "npx not found" in result["error"]

    @pytest.mark.asyncio
    async def test_run_remotion_ffmpeg_chain_ffmpeg_fails(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)

        mock_remotion_result = {
            "success": True,
            "output_path": str(tmp_path / "projects" / "1" / "render_output.mp4"),
        }
        mock_ffmpeg_result = {
            "success": False,
            "error": "codec not supported",
            "steps": [],
        }

        with patch.object(runner.remotion_renderer, "render_async", new_callable=AsyncMock, return_value=mock_remotion_result):
            with patch.object(runner.ffmpeg_pipeline, "process_async", new_callable=AsyncMock, return_value=mock_ffmpeg_result):
                with patch("app.services.pipeline_runner.sse_publisher.publish_event", new_callable=AsyncMock) as mock_sse:
                    result = await runner.run_remotion_ffmpeg_chain(
                        project_id=1,
                        pipeline_def="animated-explainer",
                        composition_config={"composition_id": "Main", "props": {}},
                    )
                    assert result["success"] is False
                    assert result["stage"] == "export"
                    assert "codec not supported" in result["error"]


class TestPipelineRunnerPipeline:
    @pytest.mark.asyncio
    async def test_run_pipeline_all_succeed(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)

        with patch.object(runner.loader, "get_stages", return_value=[
            {"id": "script", "tools_available": ["doubao_tts"]},
            {"id": "render", "tools_available": ["hyperframes_compose"]},
        ]):
            with patch.object(runner, "run_stage", new_callable=AsyncMock, side_effect=[
                {"success": True, "output_path": "a.mp4"},
                {"success": True, "output_path": "b.mp4"},
            ]):
                result = await runner.run_pipeline(
                    project_id=1,
                    pipeline_def="test",
                    render_runtime="hyperframes",
                )
                assert result["all_succeeded"] is True
                assert len(result["results"]) == 2

    @pytest.mark.asyncio
    async def test_run_pipeline_stops_on_failure(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)

        with patch.object(runner.loader, "get_stages", return_value=[
            {"id": "script", "tools_available": ["doubao_tts"]},
            {"id": "render", "tools_available": ["hyperframes_compose"]},
            {"id": "export", "tools_available": ["ffmpeg_concat"]},
        ]):
            with patch.object(runner, "run_stage", new_callable=AsyncMock, side_effect=[
                {"success": True, "output_path": "a.mp4"},
                {"success": False, "error": "render failed"},
                {"success": True, "output_path": "c.mp4"},
            ]):
                result = await runner.run_pipeline(
                    project_id=1,
                    pipeline_def="test",
                    render_runtime="hyperframes",
                )
                assert result["all_succeeded"] is False
                # Should stop after failure, so only 2 results
                assert len(result["results"]) == 2

    @pytest.mark.asyncio
    async def test_run_pipeline_timeout_values(self, tmp_path):
        runner = PipelineRunner(project_root=tmp_path)

        mock_run_stage = AsyncMock(return_value={"success": True, "output_path": "x.mp4"})

        with patch.object(runner.loader, "get_stages", return_value=[
            {"id": "script", "tools_available": ["doubao_tts"]},
            {"id": "render", "tools_available": ["hyperframes_compose"]},
            {"id": "export", "tools_available": ["ffmpeg_concat"]},
        ]):
            with patch.object(runner, "run_stage", mock_run_stage):
                await runner.run_pipeline(
                    project_id=1,
                    pipeline_def="test",
                    render_runtime="hyperframes",
                    short_timeout=120,
                    long_timeout=600,
                )
                # script uses short_timeout (120), render/export use long_timeout (600)
                calls = mock_run_stage.call_args_list
                assert calls[0].args[4] == 120
                assert calls[1].args[4] == 600
                assert calls[2].args[4] == 600


class TestPipelineRunnerConfig:
    def test_reads_config_from_settings(self):
        with patch("app.services.pipeline_runner.settings") as mock_settings:
            mock_settings.REMOTION_TIMEOUT_SECONDS = 600
            mock_settings.FFMPEG_PRESET = "fast"
            mock_settings.FFMPEG_CRF = 20
            mock_settings.REMOTION_ROOT = "/tmp/remotion"

            runner = PipelineRunner()
            assert runner.remotion_renderer.remotion_root == Path("/tmp/remotion")
            assert runner.ffmpeg_pipeline.options.preset == "fast"
            assert runner.ffmpeg_pipeline.options.crf == 20
