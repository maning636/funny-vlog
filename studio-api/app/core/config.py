from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./openmontage.db"
    REDIS_URL: str = "redis://localhost:6379"
    OPENMONTAGE_ROOT: str = "."
    SSE_HEARTBEAT_INTERVAL: int = 30
    MASTER_KEY: str = ""

    class Config:
        env_file = ".env"


@lru_cache()
def get_settings() -> Settings:
    return Settings()
