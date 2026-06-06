"""
Storage backend service supporting local filesystem and S3/MinIO.

Configuration via env:
  STORAGE_BACKEND=local|s3
  STORAGE_LOCAL_PATH=./uploads
  S3_ENDPOINT=https://s3.example.com
  S3_BUCKET=mybucket
  S3_ACCESS_KEY=xxx
  S3_SECRET_KEY=xxx
  S3_REGION=us-east-1
"""

import os
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from typing import BinaryIO
from app.core.config import get_settings

settings = get_settings()


class StorageBackend(ABC):
    """Abstract storage backend."""

    @abstractmethod
    async def save(self, relative_path: str, content: bytes) -> str:
        """Save content to relative_path. Returns the accessible path/URL."""
        ...

    @abstractmethod
    async def read(self, relative_path: str) -> bytes:
        """Read content from relative_path."""
        ...

    @abstractmethod
    async def delete(self, relative_path: str) -> bool:
        """Delete file at relative_path."""
        ...

    @abstractmethod
    async def exists(self, relative_path: str) -> bool:
        """Check if file exists."""
        ...


class LocalStorageBackend(StorageBackend):
    """Local filesystem storage backend."""

    def __init__(self, base_path: str):
        self.base_path = Path(base_path).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _full_path(self, relative_path: str) -> Path:
        # Prevent path traversal: resolve and ensure within base_path
        target = (self.base_path / relative_path).resolve()
        try:
            target.relative_to(self.base_path)
        except ValueError:
            raise ValueError(f"Path traversal detected: {relative_path}")
        return target

    async def save(self, relative_path: str, content: bytes) -> str:
        full = self._full_path(relative_path)
        full.parent.mkdir(parents=True, exist_ok=True)
        with open(full, "wb") as f:
            f.write(content)
        return str(full)

    async def read(self, relative_path: str) -> bytes:
        full = self._full_path(relative_path)
        with open(full, "rb") as f:
            return f.read()

    async def delete(self, relative_path: str) -> bool:
        full = self._full_path(relative_path)
        if full.exists():
            full.unlink()
            return True
        return False

    async def exists(self, relative_path: str) -> bool:
        return self._full_path(relative_path).exists()


class S3StorageBackend(StorageBackend):
    """S3/MinIO compatible storage backend."""

    def __init__(self):
        import boto3
        self.endpoint = settings.S3_ENDPOINT
        self.bucket = settings.S3_BUCKET
        self.region = settings.S3_REGION
        self.s3 = boto3.client(
            "s3",
            endpoint_url=self.endpoint or None,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=self.region,
        )

    async def save(self, relative_path: str, content: bytes) -> str:
        import asyncio
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.s3.put_object(Bucket=self.bucket, Key=relative_path, Body=content),
        )
        if self.endpoint:
            return f"{self.endpoint.rstrip('/')}/{self.bucket}/{relative_path}"
        return f"https://{self.bucket}.s3.{self.region}.amazonaws.com/{relative_path}"

    async def read(self, relative_path: str) -> bytes:
        import asyncio
        loop = asyncio.get_event_loop()
        response = await loop.run_in_executor(
            None,
            lambda: self.s3.get_object(Bucket=self.bucket, Key=relative_path),
        )
        return response["Body"].read()

    async def delete(self, relative_path: str) -> bool:
        import asyncio
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.s3.delete_object(Bucket=self.bucket, Key=relative_path),
        )
        return True

    async def exists(self, relative_path: str) -> bool:
        import asyncio
        loop = asyncio.get_event_loop()
        try:
            await loop.run_in_executor(
                None,
                lambda: self.s3.head_object(Bucket=self.bucket, Key=relative_path),
            )
            return True
        except Exception:
            return False


# Singleton factory
_storage_instance: StorageBackend | None = None


def get_storage() -> StorageBackend:
    """Get the configured storage backend singleton."""
    global _storage_instance
    if _storage_instance is not None:
        return _storage_instance

    backend = settings.STORAGE_BACKEND.lower()
    if backend == "s3":
        _storage_instance = S3StorageBackend()
    else:
        _storage_instance = LocalStorageBackend(settings.STORAGE_LOCAL_PATH)
    return _storage_instance


def reset_storage() -> None:
    """Reset storage singleton (for testing)."""
    global _storage_instance
    _storage_instance = None
