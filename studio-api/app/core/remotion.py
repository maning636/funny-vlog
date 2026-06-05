"""
Remotion CLI wrapper for video rendering.

Input: composition config JSON
Output: raw video file path
Timeout: default 5 minutes (configurable via REMOTION_TIMEOUT_SECONDS)
"""

import os
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, Any, Optional, Callable
from dataclasses import dataclass


@dataclass
class RemotionConfig:
    """Configuration for Remotion render."""
    composition_id: str
    props: Dict[str, Any]
    output_filename: str = "out.mp4"
    image_format: str = "jpeg"
    codec: str = "h264"
    concurrency: int = 1
    timeout_seconds: int = 300


class RemotionRenderer:
    """Wrapper around Remotion CLI for video rendering."""

    def __init__(self, remotion_root: Optional[Path] = None, npx_path: Optional[str] = None):
        self.npx_path = npx_path or shutil.which("npx") or "npx"
        self.remotion_root = remotion_root
        self._available = shutil.which("npx") is not None

    @property
    def is_available(self) -> bool:
        """Check if Remotion CLI is available."""
        return self._available

    def _build_cmd(self, config: RemotionConfig, output_path: str) -> list:
        """Build the Remotion CLI render command."""
        cmd = [
            self.npx_path,
            "remotion",
            "render",
            config.composition_id,
            output_path,
            "--codec", config.codec,
            "--image-format", config.image_format,
            "--concurrency", str(config.concurrency),
        ]
        if config.props:
            # Write props to a temp file and pass via --props
            props_file = os.path.join(tempfile.gettempdir(), f"remotion_props_{os.getpid()}.json")
            with open(props_file, "w", encoding="utf-8") as f:
                json.dump(config.props, f)
            cmd.extend(["--props", props_file])
        if self.remotion_root:
            cmd.extend(["--bundle-cache", os.path.join(str(self.remotion_root), ".remotion")])
        return cmd

    def render(
        self,
        config: RemotionConfig,
        output_dir: Path,
        progress_callback: Optional[Callable[[int], None]] = None,
    ) -> Dict[str, Any]:
        """
        Render a video using Remotion CLI.

        Returns:
            Dict with keys: success, output_path, error (optional), stderr (optional)
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / config.output_filename

        if not self.is_available:
            return {
                "success": False,
                "error": "Remotion CLI (npx) not available",
                "output_path": str(output_path),
            }

        cmd = self._build_cmd(config, str(output_path))
        cwd = str(self.remotion_root) if self.remotion_root else str(output_dir)

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=config.timeout_seconds,
                cwd=cwd,
            )
            if result.returncode != 0:
                return {
                    "success": False,
                    "error": f"Remotion render failed (exit code {result.returncode})",
                    "stderr": result.stderr,
                    "output_path": str(output_path),
                }
            # Simulate progress callback for completion
            if progress_callback:
                progress_callback(100)
            return {
                "success": True,
                "output_path": str(output_path),
                "stdout": result.stdout,
            }
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": f"Remotion render timeout after {config.timeout_seconds}s",
                "output_path": str(output_path),
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "output_path": str(output_path),
            }

    async def render_async(
        self,
        config: RemotionConfig,
        output_dir: Path,
        progress_callback: Optional[Callable[[int], None]] = None,
    ) -> Dict[str, Any]:
        """Async wrapper for render (runs in thread pool)."""
        import asyncio
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.render, config, output_dir, progress_callback)


def render_composition(
    composition_config: Dict[str, Any],
    output_dir: Path,
    timeout_seconds: int = 300,
    remotion_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    High-level helper: render from a composition config dict.

    Args:
        composition_config: Dict with keys like composition_id, props, output_filename
        output_dir: Directory to write output video
        timeout_seconds: Max time to wait for render
        remotion_root: Optional Remotion project root directory

    Returns:
        Render result dict
    """
    config = RemotionConfig(
        composition_id=composition_config.get("composition_id", "Main"),
        props=composition_config.get("props", {}),
        output_filename=composition_config.get("output_filename", "out.mp4"),
        codec=composition_config.get("codec", "h264"),
        concurrency=composition_config.get("concurrency", 1),
        timeout_seconds=timeout_seconds,
    )
    renderer = RemotionRenderer(remotion_root=remotion_root)
    return renderer.render(config, output_dir)
