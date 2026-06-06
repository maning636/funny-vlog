"""
Pipeline definition parser.

Parses a JSON pipeline_def (stored on Project.pipeline_def) into a validated
Pipeline object. Mirrors the YAML schema in pipeline_defs/*.yaml.

Raises PipelineParseError on any structural problem so callers (e.g. the
execute_task endpoint) can translate it to a 400 with a descriptive message.
"""
from __future__ import annotations

from typing import Any, Dict, List


class PipelineParseError(ValueError):
    """Raised when a pipeline_def cannot be parsed into a valid Pipeline."""


_REQUIRED_TOP_KEYS = {"name", "stages"}
_KNOWN_TOP_KEYS = {"name", "label", "description", "stages"}
_REQUIRED_STAGE_KEYS: set = set()
_KNOWN_STAGE_KEYS = {
    "label",
    "tools_available",
    "checkpoint_required",
    "composition",
    "input",
    "watermark",
    "subtitle",
    "audio",
}


def parse_pipeline_def(raw: Any) -> Dict[str, Any]:
    """Parse and validate a pipeline_def payload.

    Returns a normalized dict with keys: name, label, description, stages
    (an ordered list of {id, label, tools_available, checkpoint_required, raw}).

    Raises PipelineParseError on any structural problem.
    """
    if raw is None:
        raise PipelineParseError("pipeline_def is null")
    if not isinstance(raw, dict):
        raise PipelineParseError(
            f"pipeline_def must be an object, got {type(raw).__name__}"
        )

    missing = _REQUIRED_TOP_KEYS - set(raw.keys())
    if missing:
        raise PipelineParseError(
            f"pipeline_def missing required keys: {sorted(missing)}"
        )

    name = raw["name"]
    if not isinstance(name, str) or not name.strip():
        raise PipelineParseError("pipeline_def.name must be a non-empty string")

    unknown_top = set(raw.keys()) - _KNOWN_TOP_KEYS
    if unknown_top:
        raise PipelineParseError(
            f"pipeline_def has unknown top-level keys: {sorted(unknown_top)}"
        )

    stages_raw = raw["stages"]
    if not isinstance(stages_raw, dict):
        raise PipelineParseError("pipeline_def.stages must be an object")
    if not stages_raw:
        raise PipelineParseError("pipeline_def.stages must not be empty")

    stages: List[Dict[str, Any]] = []
    seen_ids: set = set()
    for stage_id, stage_cfg in stages_raw.items():
        if not isinstance(stage_id, str) or not stage_id.strip():
            raise PipelineParseError("stage id must be a non-empty string")
        if stage_id in seen_ids:
            raise PipelineParseError(f"duplicate stage id: {stage_id!r}")
        seen_ids.add(stage_id)

        if not isinstance(stage_cfg, dict):
            raise PipelineParseError(
                f"stage {stage_id!r} config must be an object, "
                f"got {type(stage_cfg).__name__}"
            )

        missing_stage = _REQUIRED_STAGE_KEYS - set(stage_cfg.keys())
        if missing_stage:
            raise PipelineParseError(
                f"stage {stage_id!r} missing required keys: "
                f"{sorted(missing_stage)}"
            )

        unknown_stage = set(stage_cfg.keys()) - _KNOWN_STAGE_KEYS
        if unknown_stage:
            raise PipelineParseError(
                f"stage {stage_id!r} has unknown keys: {sorted(unknown_stage)}"
            )

        tools_available = stage_cfg.get("tools_available", [])
        if not isinstance(tools_available, list) or not all(
            isinstance(t, str) for t in tools_available
        ):
            raise PipelineParseError(
                f"stage {stage_id!r}.tools_available must be a list of strings"
            )

        checkpoint_required = stage_cfg.get("checkpoint_required", False)
        if not isinstance(checkpoint_required, bool):
            raise PipelineParseError(
                f"stage {stage_id!r}.checkpoint_required must be a boolean"
            )

        stages.append({
            "id": stage_id,
            "label": stage_cfg.get("label", stage_id),
            "tools_available": tools_available,
            "checkpoint_required": checkpoint_required,
            "raw": stage_cfg,
        })

    return {
        "name": name,
        "label": raw.get("label", name),
        "description": raw.get("description", ""),
        "stages": stages,
    }


def resolve_pipeline_for_project(
    pipeline_def_json: Any,
    pipeline_type: str | None,
    loader,
) -> Dict[str, Any]:
    """Resolve a project to a parsed pipeline definition.

    Precedence:
      1. If project.pipeline_def (JSON) is set, parse and return it.
      2. Else if pipeline_type is set, fall back to the YAML loader.
      3. Else raise PipelineParseError.

    Returns a dict in the same shape as parse_pipeline_def.
    """
    if pipeline_def_json:
        return parse_pipeline_def(pipeline_def_json)

    if pipeline_type:
        yaml_def = loader.get_pipeline(pipeline_type)
        if not yaml_def:
            raise PipelineParseError(
                f"pipeline_type {pipeline_type!r} has no YAML definition"
            )
        return parse_pipeline_def(yaml_def)

    raise PipelineParseError(
        "project has neither pipeline_def (JSON) nor pipeline_type"
    )
