from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # Database: supports sqlite+aiosqlite (dev) and postgresql+asyncpg (production)
    DATABASE_URL: str = "sqlite+aiosqlite:///./openmontage.db"
    REDIS_URL: str = "redis://localhost:6379"
    OPENMONTAGE_ROOT: str = "."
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

    # Storage backend: local | s3
    STORAGE_BACKEND: str = "local"
    STORAGE_LOCAL_PATH: str = "./uploads"

    # S3 / MinIO settings
    S3_ENDPOINT: str = ""
    S3_BUCKET: str = ""
    S3_ACCESS_KEY: str = ""
    S3_SECRET_KEY: str = ""
    S3_REGION: str = "us-east-1"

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
