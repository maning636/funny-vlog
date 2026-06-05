"""
FFmpeg command builder for post-processing video.

Supports: transcoding, watermark, subtitles, audio merge.
Progress callback via Redis Pub/Sub (optional).
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, Any, List, Optional, Callable
from dataclasses import dataclass, field


@dataclass
class FFmpegOptions:
    """FFmpeg processing options."""
    preset: str = "medium"          # ultrafast / superfast / veryfast / fast / medium
    crf: int = 23                   # 18-28, lower = better quality
    video_codec: str = "libx264"
    audio_codec: str = "aac"
    audio_bitrate: str = "192k"
    pixel_format: str = "yuv420p"
    extra_args: List[str] = field(default_factory=list)


@dataclass
class WatermarkOptions:
    """Watermark overlay options."""
    image_path: str
    position: str = "bottom-right"  # top-left, top-right, bottom-left, bottom-right
    opacity: float = 0.5
    scale: str = "100:-1"           # width:height, -1 = keep aspect


@dataclass
class SubtitleOptions:
    """Subtitle burn-in options."""
    subtitle_path: str
    style: Optional[str] = None     # e.g. "FontName=Arial,FontSize=24"


@dataclass
class AudioMergeOptions:
    """Audio track merge options."""
    audio_path: str
    mix_mode: str = "replace"       # replace / mix
    volume: float = 1.0


class FFmpegBuilder:
    """Builds and executes FFmpeg commands."""

    PRESET_CHOICES = {"ultrafast", "superfast", "veryfast", "fast", "medium", "slow", "slower"}

    def __init__(self, ffmpeg_path: Optional[str] = None):
        self.ffmpeg_path = ffmpeg_path or shutil.which("ffmpeg") or "ffmpeg"
        self._available = shutil.which("ffmpeg") is not None

    @property
    def is_available(self) -> bool:
        """Check if FFmpeg is available."""
        return self._available

    def _validate_preset(self, preset: str) -> str:
        """Validate and normalize preset."""
        if preset not in self.PRESET_CHOICES:
            return "medium"
        return preset

    def _validate_crf(self, crf: int) -> int:
        """Validate CRF value (18-28 recommended, 0-51 valid)."""
        return max(0, min(51, crf))

    def _position_to_filter(self, pos: str) -> str:
        """Convert position name to overlay filter coordinates."""
        positions = {
            "top-left": "x=10:y=10",
            "top-right": "x=W-w-10:y=10",
            "bottom-left": "x=10:y=H-h-10",
            "bottom-right": "x=W-w-10:y=H-h-10",
            "center": "x=(W-w)/2:y=(H-h)/2",
        }
        return positions.get(pos, positions["bottom-right"])

    def build_transcode_cmd(
        self,
        input_path: str,
        output_path: str,
        options: Optional[FFmpegOptions] = None,
    ) -> List[str]:
        """Build basic transcoding command."""
        opts = options or FFmpegOptions()
        preset = self._validate_preset(opts.preset)
        crf = self._validate_crf(opts.crf)
        cmd = [
            self.ffmpeg_path,
            "-y",
            "-i", input_path,
            "-c:v", opts.video_codec,
            "-preset", preset,
            "-crf", str(crf),
            "-c:a", opts.audio_codec,
            "-b:a", opts.audio_bitrate,
            "-pix_fmt", opts.pixel_format,
        ]
        cmd.extend(opts.extra_args)
        cmd.append(output_path)
        return cmd

    def build_watermark_cmd(
        self,
        input_path: str,
        output_path: str,
        watermark: WatermarkOptions,
        options: Optional[FFmpegOptions] = None,
    ) -> List[str]:
        """Build watermark overlay command."""
        opts = options or FFmpegOptions()
        preset = self._validate_preset(opts.preset)
        crf = self._validate_crf(opts.crf)
        pos_filter = self._position_to_filter(watermark.position)
        vf = (
            f"[1:v]scale={watermark.scale}[wm];"
            f"[0:v][wm]overlay={pos_filter}:enable='between(t,0,99999)'"
        )
        cmd = [
            self.ffmpeg_path,
            "-y",
            "-i", input_path,
            "-i", watermark.image_path,
            "-filter_complex", vf,
            "-c:v", opts.video_codec,
            "-preset", preset,
            "-crf", str(crf),
            "-c:a", "copy",
            "-pix_fmt", opts.pixel_format,
        ]
        cmd.extend(opts.extra_args)
        cmd.append(output_path)
        return cmd

    def build_subtitle_cmd(
        self,
        input_path: str,
        output_path: str,
        subtitle: SubtitleOptions,
        options: Optional[FFmpegOptions] = None,
    ) -> List[str]:
        """Build subtitle burn-in command."""
        opts = options or FFmpegOptions()
        preset = self._validate_preset(opts.preset)
        crf = self._validate_crf(opts.crf)
        style = subtitle.style or "FontName=Arial,FontSize=24,PrimaryColour=&HFFFFFF"
        vf = f"subtitles={subtitle.subtitle_path}:force_style='{style}'"
        cmd = [
            self.ffmpeg_path,
            "-y",
            "-i", input_path,
            "-vf", vf,
            "-c:v", opts.video_codec,
            "-preset", preset,
            "-crf", str(crf),
            "-c:a", "copy",
            "-pix_fmt", opts.pixel_format,
        ]
        cmd.extend(opts.extra_args)
        cmd.append(output_path)
        return cmd

    def build_audio_merge_cmd(
        self,
        input_path: str,
        output_path: str,
        audio: AudioMergeOptions,
        options: Optional[FFmpegOptions] = None,
    ) -> List[str]:
        """Build audio track merge command."""
        opts = options or FFmpegOptions()
        preset = self._validate_preset(opts.preset)
        crf = self._validate_crf(opts.crf)
        if audio.mix_mode == "replace":
            cmd = [
                self.ffmpeg_path,
                "-y",
                "-i", input_path,
                "-i", audio.audio_path,
                "-map", "0:v",
                "-map", "1:a",
                "-c:v", "copy",
                "-c:a", opts.audio_codec,
                "-b:a", opts.audio_bitrate,
                "-shortest",
            ]
        else:  # mix
            cmd = [
                self.ffmpeg_path,
                "-y",
                "-i", input_path,
                "-i", audio.audio_path,
                "-filter_complex",
                f"[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=3[aout]",
                "-map", "0:v",
                "-map", "[aout]",
                "-c:v", opts.video_codec,
                "-preset", preset,
                "-crf", str(crf),
                "-c:a", opts.audio_codec,
                "-b:a", opts.audio_bitrate,
                "-pix_fmt", opts.pixel_format,
            ]
        cmd.extend(opts.extra_args)
        cmd.append(output_path)
        return cmd

    def _parse_progress(self, line: str, duration: Optional[float] = None) -> Optional[int]:
        """Parse FFmpeg stderr line for progress percentage."""
        time_match = re.search(r"time=(\d+):(\d+):(\d+\.\d+)", line)
        if time_match and duration and duration > 0:
            h, m, s = time_match.groups()
            current = float(h) * 3600 + float(m) * 60 + float(s)
            return min(100, int((current / duration) * 100))
        return None

    def _get_duration(self, input_path: str) -> Optional[float]:
        """Get video duration using ffprobe."""
        ffprobe = shutil.which("ffprobe") or "ffprobe"
        try:
            result = subprocess.run(
                [
                    ffprobe,
                    "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    input_path,
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                return float(result.stdout.strip())
        except Exception:
            pass
        return None

    def run(
        self,
        cmd: List[str],
        progress_callback: Optional[Callable[[int], None]] = None,
        input_path: Optional[str] = None,
        timeout_seconds: int = 300,
    ) -> Dict[str, Any]:
        """
        Execute FFmpeg command with optional progress callback.

        Args:
            cmd: FFmpeg command list
            progress_callback: Callable receiving 0-100 progress
            input_path: Optional input file for duration-based progress
            timeout_seconds: Max execution time

        Returns:
            Dict with keys: success, output_path, error (optional), stderr (optional)
        """
        if not self.is_available:
            return {
                "success": False,
                "error": "FFmpeg not available",
            }

        duration = self._get_duration(input_path) if input_path else None
        output_path = cmd[-1] if cmd else None

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            stderr_lines = []
            if proc.stderr:
                for line in iter(proc.stderr.readline, ""):
                    stderr_lines.append(line)
                    progress = self._parse_progress(line, duration)
                    if progress is not None and progress_callback:
                        progress_callback(progress)

            proc.wait(timeout=timeout_seconds)
            stderr = "".join(stderr_lines)

            if proc.returncode != 0:
                return {
                    "success": False,
                    "error": f"FFmpeg failed (exit code {proc.returncode})",
                    "stderr": stderr[-2000:] if len(stderr) > 2000 else stderr,
                    "output_path": output_path,
                }

            if progress_callback:
                progress_callback(100)

            return {
                "success": True,
                "output_path": output_path,
                "stderr": stderr[-500:] if len(stderr) > 500 else stderr,
            }
        except subprocess.TimeoutExpired:
            proc.kill()
            return {
                "success": False,
                "error": f"FFmpeg timeout after {timeout_seconds}s",
                "output_path": output_path,
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "output_path": output_path,
            }

    async def run_async(
        self,
        cmd: List[str],
        progress_callback: Optional[Callable[[int], None]] = None,
        input_path: Optional[str] = None,
        timeout_seconds: int = 300,
    ) -> Dict[str, Any]:
        """Async wrapper for run (runs in thread pool)."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, self.run, cmd, progress_callback, input_path, timeout_seconds
        )


class FFmpegPipeline:
    """High-level FFmpeg post-processing pipeline."""

    def __init__(
        self,
        preset: str = "medium",
        crf: int = 23,
        ffmpeg_path: Optional[str] = None,
    ):
        self.builder = FFmpegBuilder(ffmpeg_path)
        self.options = FFmpegOptions(preset=preset, crf=crf)

    def process(
        self,
        input_path: str,
        output_path: str,
        watermark: Optional[WatermarkOptions] = None,
        subtitle: Optional[SubtitleOptions] = None,
        audio: Optional[AudioMergeOptions] = None,
        progress_callback: Optional[Callable[[int], None]] = None,
        timeout_seconds: int = 300,
    ) -> Dict[str, Any]:
        """
        Run a full post-processing pipeline.

        Steps (in order): watermark -> subtitle -> audio merge -> transcode
        """
        if not self.builder.is_available:
            return {
                "success": False,
                "error": "FFmpeg not available",
            }

        current_input = input_path
        steps = []

        # Step 1: Watermark
        if watermark:
            temp_out = tempfile.mktemp(suffix=".mp4")
            cmd = self.builder.build_watermark_cmd(
                current_input, temp_out, watermark, self.options
            )
            result = self.builder.run(cmd, progress_callback, current_input, timeout_seconds)
            steps.append({"step": "watermark", "result": result})
            if not result["success"]:
                return self._build_pipeline_result(steps, output_path, False)
            current_input = temp_out

        # Step 2: Subtitle
        if subtitle:
            temp_out = tempfile.mktemp(suffix=".mp4")
            cmd = self.builder.build_subtitle_cmd(
                current_input, temp_out, subtitle, self.options
            )
            result = self.builder.run(cmd, progress_callback, current_input, timeout_seconds)
            steps.append({"step": "subtitle", "result": result})
            if not result["success"]:
                return self._build_pipeline_result(steps, output_path, False)
            current_input = temp_out

        # Step 3: Audio merge
        if audio:
            temp_out = tempfile.mktemp(suffix=".mp4")
            cmd = self.builder.build_audio_merge_cmd(
                current_input, temp_out, audio, self.options
            )
            result = self.builder.run(cmd, progress_callback, current_input, timeout_seconds)
            steps.append({"step": "audio_merge", "result": result})
            if not result["success"]:
                return self._build_pipeline_result(steps, output_path, False)
            current_input = temp_out

        # Step 4: Final transcode
        cmd = self.builder.build_transcode_cmd(
            current_input, output_path, self.options
        )
        result = self.builder.run(cmd, progress_callback, current_input, timeout_seconds)
        steps.append({"step": "transcode", "result": result})

        # Cleanup temp files
        for step in steps[:-1]:
            temp = step["result"].get("output_path")
            if temp and temp != input_path and temp != output_path:
                try:
                    os.remove(temp)
                except OSError:
                    pass

        return self._build_pipeline_result(
            steps, output_path, result["success"]
        )

    def _build_pipeline_result(
        self,
        steps: List[Dict[str, Any]],
        output_path: str,
        success: bool,
    ) -> Dict[str, Any]:
        """Build the final pipeline result."""
        last_error = None
        for step in reversed(steps):
            if not step["result"]["success"]:
                last_error = step["result"].get("error")
                break
        return {
            "success": success,
            "output_path": output_path if success else None,
            "steps": steps,
            "error": last_error,
        }

    async def process_async(
        self,
        input_path: str,
        output_path: str,
        watermark: Optional[WatermarkOptions] = None,
        subtitle: Optional[SubtitleOptions] = None,
        audio: Optional[AudioMergeOptions] = None,
        progress_callback: Optional[Callable[[int], None]] = None,
        timeout_seconds: int = 300,
    ) -> Dict[str, Any]:
        """Async wrapper for process."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            self.process,
            input_path,
            output_path,
            watermark,
            subtitle,
            audio,
            progress_callback,
            timeout_seconds,
        )
