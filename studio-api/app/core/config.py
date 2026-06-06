from pydantic_settings import BaseSettings
from functools import lru_cache
from pathlib import Path


def _default_studio_root() -> str:
    """
    Best-effort default for STUDIO_ROOT.

    Layout: `<studio_root>/studio-api/app/core/config.py` is the file path of this
    module, so we walk up three parents to land on the studio root.
    Falls back to the current working directory if anything goes wrong.
    """
    try:
        return str(Path(__file__).resolve().parents[2].parent)
    except Exception:
        return "."


class Settings(BaseSettings):
    # Database: supports sqlite+aiosqlite (dev) and postgresql+asyncpg (production)
    DATABASE_URL: str = "sqlite+aiosqlite:///./openmontage.db"
    REDIS_URL: str = "redis://localhost:6379"
    OPENMONTAGE_ROOT: str = "."
    # Path to the repo root (the directory that contains studio-api/, studio-web/,
    # pipeline_defs/, projects/). Defaults to a `__file__`-relative guess; override
    # via env var when running the worker from a non-standard location.
    STUDIO_ROOT: str = _default_studio_root()
    SSE_HEARTBEAT_INTERVAL: int = 30
    MASTER_KEY: str = ""

    # Alembic: set to "true" to skip auto-create tables (use migrations instead)
    USE_ALEMBIC: bool = False

    # Remotion render settings
    REMOTION_TIMEOUT_SECONDS: int = 300
    REMOTION_ROOT: str = "."

    # FFmpeg post-processing settings
    FFMPEG_PRESET: str = "medium"   # ultrafast / superfast / veryfast / fast / medium
    FFMPEG_CRF: int = 23            # 18-28, lower = better quality
    FFMPEG_TIMEOUT_SECONDS: int = 300

    class Config:
        env_file = ".env"

    @property
    def is_postgres(self) -> bool:
        return self.DATABASE_URL.startswith("postgresql")

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")


@lru_cache()
def get_settings() -> Settings:
    return Settings()
