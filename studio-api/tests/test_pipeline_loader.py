"""Tests for PipelineLoader — YAML loading, caching, and stage extraction."""
import pytest
from pathlib import Path
from app.services.pipeline_loader import PipelineLoader


def _write_yaml(path: Path, name: str, content: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{name}.yaml").write_text(content, encoding="utf-8")


@pytest.fixture
def pipeline_dir(tmp_path: Path) -> Path:
    d = tmp_path / "pipeline_defs"
    _write_yaml(d, "alpha", """
name: alpha
label: Alpha
description: first
stages:
  render:
    label: Render
    tools_available: ["hyperframes_compose"]
    checkpoint_required: true
  export:
    label: Export
    tools_available: ["ffmpeg_concat"]
    checkpoint_required: false
""")
    _write_yaml(d, "beta", """
name: beta
label: Beta
stages:
  script:
    tools_available: ["doubao_tts", "edge_tts"]
""")
    return d


@pytest.fixture
def loader(pipeline_dir: Path) -> PipelineLoader:
    # Force the loader to look at our tmp pipeline dir regardless of
    # OPENMONTAGE_ROOT / repo layout.
    loader = PipelineLoader()
    loader.pipeline_dir = pipeline_dir
    loader._cache = {}
    return loader


class TestLoadAll:
    def test_loads_every_yaml(self, loader: PipelineLoader):
        cache = loader.load_all()
        assert set(cache.keys()) == {"alpha", "beta"}
        assert cache["alpha"]["name"] == "alpha"
        assert cache["beta"]["stages"]["script"]["tools_available"] == [
            "doubao_tts", "edge_tts"
        ]

    def test_load_clears_stale_cache(self, loader: PipelineLoader):
        loader._cache = {"ghost": {"name": "ghost", "stages": {}}}
        loader.load_all()
        assert "ghost" not in loader._cache

    def test_loads_empty_dir(self, tmp_path: Path):
        loader = PipelineLoader()
        empty = tmp_path / "empty"
        empty.mkdir()
        loader.pipeline_dir = empty
        loader._cache = {}
        assert loader.load_all() == {}

    def test_missing_dir_returns_empty(self, tmp_path: Path):
        loader = PipelineLoader()
        loader.pipeline_dir = tmp_path / "does_not_exist"
        loader._cache = {}
        assert loader.load_all() == {}

    def test_skip_non_yaml_files(self, tmp_path: Path):
        d = tmp_path / "mixed"
        d.mkdir()
        _write_yaml(d, "real", "name: real\nstages: {a: {tools_available: []}}\n")
        (d / "readme.md").write_text("# notes\n", encoding="utf-8")
        (d / "schema.json").write_text("{}", encoding="utf-8")
        loader = PipelineLoader()
        loader.pipeline_dir = d
        loader._cache = {}
        cache = loader.load_all()
        assert set(cache.keys()) == {"real"}

    def test_invalid_yaml_surfaces_error(self, tmp_path: Path):
        d = tmp_path / "bad"
        d.mkdir()
        # Truly malformed YAML — unclosed flow mapping triggers a YAMLError.
        (d / "broken.yaml").write_text("name: broken\nstages: {a: \n", encoding="utf-8")
        _write_yaml(d, "good", "name: good\nstages: {a: {tools_available: []}}\n")
        loader = PipelineLoader()
        loader.pipeline_dir = d
        loader._cache = {}
        # The loader does not currently catch YAMLError; verify it surfaces
        # so the caller can decide how to handle malformed files.
        with pytest.raises(Exception):
            loader.load_all()


class TestGetPipeline:
    def test_returns_cached_entry(self, loader: PipelineLoader):
        loader._cache = {"x": {"name": "x", "stages": {}}}
        assert loader.get_pipeline("x") == {"name": "x", "stages": {}}

    def test_lazy_loads_on_miss(self, loader: PipelineLoader):
        assert loader.get_pipeline("alpha")["name"] == "alpha"

    def test_unknown_pipeline_returns_empty(self, loader: PipelineLoader):
        assert loader.get_pipeline("nope") == {}


class TestGetStages:
    def test_extracts_stages_in_yaml_order(self, loader: PipelineLoader):
        stages = loader.get_stages("alpha")
        assert [s["id"] for s in stages] == ["render", "export"]

    def test_stage_shape(self, loader: PipelineLoader):
        stages = loader.get_stages("alpha")
        render = stages[0]
        assert render == {
            "id": "render",
            "label": "Render",
            "tools_available": ["hyperframes_compose"],
            "checkpoint_required": True,
        }

    def test_stage_defaults(self, loader: PipelineLoader):
        stages = loader.get_stages("beta")
        script = stages[0]
        # No explicit checkpoint_required / label in YAML
        assert script["checkpoint_required"] is False
        assert script["label"] == "script"  # defaults to id

    def test_unknown_pipeline_returns_empty(self, loader: PipelineLoader):
        assert loader.get_stages("nope") == []


class TestListPipelineNames:
    def test_lists_all_loaded(self, loader: PipelineLoader):
        names = loader.list_pipeline_names()
        assert set(names) == {"alpha", "beta"}

    def test_lazy_loads_if_empty(self, loader: PipelineLoader):
        loader._cache = {}
        assert set(loader.list_pipeline_names()) == {"alpha", "beta"}

    def test_empty_dir_returns_empty(self, tmp_path: Path):
        loader = PipelineLoader()
        empty = tmp_path / "empty"
        empty.mkdir()
        loader.pipeline_dir = empty
        loader._cache = {}
        assert loader.list_pipeline_names() == []


class TestErrorHandling:
    def test_cyclic_references_not_supported(self, tmp_path: Path):
        # Pipeline definitions in this codebase are flat dicts; there is no
        # "imports" / "$ref" mechanism, so cyclic references are impossible.
        # This test guards against future regressions if such a feature is added.
        d = tmp_path / "cyclic"
        d.mkdir()
        (d / "cycle.yaml").write_text(
            "name: cycle\nimports: [cycle]\nstages: {a: {tools_available: []}}\n",
            encoding="utf-8",
        )
        loader = PipelineLoader()
        loader.pipeline_dir = d
        loader._cache = {}
        # If/when imports are implemented, this will raise. Until then,
        # the loader simply returns the file contents.
        cache = loader.load_all()
        assert "cycle" in cache

    def test_missing_field_in_yaml_silently_uses_defaults(self, tmp_path: Path):
        d = tmp_path / "minimal"
        d.mkdir()
        _write_yaml(d, "minimal", """
name: minimal
stages:
  render: {}
""")
        loader = PipelineLoader()
        loader.pipeline_dir = d
        loader._cache = {}
        stages = loader.get_stages("minimal")
        assert stages[0]["tools_available"] == []
        assert stages[0]["checkpoint_required"] is False
        assert stages[0]["label"] == "render"

    def test_non_dict_stage_value_falls_through(self, tmp_path: Path):
        # If a stage value is not a dict, get_stages will raise AttributeError
        # on the .get() call. The loader does not validate; it surfaces the
        # malformed structure to the caller.
        d = tmp_path / "weird"
        d.mkdir()
        _write_yaml(d, "weird", """
name: weird
stages:
  render: not-a-dict
""")
        loader = PipelineLoader()
        loader.pipeline_dir = d
        loader._cache = {}
        with pytest.raises(AttributeError):
            loader.get_stages("weird")
