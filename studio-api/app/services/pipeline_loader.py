import os
import yaml
from pathlib import Path
from typing import Dict, Any, List
from app.core.config import get_settings

settings = get_settings()


def _resolve_pipeline_dir() -> Path:
    """Resolve pipeline_defs directory relative to project root."""
    # If OPENMONTAGE_ROOT is absolute, use it directly
    root = Path(settings.OPENMONTAGE_ROOT)
    if root.is_absolute():
        return root / "pipeline_defs"
    # Otherwise resolve relative to the studio-api directory's parent (project root)
    api_dir = Path(__file__).resolve().parent.parent.parent
    project_root = api_dir.parent
    return project_root / "pipeline_defs"


class PipelineLoader:
    def __init__(self):
        self._cache: Dict[str, Any] = {}
        self.pipeline_dir = _resolve_pipeline_dir()

    def load_all(self) -> Dict[str, Any]:
        """Load all Pipeline definitions from YAML files."""
        self._cache.clear()
        if not self.pipeline_dir.exists():
            return self._cache
        for yaml_file in self.pipeline_dir.glob("*.yaml"):
            with open(yaml_file, "r", encoding="utf-8") as f:
                self._cache[yaml_file.stem] = yaml.safe_load(f)
        return self._cache

    def get_pipeline(self, name: str) -> Dict[str, Any]:
        """Get a single pipeline definition by name."""
        if name not in self._cache:
            self.load_all()
        return self._cache.get(name, {})

    def get_stages(self, name: str) -> List[Dict[str, Any]]:
        """Get the stages list for a pipeline."""
        pipeline = self.get_pipeline(name)
        stages = pipeline.get("stages", {})
        return [
            {
                "id": stage_id,
                "label": config.get("label", stage_id),
                "tools_available": config.get("tools_available", []),
                "checkpoint_required": config.get("checkpoint_required", False),
            }
            for stage_id, config in stages.items()
        ]

    def list_pipeline_names(self) -> List[str]:
        """List all available pipeline definition names."""
        if not self._cache:
            self.load_all()
        return list(self._cache.keys())
