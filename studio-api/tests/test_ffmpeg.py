"""Tests for FFmpeg command builder and pipeline."""
import pytest
from unittest.mock import patch, MagicMock, call
from pathlib import Path
from app.core.ffmpeg import (
    FFmpegBuilder,
    FFmpegPipeline,
    FFmpegOptions,
    WatermarkOptions,
    SubtitleOptions,
    AudioMergeOptions,
)


class TestFFmpegBuilder:
    def test_is_available_when_ffmpeg_exists(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            assert builder.is_available is True

    def test_is_not_available_when_ffmpeg_missing(self):
        with patch("app.core.ffmpeg.shutil.which", return_value=None):
            builder = FFmpegBuilder()
            assert builder.is_available is False

    def test_run_returns_error_when_not_available(self):
        with patch("app.core.ffmpeg.shutil.which", return_value=None):
            builder = FFmpegBuilder()
            result = builder.run(["ffmpeg", "-i", "in.mp4", "out.mp4"])
            assert result["success"] is False
            assert "not available" in result["error"]

    def test_validate_preset(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            assert builder._validate_preset("fast") == "fast"
            assert builder._validate_preset("invalid") == "medium"

    def test_validate_crf(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            assert builder._validate_crf(18) == 18
            assert builder._validate_crf(28) == 28
            assert builder._validate_crf(100) == 51
            assert builder._validate_crf(-10) == 0

    def test_build_transcode_cmd(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            opts = FFmpegOptions(preset="fast", crf=20)
            cmd = builder.build_transcode_cmd("in.mp4", "out.mp4", opts)
            assert cmd[0] == "/usr/bin/ffmpeg"
            assert "-i" in cmd
            assert "in.mp4" in cmd
            assert "-preset" in cmd
            assert "fast" in cmd
            assert "-crf" in cmd
            assert "20" in cmd
            assert "out.mp4" == cmd[-1]

    def test_build_watermark_cmd(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            wm = WatermarkOptions(image_path="logo.png", position="top-left")
            cmd = builder.build_watermark_cmd("in.mp4", "out.mp4", wm)
            assert "-i" in cmd
            assert "logo.png" in cmd
            filter_idx = cmd.index("-filter_complex") + 1
            assert "overlay" in cmd[filter_idx]
            assert "x=10:y=10" in cmd[filter_idx]

    def test_build_subtitle_cmd(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            sub = SubtitleOptions(subtitle_path="subs.srt")
            cmd = builder.build_subtitle_cmd("in.mp4", "out.mp4", sub)
            vf_idx = cmd.index("-vf") + 1
            assert "subtitles=subs.srt" in cmd[vf_idx]

    def test_build_audio_merge_replace_cmd(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            audio = AudioMergeOptions(audio_path="music.mp3", mix_mode="replace")
            cmd = builder.build_audio_merge_cmd("in.mp4", "out.mp4", audio)
            assert "music.mp3" in cmd
            assert "-map" in cmd
            assert "0:v" in cmd
            assert "1:a" in cmd

    def test_build_audio_merge_mix_cmd(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            audio = AudioMergeOptions(audio_path="music.mp3", mix_mode="mix")
            cmd = builder.build_audio_merge_cmd("in.mp4", "out.mp4", audio)
            filter_idx = cmd.index("-filter_complex") + 1
            assert "amix=inputs=2" in cmd[filter_idx]
            assert "[aout]" in cmd

    def test_run_success(self):
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stderr = MagicMock()
        mock_proc.stderr.readline = MagicMock(side_effect=[
            "frame=  100 fps=0.0 q=-1.0 Lsize=     100kB time=00:00:05.00\n",
            "",
        ])
        mock_proc.stdout = MagicMock()
        mock_proc.wait = MagicMock(return_value=0)

        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            with patch("app.core.ffmpeg.subprocess.Popen", return_value=mock_proc):
                builder = FFmpegBuilder()
                progress_calls = []
                result = builder.run(
                    ["ffmpeg", "-i", "in.mp4", "out.mp4"],
                    progress_callback=lambda p: progress_calls.append(p),
                    timeout_seconds=60,
                )
                assert result["success"] is True
                assert result["output_path"] == "out.mp4"

    def test_run_failure(self):
        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stderr = MagicMock()
        mock_proc.stderr.readline = MagicMock(side_effect=["Error: invalid data\n", ""])
        mock_proc.stdout = MagicMock()
        mock_proc.wait = MagicMock(return_value=1)

        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            with patch("app.core.ffmpeg.subprocess.Popen", return_value=mock_proc):
                builder = FFmpegBuilder()
                result = builder.run(
                    ["ffmpeg", "-i", "bad.mp4", "out.mp4"],
                    timeout_seconds=60,
                )
                assert result["success"] is False
                assert "failed" in result["error"].lower()

    def test_run_timeout(self):
        import subprocess
        mock_proc = MagicMock()
        mock_proc.stderr = MagicMock()
        mock_proc.stderr.readline = MagicMock(side_effect=[""])
        mock_proc.stdout = MagicMock()
        mock_proc.wait = MagicMock(side_effect=subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1))
        mock_proc.kill = MagicMock()

        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            with patch("app.core.ffmpeg.subprocess.Popen", return_value=mock_proc):
                builder = FFmpegBuilder()
                result = builder.run(
                    ["ffmpeg", "-i", "in.mp4", "out.mp4"],
                    timeout_seconds=1,
                )
                assert result["success"] is False
                assert "timeout" in result["error"].lower()
                mock_proc.kill.assert_called_once()

    def test_parse_progress(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            line = "frame=  100 fps=0.0 q=-1.0 Lsize=     100kB time=00:00:05.00\n"
            progress = builder._parse_progress(line, duration=10.0)
            assert progress == 50

    def test_parse_progress_no_match(self):
        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            builder = FFmpegBuilder()
            progress = builder._parse_progress("random line", duration=10.0)
            assert progress is None


class TestFFmpegPipeline:
    def test_process_not_available(self):
        with patch("app.core.ffmpeg.shutil.which", return_value=None):
            pipeline = FFmpegPipeline()
            result = pipeline.process("in.mp4", "out.mp4")
            assert result["success"] is False
            assert "not available" in result["error"]

    def test_process_transcode_only(self, tmp_path):
        mock_result = {
            "success": True,
            "output_path": str(tmp_path / "out.mp4"),
            "stderr": "",
        }

        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            with patch.object(FFmpegBuilder, "run", return_value=mock_result):
                pipeline = FFmpegPipeline(preset="fast", crf=20)
                result = pipeline.process(
                    str(tmp_path / "in.mp4"),
                    str(tmp_path / "out.mp4"),
                )
                assert result["success"] is True
                assert result["output_path"] == str(tmp_path / "out.mp4")
                assert len(result["steps"]) == 1
                assert result["steps"][0]["step"] == "transcode"

    def test_process_with_watermark(self, tmp_path):
        mock_result_ok = {
            "success": True,
            "output_path": str(tmp_path / "temp.mp4"),
            "stderr": "",
        }
        mock_result_final = {
            "success": True,
            "output_path": str(tmp_path / "out.mp4"),
            "stderr": "",
        }

        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            with patch.object(FFmpegBuilder, "run", side_effect=[mock_result_ok, mock_result_final]):
                pipeline = FFmpegPipeline()
                wm = WatermarkOptions(image_path="logo.png")
                result = pipeline.process(
                    str(tmp_path / "in.mp4"),
                    str(tmp_path / "out.mp4"),
                    watermark=wm,
                )
                assert result["success"] is True
                assert len(result["steps"]) == 2

    def test_process_step_failure(self, tmp_path):
        mock_result_fail = {
            "success": False,
            "error": "bad watermark",
            "output_path": str(tmp_path / "temp.mp4"),
        }

        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            with patch.object(FFmpegBuilder, "run", return_value=mock_result_fail):
                pipeline = FFmpegPipeline()
                wm = WatermarkOptions(image_path="bad.png")
                result = pipeline.process(
                    str(tmp_path / "in.mp4"),
                    str(tmp_path / "out.mp4"),
                    watermark=wm,
                )
                assert result["success"] is False
                assert result["error"] == "bad watermark"

    @pytest.mark.asyncio
    async def test_process_async(self, tmp_path):
        mock_result = {
            "success": True,
            "output_path": str(tmp_path / "out.mp4"),
            "stderr": "",
        }

        with patch("app.core.ffmpeg.shutil.which", return_value="/usr/bin/ffmpeg"):
            with patch.object(FFmpegBuilder, "run", return_value=mock_result):
                pipeline = FFmpegPipeline()
                result = await pipeline.process_async(
                    str(tmp_path / "in.mp4"),
                    str(tmp_path / "out.mp4"),
                )
                assert result["success"] is True


class TestFFmpegConfig:
    def test_preset_choices(self):
        assert "ultrafast" in FFmpegBuilder.PRESET_CHOICES
        assert "medium" in FFmpegBuilder.PRESET_CHOICES
        assert "slow" in FFmpegBuilder.PRESET_CHOICES

    def test_options_defaults(self):
        opts = FFmpegOptions()
        assert opts.preset == "medium"
        assert opts.crf == 23
        assert opts.video_codec == "libx264"

    def test_options_custom(self):
        opts = FFmpegOptions(preset="ultrafast", crf=18, extra_args=["-movflags", "+faststart"])
        assert opts.preset == "ultrafast"
        assert opts.crf == 18
        assert opts.extra_args == ["-movflags", "+faststart"]
