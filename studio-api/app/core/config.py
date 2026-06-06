from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Database: supports sqlite+aiosqlite (dev) and postgresql+asyncpg (production)
    DATABASE_URL: str = "sqlite+aiosqlite:///./openmontage.db"
    REDIS_URL: str = "redis://localhost:6379"
    OPENMONTAGE_ROOT: str = "."
    SSE_HEARTBEAT_INTERVAL: int = 30
    # v0.2.0 P2-9: SSE Last-Event-ID + heartbeat tunables
    SSE_HISTORY_SIZE: int = 100  # events kept per project for replay
    SSE_MAX_CONNECTIONS: int = 100  # per project, hard cap
    SSE_TIMEOUT_SECONDS: int = 0  # 0 = no idle timeout; close after N seconds of inactivity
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
