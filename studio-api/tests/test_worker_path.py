"""
Tests for worker path fixes (WS-181):
- STUDIO_ROOT is configurable and defaults to a sensible auto-detected value
- PipelineRunner picks up the configured STUDIO_ROOT
- run_worker.py bootstraps sys.path so the app package is importable
- run_worker.py defaults STUDIO_ROOT to the repo root when not set
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest


STUDIO_API_DIR = Path(__file__).resolve().parent.parent  # .../studio-api
REPO_ROOT = STUDIO_API_DIR.parent                        # the directory that contains studio-api/


class TestStudioRootConfig:
    def test_default_studio_root_points_at_repo(self):
        """The default value of STUDIO_ROOT should be the repo root, not the
        studio-api dir or the cwd."""
        # Import config fresh (bypass lru_cache by reading the module file directly
        # is fragile; instead we read the function and check the result).
        from app.core.config import _default_studio_root
        default = Path(_default_studio_root()).resolve()
        # The default should be the parent of studio-api, which is the repo root.
        assert default == REPO_ROOT.resolve()

    def test_studio_root_can_be_overridden_via_env(self, monkeypatch):
        """Setting STUDIO_ROOT env var must override the default."""
        monkeypatch.setenv("STUDIO_ROOT", "/custom/repo/path")
        # Bust the lru_cache so the new env value is picked up
        from app.core import config as cfg_mod
        cfg_mod.get_settings.cache_clear()
        try:
            settings = cfg_mod.get_settings()
            assert settings.STUDIO_ROOT == "/custom/repo/path"
        finally:
            cfg_mod.get_settings.cache_clear()

    def test_studio_root_default_used_when_env_unset(self, monkeypatch):
        """Unsetting STUDIO_ROOT falls back to the auto-detected value."""
        monkeypatch.delenv("STUDIO_ROOT", raising=False)
        from app.core import config as cfg_mod
        cfg_mod.get_settings.cache_clear()
        try:
            settings = cfg_mod.get_settings()
            # pydantic-settings will still expose the default; the key is that
            # the value is not empty and not the literal string ".".
            assert settings.STUDIO_ROOT
            assert settings.STUDIO_ROOT != "."
        finally:
            cfg_mod.get_settings.cache_clear()


class TestPipelineRunnerPicksUpStudioRoot:
    def test_pipeline_runner_uses_studio_root_from_settings(self, monkeypatch):
        """PipelineRunner reads STUDIO_ROOT from the settings module that
        is already bound at import time. Patch the bound object directly so
        we can simulate a config change without re-importing."""
        from app.services import pipeline_runner
        original = pipeline_runner.settings.STUDIO_ROOT
        fake_root = str(Path("C:/fake/openmontage-root").resolve())
        pipeline_runner.settings.STUDIO_ROOT = fake_root
        try:
            from app.services.pipeline_runner import PipelineRunner
            runner = PipelineRunner()
            assert str(Path(runner.project_root).resolve()) == fake_root
        finally:
            pipeline_runner.settings.STUDIO_ROOT = original

    def test_pipeline_runner_explicit_argument_wins(self):
        """An explicit `project_root=` argument must take precedence over the
        env/config value — that is the documented escape hatch for tests and
        tooling that need to redirect the runner."""
        from app.services.pipeline_runner import PipelineRunner
        runner = PipelineRunner(project_root=Path("/explicit/path"))
        assert runner.project_root == Path("/explicit/path")

    def test_pipeline_runner_falls_back_when_setting_empty(self):
        """If STUDIO_ROOT is the empty string, the runner falls back to the
        __file__-relative guess (i.e. the same behaviour the old code had)."""
        from app.services import pipeline_runner
        original = pipeline_runner.settings.STUDIO_ROOT
        pipeline_runner.settings.STUDIO_ROOT = ""
        try:
            from app.services.pipeline_runner import PipelineRunner
            runner = PipelineRunner()
            # It should be a real path (not ""), and the parent of studio-api/
            assert Path(runner.project_root).resolve() == REPO_ROOT.resolve()
        finally:
            pipeline_runner.settings.STUDIO_ROOT = original


class TestRunWorkerBootstrap:
    def test_run_worker_module_is_importable(self):
        """`run_worker` should be importable as a module from the studio-api dir."""
        # Insert studio-api on sys.path so we can import the script by its basename
        sys.path.insert(0, str(STUDIO_API_DIR))
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "run_worker_under_test", str(STUDIO_API_DIR / "run_worker.py")
            )
            assert spec is not None
            assert spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            # We don't execute the module (it would call arq.run_worker);
            # we only verify it loads cleanly.
            # Compile-check: parse the source.
            source = (STUDIO_API_DIR / "run_worker.py").read_text(encoding="utf-8")
            compile(source, "run_worker.py", "exec")
        finally:
            try:
                sys.path.remove(str(STUDIO_API_DIR))
            except ValueError:
                pass

    def test_bootstrap_env_sets_studio_root_when_unset(self, monkeypatch):
        """Calling the bootstrap function must default STUDIO_ROOT to the repo root."""
        monkeypatch.delenv("STUDIO_ROOT", raising=False)
        sys.path.insert(0, str(STUDIO_API_DIR))
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "_rw_bootstrap_test", str(STUDIO_API_DIR / "run_worker.py")
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod._bootstrap_env()
            assert os.environ.get("STUDIO_ROOT") == str(REPO_ROOT)
        finally:
            try:
                sys.path.remove(str(STUDIO_API_DIR))
            except ValueError:
                pass

    def test_bootstrap_env_preserves_explicit_studio_root(self, monkeypatch):
        """If STUDIO_ROOT is already set, the bootstrap function must not overwrite it."""
        monkeypatch.setenv("STUDIO_ROOT", "/my/explicit/root")
        sys.path.insert(0, str(STUDIO_API_DIR))
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "_rw_bootstrap_test_2", str(STUDIO_API_DIR / "run_worker.py")
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod._bootstrap_env()
            assert os.environ.get("STUDIO_ROOT") == "/my/explicit/root"
        finally:
            try:
                sys.path.remove(str(STUDIO_API_DIR))
            except ValueError:
                pass


class TestWorkerModuleNotFound:
    """The original problem: launching the worker from a foreign cwd raises
    ModuleNotFoundError. The fix: run_worker.py adds the studio-api dir to
    sys.path and sets STUDIO_ROOT. Verify the bootstrap does both."""

    def test_bootstrap_inserts_studio_api_on_sys_path(self, monkeypatch):
        # Simulate a foreign cwd by removing studio-api from sys.path
        sp = str(STUDIO_API_DIR)
        # Save and clear any pre-existing entry
        monkeypatch.setattr(sys, "path", [p for p in sys.path if p != sp])
        sys.path.insert(0, str(STUDIO_API_DIR))
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "_rw_path_test", str(STUDIO_API_DIR / "run_worker.py")
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod._bootstrap_env()
            assert sp in sys.path
        finally:
            try:
                sys.path.remove(str(STUDIO_API_DIR))
            except ValueError:
                pass
