"""Tests for Remotion renderer."""
import pytest
from unittest.mock import patch, MagicMock
from pathlib import Path
from app.core.remotion import RemotionRenderer, RemotionConfig, render_composition


class TestRemotionRenderer:
    def test_is_available_when_npx_exists(self):
        with patch("app.core.remotion.shutil.which", return_value="/usr/bin/npx"):
            renderer = RemotionRenderer()
            assert renderer.is_available is True

    def test_is_not_available_when_npx_missing(self):
        with patch("app.core.remotion.shutil.which", return_value=None):
            renderer = RemotionRenderer()
            assert renderer.is_available is False

    def test_render_returns_error_when_not_available(self, tmp_path):
        with patch("app.core.remotion.shutil.which", return_value=None):
            renderer = RemotionRenderer()
            config = RemotionConfig(composition_id="Test", props={})
            result = renderer.render(config, tmp_path)
            assert result["success"] is False
            assert "not available" in result["error"]

    def test_render_builds_correct_command(self, tmp_path):
        with patch("app.core.remotion.shutil.which", return_value="/usr/bin/npx"):
            renderer = RemotionRenderer()
            config = RemotionConfig(
                composition_id="Main",
                props={"title": "Hello"},
                output_filename="test.mp4",
                codec="h264",
                concurrency=2,
            )
            cmd = renderer._build_cmd(config, str(tmp_path / "test.mp4"))
            assert cmd[0] == "/usr/bin/npx"
            assert "remotion" in cmd
            assert "render" in cmd
            assert "Main" in cmd
            assert "--codec" in cmd
            assert "h264" in cmd
            assert "--concurrency" in cmd
            assert "2" in cmd

    def test_render_success(self, tmp_path):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "rendered"
        mock_result.stderr = ""

        with patch("app.core.remotion.shutil.which", return_value="/usr/bin/npx"):
            with patch("app.core.remotion.subprocess.run", return_value=mock_result):
                renderer = RemotionRenderer()
                config = RemotionConfig(composition_id="Main", props={})
                result = renderer.render(config, tmp_path)
                assert result["success"] is True
                assert "output_path" in result

    def test_render_failure(self, tmp_path):
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""
        mock_result.stderr = "error: composition not found"

        with patch("app.core.remotion.shutil.which", return_value="/usr/bin/npx"):
            with patch("app.core.remotion.subprocess.run", return_value=mock_result):
                renderer = RemotionRenderer()
                config = RemotionConfig(composition_id="Bad", props={})
                result = renderer.render(config, tmp_path)
                assert result["success"] is False
                assert "failed" in result["error"]
                assert result["stderr"] == "error: composition not found"

    def test_render_timeout(self, tmp_path):
        import subprocess
        with patch("app.core.remotion.shutil.which", return_value="/usr/bin/npx"):
            with patch(
                "app.core.remotion.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="npx", timeout=1),
            ):
                renderer = RemotionRenderer()
                config = RemotionConfig(composition_id="Main", props={}, timeout_seconds=1)
                result = renderer.render(config, tmp_path)
                assert result["success"] is False
                assert "timeout" in result["error"].lower()

    def test_render_composition_helper(self, tmp_path):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "ok"
        mock_result.stderr = ""

        with patch("app.core.remotion.shutil.which", return_value="/usr/bin/npx"):
            with patch("app.core.remotion.subprocess.run", return_value=mock_result):
                result = render_composition(
                    composition_config={
                        "composition_id": "MyComp",
                        "props": {"text": "hello"},
                        "output_filename": "my.mp4",
                    },
                    output_dir=tmp_path,
                    timeout_seconds=60,
                )
                assert result["success"] is True


class TestRemotionConfig:
    def test_default_values(self):
        config = RemotionConfig(composition_id="Test", props={})
        assert config.output_filename == "out.mp4"
        assert config.codec == "h264"
        assert config.concurrency == 1
        assert config.timeout_seconds == 300

    def test_custom_values(self):
        config = RemotionConfig(
            composition_id="Test",
            props={"a": 1},
            output_filename="custom.mp4",
            codec="h265",
            concurrency=4,
            timeout_seconds=600,
        )
        assert config.output_filename == "custom.mp4"
        assert config.codec == "h265"
        assert config.concurrency == 4
        assert config.timeout_seconds == 600


class TestRemotionAsync:
    @pytest.mark.asyncio
    async def test_render_async(self, tmp_path):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "ok"
        mock_result.stderr = ""

        with patch("app.core.remotion.shutil.which", return_value="/usr/bin/npx"):
            with patch("app.core.remotion.subprocess.run", return_value=mock_result):
                renderer = RemotionRenderer()
                config = RemotionConfig(composition_id="Main", props={})
                result = await renderer.render_async(config, tmp_path)
                assert result["success"] is True
