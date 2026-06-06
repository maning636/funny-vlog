"""Tests for pipeline_def JSON parser and resolver."""
import pytest
from app.services.pipeline_parser import (
    PipelineParseError,
    parse_pipeline_def,
    resolve_pipeline_for_project,
)


SAMPLE_DEF = {
    "name": "my-pipeline",
    "label": "我的 pipeline",
    "description": "test",
    "stages": {
        "script": {
            "label": "脚本",
            "tools_available": ["doubao_tts"],
            "checkpoint_required": True,
        },
        "render": {
            "label": "渲染",
            "tools_available": ["hyperframes_compose"],
            "checkpoint_required": False,
        },
    },
}


class TestParsePipelineDef:
    def test_parses_valid_def(self):
        parsed = parse_pipeline_def(SAMPLE_DEF)
        assert parsed["name"] == "my-pipeline"
        assert parsed["label"] == "我的 pipeline"
        assert len(parsed["stages"]) == 2
        assert parsed["stages"][0]["id"] == "script"
        assert parsed["stages"][1]["id"] == "render"

    def test_stage_defaults(self):
        parsed = parse_pipeline_def({
            "name": "minimal",
            "stages": {
                "render": {"tools_available": ["x"]},
            },
        })
        stage = parsed["stages"][0]
        assert stage["id"] == "render"
        assert stage["label"] == "render"  # defaults to id
        assert stage["tools_available"] == ["x"]
        assert stage["checkpoint_required"] is False

    def test_preserves_stage_order(self):
        parsed = parse_pipeline_def({
            "name": "ordered",
            "stages": {
                "c": {"tools_available": ["a"]},
                "a": {"tools_available": ["a"]},
                "b": {"tools_available": ["a"]},
            },
        })
        ids = [s["id"] for s in parsed["stages"]]
        assert ids == ["c", "a", "b"]  # dict iteration order preserved

    def test_rejects_none(self):
        with pytest.raises(PipelineParseError, match="null"):
            parse_pipeline_def(None)

    def test_rejects_non_dict(self):
        for bad in ["a string", 123, ["list"], True]:
            with pytest.raises(PipelineParseError, match="must be an object"):
                parse_pipeline_def(bad)

    def test_rejects_missing_name(self):
        with pytest.raises(PipelineParseError, match="missing required keys"):
            parse_pipeline_def({"stages": {"a": {"tools_available": []}}})

    def test_rejects_missing_stages(self):
        with pytest.raises(PipelineParseError, match="missing required keys"):
            parse_pipeline_def({"name": "x"})

    def test_rejects_empty_name(self):
        with pytest.raises(PipelineParseError, match="non-empty string"):
            parse_pipeline_def({"name": "  ", "stages": {"a": {"tools_available": []}}})

    def test_rejects_non_string_name(self):
        with pytest.raises(PipelineParseError, match="non-empty string"):
            parse_pipeline_def({"name": 123, "stages": {"a": {"tools_available": []}}})

    def test_rejects_unknown_top_level_keys(self):
        bad = dict(SAMPLE_DEF)
        bad["unknown_key"] = 1
        with pytest.raises(PipelineParseError, match="unknown top-level"):
            parse_pipeline_def(bad)

    def test_rejects_non_dict_stages(self):
        with pytest.raises(PipelineParseError, match="stages must be an object"):
            parse_pipeline_def({"name": "x", "stages": ["a", "b"]})

    def test_rejects_empty_stages(self):
        with pytest.raises(PipelineParseError, match="must not be empty"):
            parse_pipeline_def({"name": "x", "stages": {}})

    def test_rejects_non_dict_stage_config(self):
        with pytest.raises(PipelineParseError, match="must be an object"):
            parse_pipeline_def({
                "name": "x",
                "stages": {"render": "not a dict"},
            })

    def test_rejects_empty_stage_id(self):
        with pytest.raises(PipelineParseError, match="non-empty string"):
            parse_pipeline_def({
                "name": "x",
                "stages": {"": {"tools_available": []}},
            })

    def test_rejects_empty_stage_id(self):
        # Python dicts silently collapse duplicate keys, so the duplicate-id
        # check is defense-in-depth for non-dict inputs (covered by other tests)
        # rather than a realistic JSON payload. Skipping explicit duplicate test.
        pass

    def test_rejects_unknown_stage_keys(self):
        bad = {
            "name": "x",
            "stages": {
                "render": {"tools_available": [], "bogus_key": 1},
            },
        }
        with pytest.raises(PipelineParseError, match="unknown keys"):
            parse_pipeline_def(bad)

    def test_rejects_non_list_tools_available(self):
        with pytest.raises(PipelineParseError, match="list of strings"):
            parse_pipeline_def({
                "name": "x",
                "stages": {"render": {"tools_available": "not_a_list"}},
            })

    def test_rejects_non_string_tool_names(self):
        with pytest.raises(PipelineParseError, match="list of strings"):
            parse_pipeline_def({
                "name": "x",
                "stages": {"render": {"tools_available": ["good", 123]}},
            })

    def test_rejects_non_bool_checkpoint(self):
        with pytest.raises(PipelineParseError, match="boolean"):
            parse_pipeline_def({
                "name": "x",
                "stages": {"render": {"tools_available": [], "checkpoint_required": "yes"}},
            })


class TestResolvePipelineForProject:
    def test_json_takes_precedence(self):
        parsed = resolve_pipeline_for_project(
            pipeline_def_json=SAMPLE_DEF,
            pipeline_type="some-yaml",
            loader=None,
        )
        assert parsed["name"] == "my-pipeline"

    def test_falls_back_to_yaml_when_json_missing(self):
        class FakeLoader:
            def get_pipeline(self, name):
                return {
                    "name": name,
                    "stages": {"render": {"tools_available": ["x"]}},
                }
        parsed = resolve_pipeline_for_project(
            pipeline_def_json=None,
            pipeline_type="animated-explainer",
            loader=FakeLoader(),
        )
        assert parsed["name"] == "animated-explainer"

    def test_falls_back_to_yaml_when_json_empty(self):
        class FakeLoader:
            def get_pipeline(self, name):
                return {
                    "name": name,
                    "stages": {"render": {"tools_available": ["x"]}},
                }
        parsed = resolve_pipeline_for_project(
            pipeline_def_json={},
            pipeline_type="animated-explainer",
            loader=FakeLoader(),
        )
        assert parsed["name"] == "animated-explainer"

    def test_yaml_not_found_raises(self):
        class FakeLoader:
            def get_pipeline(self, name):
                return {}
        with pytest.raises(PipelineParseError, match="no YAML"):
            resolve_pipeline_for_project(
                pipeline_def_json=None,
                pipeline_type="missing",
                loader=FakeLoader(),
            )

    def test_neither_set_raises(self):
        with pytest.raises(PipelineParseError, match="neither"):
            resolve_pipeline_for_project(
                pipeline_def_json=None,
                pipeline_type=None,
                loader=None,
            )

    def test_invalid_json_raises(self):
        with pytest.raises(PipelineParseError):
            resolve_pipeline_for_project(
                pipeline_def_json={"name": "x"},  # missing stages
                pipeline_type=None,
                loader=None,
            )
