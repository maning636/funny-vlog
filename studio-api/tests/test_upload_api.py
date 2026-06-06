"""
Tests for upload API with five-layer security.
"""
import pytest
import os
import io
from unittest.mock import patch, AsyncMock, MagicMock
from fastapi.testclient import TestClient
from app.main import app
from app.core.database import get_db
from app.services.storage_service import reset_storage, LocalStorageBackend
from sqlalchemy.ext.asyncio import AsyncSession


client = TestClient(app)


async def override_get_db():
    """Override DB dependency for testing."""
    mock_session = MagicMock(spec=AsyncSession)
    yield mock_session


app.dependency_overrides[get_db] = override_get_db


# --- Helpers ---

def _make_png() -> bytes:
    """Create a minimal valid PNG file."""
    # PNG signature + minimal IHDR chunk
    sig = b"\x89PNG\r\n\x1a\n"
    # IHDR: width=1, height=1, bit_depth=8, color_type=2, compression=0, filter=0, interlace=0
    ihdr_data = b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
    import zlib
    import struct
    ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data) & 0xffffffff
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + struct.pack(">I", ihdr_crc)
    # IEND chunk
    iend_crc = zlib.crc32(b"IEND") & 0xffffffff
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", iend_crc)
    return sig + ihdr + iend


def _make_jpg() -> bytes:
    """Create a minimal valid JPEG file."""
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _make_mp3() -> bytes:
    """Create a minimal valid MP3 file."""
    return b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 16


def _make_fake(content: bytes, mime: str = "application/octet-stream"):
    """Build multipart form data file tuple."""
    return ("file", ("test.bin", io.BytesIO(content), mime))


# --- Test Cases ---

class TestUploadSuccess:
    @pytest.mark.asyncio
    async def test_upload_single_png(self, tmp_path):
        reset_storage()
        png = _make_png()

        mock_project = MagicMock()
        mock_project.id = 1

        mock_asset = MagicMock()
        mock_asset.id = 42
        mock_asset.project_id = 1
        mock_asset.type = "image"
        mock_asset.filename = "test.png"
        mock_asset.original_name = "test.png"
        mock_asset.mime_type = "image/png"
        mock_asset.size = len(png)
        mock_asset.storage_path = "projects/1/image/test.png"
        mock_asset.file_path = str(tmp_path / "projects/1/image/test.png")
        mock_asset.checksum = "abc123"
        mock_asset.scan_status = "pending"
        mock_asset.created_at = MagicMock()

        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=mock_project)

            with patch("app.api.v1.upload.AssetService") as MockAssetSvc:
                asset_svc = MockAssetSvc.return_value
                asset_svc.create_asset = AsyncMock(return_value=mock_asset)
                asset_svc.get_asset = AsyncMock(return_value=mock_asset)

                with patch("app.api.v1.upload.get_storage") as mock_get_storage:
                    mock_storage = MagicMock(spec=LocalStorageBackend)
                    mock_storage.save = AsyncMock(return_value=str(tmp_path / "projects/1/image/test.png"))
                    mock_get_storage.return_value = mock_storage

                    with patch("app.api.v1.upload.select") as mock_select:
                        mock_result = MagicMock()
                        mock_result.scalar_one_or_none = MagicMock(return_value=None)
                        mock_db_execute = AsyncMock(return_value=mock_result)
                        mock_session = MagicMock(spec=AsyncSession)
                        mock_session.execute = mock_db_execute
                        app.dependency_overrides[get_db] = lambda: mock_session

                        response = client.post(
                            "/api/v1/upload/",
                            data={"project_id": 1},
                            files={"files": ("test.png", io.BytesIO(png), "image/png")},
                        )
                        app.dependency_overrides[get_db] = override_get_db
                        assert response.status_code == 201
                        data = response.json()
                        assert len(data["success"]) == 1
                        assert data["success"][0]["category"] == "image"
                        assert data["success"][0]["mime_type"] == "image/png"
                        assert len(data["failed"]) == 0

    @pytest.mark.asyncio
    async def test_upload_multiple_files(self, tmp_path):
        reset_storage()
        png = _make_png()
        jpg = _make_jpg()

        mock_project = MagicMock()
        mock_project.id = 1

        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=mock_project)

            with patch("app.api.v1.upload.AssetService") as MockAssetSvc:
                asset_svc = MockAssetSvc.return_value

                def _make_asset(idx, name, cat, mime, size):
                    m = MagicMock()
                    m.id = idx
                    m.project_id = 1
                    m.type = cat
                    m.filename = name
                    m.original_name = name
                    m.mime_type = mime
                    m.size = size
                    m.storage_path = f"projects/1/{cat}/{name}"
                    m.file_path = str(tmp_path / f"projects/1/{cat}/{name}")
                    m.checksum = f"chk{idx}"
                    m.scan_status = "pending"
                    m.created_at = MagicMock()
                    return m

                asset_svc.create_asset = AsyncMock(side_effect=[
                    _make_asset(1, "a.png", "image", "image/png", len(png)),
                    _make_asset(2, "b.jpg", "image", "image/jpeg", len(jpg)),
                ])

                with patch("app.api.v1.upload.get_storage") as mock_get_storage:
                    mock_storage = MagicMock(spec=LocalStorageBackend)
                    mock_storage.save = AsyncMock(return_value=str(tmp_path))
                    mock_get_storage.return_value = mock_storage

                    with patch("app.api.v1.upload.select") as mock_select:
                        mock_result = MagicMock()
                        mock_result.scalar_one_or_none = MagicMock(return_value=None)
                        mock_db_execute = AsyncMock(return_value=mock_result)
                        mock_session = MagicMock(spec=AsyncSession)
                        mock_session.execute = mock_db_execute
                        app.dependency_overrides[get_db] = lambda: mock_session

                        response = client.post(
                            "/api/v1/upload/",
                            data={"project_id": 1},
                            files=[
                                ("files", ("a.png", io.BytesIO(png), "image/png")),
                                ("files", ("b.jpg", io.BytesIO(jpg), "image/jpeg")),
                            ],
                        )
                        app.dependency_overrides[get_db] = override_get_db
                        assert response.status_code == 201
                        data = response.json()
                        assert len(data["success"]) == 2
                        assert len(data["failed"]) == 0


class TestUploadSecurity:
    def test_project_not_found(self):
        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=None)

            response = client.post(
                "/api/v1/upload/",
                data={"project_id": 999},
                files={"files": ("test.png", io.BytesIO(b"x"), "image/png")},
            )
            assert response.status_code == 404
            assert response.json()["detail"] == "Project not found"

    @pytest.mark.asyncio
    async def test_mime_magic_mismatch(self, tmp_path):
        reset_storage()
        # Upload a text file claiming to be PNG
        fake_png = b"this is not a png"

        mock_project = MagicMock()
        mock_project.id = 1

        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=mock_project)

            response = client.post(
                "/api/v1/upload/",
                data={"project_id": 1},
                files={"files": ("fake.png", io.BytesIO(fake_png), "image/png")},
            )
            assert response.status_code == 201
            data = response.json()
            assert len(data["success"]) == 0
            assert len(data["failed"]) == 1
            assert "magic" in data["failed"][0]["reason"].lower() or "verify" in data["failed"][0]["reason"].lower()

    @pytest.mark.asyncio
    async def test_size_limit_exceeded(self, tmp_path):
        reset_storage()
        # Create a valid PNG header but oversized content
        png = _make_png()
        oversized = png + b"\x00" * (11 * 1024 * 1024)  # > 10MB

        mock_project = MagicMock()
        mock_project.id = 1

        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=mock_project)

            response = client.post(
                "/api/v1/upload/",
                data={"project_id": 1},
                files={"files": ("big.png", io.BytesIO(oversized), "image/png")},
            )
            assert response.status_code == 201
            data = response.json()
            assert len(data["success"]) == 0
            assert len(data["failed"]) == 1
            assert "exceeds" in data["failed"][0]["reason"].lower()

    @pytest.mark.asyncio
    async def test_path_traversal_filename(self, tmp_path):
        reset_storage()
        png = _make_png()

        mock_project = MagicMock()
        mock_project.id = 1

        mock_asset = MagicMock()
        mock_asset.id = 1
        mock_asset.project_id = 1
        mock_asset.type = "image"
        mock_asset.filename = "../../../etc_passwd.png"
        mock_asset.original_name = "../../../etc_passwd.png"
        mock_asset.mime_type = "image/png"
        mock_asset.size = len(png)
        mock_asset.storage_path = "projects/1/image/../../../etc_passwd.png"
        mock_asset.file_path = str(tmp_path / "projects/1/image/etc_passwd.png")
        mock_asset.checksum = "abc"
        mock_asset.scan_status = "pending"
        mock_asset.created_at = MagicMock()

        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=mock_project)

            with patch("app.api.v1.upload.AssetService") as MockAssetSvc:
                asset_svc = MockAssetSvc.return_value
                asset_svc.create_asset = AsyncMock(return_value=mock_asset)

                with patch("app.api.v1.upload.get_storage") as mock_get_storage:
                    mock_storage = MagicMock(spec=LocalStorageBackend)
                    saved_path = str(tmp_path / "projects/1/image/etc_passwd.png")
                    mock_storage.save = AsyncMock(return_value=saved_path)
                    mock_get_storage.return_value = mock_storage

                    with patch("app.api.v1.upload.select") as mock_select:
                        mock_result = MagicMock()
                        mock_result.scalar_one_or_none = MagicMock(return_value=None)
                        mock_db_execute = AsyncMock(return_value=mock_result)
                        mock_session = MagicMock(spec=AsyncSession)
                        mock_session.execute = mock_db_execute
                        app.dependency_overrides[get_db] = lambda: mock_session

                        response = client.post(
                            "/api/v1/upload/",
                            data={"project_id": 1},
                            files={"files": ("../../../etc_passwd.png", io.BytesIO(png), "image/png")},
                        )
                        app.dependency_overrides[get_db] = override_get_db
                        assert response.status_code == 201
                        data = response.json()
                        # The upload succeeds but filename is sanitized
                        assert len(data["success"]) == 1
                        # Storage path should be isolated under projects/{project_id}/
                        assert data["success"][0]["storage_path"].startswith("projects/1/")

    @pytest.mark.asyncio
    async def test_empty_file_rejected(self, tmp_path):
        reset_storage()
        mock_project = MagicMock()
        mock_project.id = 1

        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=mock_project)

            response = client.post(
                "/api/v1/upload/",
                data={"project_id": 1},
                files={"files": ("empty.png", io.BytesIO(b""), "image/png")},
            )
            assert response.status_code == 201
            data = response.json()
            assert len(data["success"]) == 0
            assert len(data["failed"]) == 1
            assert "empty" in data["failed"][0]["reason"].lower()

    @pytest.mark.asyncio
    async def test_disallowed_mime_type(self, tmp_path):
        reset_storage()
        mock_project = MagicMock()
        mock_project.id = 1

        with patch("app.api.v1.upload.ProjectService") as MockProjSvc:
            proj_svc = MockProjSvc.return_value
            proj_svc.get_project = AsyncMock(return_value=mock_project)

            response = client.post(
                "/api/v1/upload/",
                data={"project_id": 1},
                files={"files": ("evil.exe", io.BytesIO(b"MZ" + b"\x00" * 100), "application/x-msdownload")},
            )
            assert response.status_code == 201
            data = response.json()
            assert len(data["success"]) == 0
            assert len(data["failed"]) == 1
            assert "whitelist" in data["failed"][0]["reason"].lower()


class TestStorageBackend:
    @pytest.mark.asyncio
    async def test_local_storage_path_traversal_blocked(self, tmp_path):
        backend = LocalStorageBackend(str(tmp_path))
        with pytest.raises(ValueError, match="Path traversal"):
            await backend.save("../../../etc/passwd", b"evil")

    @pytest.mark.asyncio
    async def test_local_storage_save_and_read(self, tmp_path):
        backend = LocalStorageBackend(str(tmp_path))
        await backend.save("test/hello.txt", b"world")
        content = await backend.read("test/hello.txt")
        assert content == b"world"
        assert await backend.exists("test/hello.txt")
        assert await backend.delete("test/hello.txt")
        assert not await backend.exists("test/hello.txt")

    @pytest.mark.asyncio
    async def test_local_storage_path_traversal(self, tmp_path):
        backend = LocalStorageBackend(str(tmp_path))
        with pytest.raises(ValueError, match="Path traversal"):
            await backend.save("../../../etc/passwd", b"evil")


class TestUploadSecurityModule:
    def test_sanitize_filename_removes_traversal(self):
        from app.services.upload_security import sanitize_filename
        assert sanitize_filename("../../../etc/passwd") == "passwd"
        assert sanitize_filename("<script>alert(1)</script>") == "script"
        assert sanitize_filename("") == "unnamed_file"

    def test_get_safe_filename_adds_valid_extension(self):
        from app.services.upload_security import get_safe_filename, ALLOWED_TYPES
        result = get_safe_filename("photo", "image")
        assert any(result.endswith(ext) for ext in ALLOWED_TYPES["image"]["ext"])
        result = get_safe_filename("video", "video")
        assert any(result.endswith(ext) for ext in ALLOWED_TYPES["video"]["ext"])
        result = get_safe_filename("music", "audio")
        assert any(result.endswith(ext) for ext in ALLOWED_TYPES["audio"]["ext"])
        result = get_safe_filename("font", "font")
        assert any(result.endswith(ext) for ext in ALLOWED_TYPES["font"]["ext"])

    def test_compute_checksum(self):
        from app.services.upload_security import compute_checksum
        assert compute_checksum(b"hello") == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"

    def test_storage_path_isolation(self):
        from app.services.upload_security import get_storage_path
        path = get_storage_path(42, "image", "test.png")
        assert path == "projects/42/image/test.png"

    def test_check_file_size_limits(self):
        from app.services.upload_security import check_file_size
        # Image: 10MB
        check_file_size("image", 10 * 1024 * 1024)
        with pytest.raises(ValueError, match="exceeds"):
            check_file_size("image", 10 * 1024 * 1024 + 1)
        # Video: 500MB
        check_file_size("video", 500 * 1024 * 1024)
        with pytest.raises(ValueError, match="exceeds"):
            check_file_size("video", 500 * 1024 * 1024 + 1)
        # Audio: 50MB
        check_file_size("audio", 50 * 1024 * 1024)
        with pytest.raises(ValueError, match="exceeds"):
            check_file_size("audio", 50 * 1024 * 1024 + 1)

    def test_check_file_type_valid_png(self):
        from app.services.upload_security import check_file_type
        png = _make_png()
        cat, mime = check_file_type(png, "image/png")
        assert cat == "image"
        assert mime == "image/png"

    def test_check_file_type_valid_jpg(self):
        from app.services.upload_security import check_file_type
        jpg = _make_jpg()
        cat, mime = check_file_type(jpg, "image/jpeg")
        assert cat == "image"
        assert mime == "image/jpeg"

    def test_check_file_type_mime_not_in_whitelist(self):
        from app.services.upload_security import check_file_type
        with pytest.raises(ValueError, match="whitelist"):
            check_file_type(b"something", "application/x-msdownload")

    def test_check_file_type_magic_mismatch(self):
        from app.services.upload_security import check_file_type
        with pytest.raises(ValueError, match="magic"):
            check_file_type(b"not a real png", "image/png")

    def test_scan_file_returns_pending_without_clamav(self):
        import asyncio
        from app.services.upload_security import scan_file
        result = asyncio.get_event_loop().run_until_complete(scan_file(b"clean"))
        assert result == "pending"
