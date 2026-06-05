"""Tests for database configuration and Alembic migration compatibility."""
import pytest
from app.core.config import get_settings, Settings
from app.core.database import engine, Base
from app.models import project, task, asset, tool_config  # noqa: ensure models loaded


class TestConfig:
    def test_default_is_sqlite(self):
        settings = get_settings()
        assert settings.is_sqlite is True
        assert settings.is_postgres is False

    def test_postgres_url_detection(self):
        s = Settings(DATABASE_URL="postgresql+asyncpg://user:pass@localhost/db")
        assert s.is_postgres is True
        assert s.is_sqlite is False

    def test_sqlite_url_normalization(self):
        # The database module normalizes sqlite:/// to sqlite+aiosqlite:///
        s = Settings(DATABASE_URL="sqlite:///./test.db")
        assert s.is_sqlite is True


class TestMigrationScript:
    def test_migration_script_importable(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "migration",
            "alembic/versions/a435fc40b221_initial_schema_v020.py",
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert hasattr(mod, "upgrade")
        assert hasattr(mod, "downgrade")
        assert mod.revision == "a435fc40b221"


class TestBaseMetadata:
    def test_all_tables_registered(self):
        table_names = {t.name for t in Base.metadata.sorted_tables}
        expected = {"projects", "tasks", "assets", "tool_configs"}
        assert expected.issubset(table_names)
