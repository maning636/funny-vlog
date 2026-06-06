"""
Upload API endpoint with five-layer security.

POST /api/v1/upload
  - project_id: int (form field)
  - files: list of UploadFile
  - uploader_id: int (form field, optional)

Supports: image, video, audio, font
"""

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List, Optional
from app.core.database import get_db
from app.models.asset import Asset
from app.services.asset_service import AssetService
from app.services.project_service import ProjectService
from app.services.storage_service import get_storage
from app.services.upload_security import (
    check_file_type,
    check_file_size,
    get_safe_filename,
    get_storage_path,
    compute_checksum,
    scan_file,
)
from pydantic import BaseModel
from datetime import datetime

router = APIRouter(prefix="/upload", tags=["upload"])


class UploadedFileOut(BaseModel):
    id: int
    project_id: int
    filename: str
    original_name: str
    mime_type: str
    size: int
    category: str
    storage_path: str
    checksum: str
    scan_status: str
    created_at: datetime

    class Config:
        from_attributes = True


class UploadResponse(BaseModel):
    success: List[UploadedFileOut]
    failed: List[dict]


@router.post("/", response_model=UploadResponse, status_code=201)
async def upload_files(
    project_id: int = Form(..., ge=1),
    files: List[UploadFile] = File(...),
    uploader_id: Optional[int] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """
    Upload multiple files with five-layer security.
    """
    # Verify project exists
    project_svc = ProjectService(db)
    project = await project_svc.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    storage = get_storage()
    asset_svc = AssetService(db)

    success = []
    failed = []

    for upload_file in files:
        original_name = upload_file.filename or "unnamed_file"
        try:
            content = await upload_file.read()
            size = len(content)

            if size == 0:
                failed.append({
                    "filename": original_name,
                    "reason": "Empty file",
                })
                continue

            # Layer 1: MIME + magic number
            declared_mime = upload_file.content_type or "application/octet-stream"
            category, mime_type = check_file_type(content, declared_mime)

            # Layer 2: File size limit
            check_file_size(category, size)

            # Layer 3: Filename sanitization
            safe_name = get_safe_filename(original_name, category)

            # Compute checksum
            checksum = compute_checksum(content)

            # Layer 5: Storage isolation by project_id
            relative_path = get_storage_path(project_id, category, safe_name)

            # Check for duplicate by checksum in same project
            dup_result = await db.execute(
                select(Asset).where(
                    Asset.project_id == project_id,
                    Asset.checksum == checksum,
                )
            )
            if dup_result.scalar_one_or_none():
                failed.append({
                    "filename": original_name,
                    "reason": "Duplicate file (same checksum) in this project",
                })
                continue

            # Save to storage
            full_path = await storage.save(relative_path, content)

            # Layer 4: Virus scan
            scan_status = await scan_file(content)

            # Create database record
            asset = await asset_svc.create_asset({
                "project_id": project_id,
                "type": category,
                "filename": safe_name,
                "original_name": original_name,
                "mime_type": mime_type,
                "size": size,
                "storage_path": relative_path,
                "file_path": full_path,
                "uploader_id": uploader_id,
                "checksum": checksum,
                "scan_status": scan_status,
                "meta": {
                    "declared_mime": declared_mime,
                    "safe_filename": safe_name,
                },
            })

            success.append(UploadedFileOut(
                id=asset.id,
                project_id=asset.project_id,
                filename=asset.filename,
                original_name=asset.original_name,
                mime_type=asset.mime_type,
                size=asset.size,
                category=asset.type,
                storage_path=asset.storage_path,
                checksum=asset.checksum,
                scan_status=asset.scan_status,
                created_at=asset.created_at,
            ))

        except ValueError as e:
            failed.append({
                "filename": original_name,
                "reason": str(e),
            })
        except Exception as e:
            failed.append({
                "filename": original_name,
                "reason": f"Internal error: {str(e)}",
            })
        finally:
            await upload_file.close()

    return UploadResponse(success=success, failed=failed)


@router.get("/assets", response_model=List[UploadedFileOut])
async def list_assets(
    project_id: Optional[int] = None,
    asset_type: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
):
    """List uploaded assets with optional filtering."""
    asset_svc = AssetService(db)
    assets = await asset_svc.list_assets(
        project_id=project_id, asset_type=asset_type, skip=skip, limit=limit
    )
    return [
        UploadedFileOut(
            id=a.id,
            project_id=a.project_id,
            filename=a.filename,
            original_name=a.original_name,
            mime_type=a.mime_type,
            size=a.size,
            category=a.type,
            storage_path=a.storage_path,
            checksum=a.checksum,
            scan_status=a.scan_status,
            created_at=a.created_at,
        )
        for a in assets
    ]


@router.get("/assets/{asset_id}", response_model=UploadedFileOut)
async def get_asset(asset_id: int, db: AsyncSession = Depends(get_db)):
    """Get a single asset by ID."""
    asset_svc = AssetService(db)
    asset = await asset_svc.get_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    return UploadedFileOut(
        id=asset.id,
        project_id=asset.project_id,
        filename=asset.filename,
        original_name=asset.original_name,
        mime_type=asset.mime_type,
        size=asset.size,
        category=asset.type,
        storage_path=asset.storage_path,
        checksum=asset.checksum,
        scan_status=asset.scan_status,
        created_at=asset.created_at,
    )


@router.delete("/assets/{asset_id}", status_code=204)
async def delete_asset(asset_id: int, db: AsyncSession = Depends(get_db)):
    """Delete an asset (DB record + storage file)."""
    asset_svc = AssetService(db)
    asset = await asset_svc.get_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    # Delete from storage
    storage = get_storage()
    try:
        await storage.delete(asset.storage_path)
    except Exception:
        pass  # Continue even if storage delete fails

    await asset_svc.delete_asset(asset_id)
    return None
