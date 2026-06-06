"""
Asset service for database CRUD operations.
"""

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from typing import List, Optional
from app.models.asset import Asset


class AssetService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_assets(
        self,
        project_id: Optional[int] = None,
        asset_type: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> List[Asset]:
        stmt = select(Asset)
        if project_id is not None:
            stmt = stmt.where(Asset.project_id == project_id)
        if asset_type is not None:
            stmt = stmt.where(Asset.type == asset_type)
        result = await self.db.execute(stmt.offset(skip).limit(limit))
        return result.scalars().all()

    async def get_asset(self, asset_id: int) -> Optional[Asset]:
        result = await self.db.execute(select(Asset).where(Asset.id == asset_id))
        return result.scalar_one_or_none()

    async def create_asset(self, data: dict) -> Asset:
        asset = Asset(**data)
        self.db.add(asset)
        await self.db.commit()
        await self.db.refresh(asset)
        return asset

    async def update_asset(self, asset_id: int, data: dict) -> Optional[Asset]:
        asset = await self.get_asset(asset_id)
        if not asset:
            return None
        for key, value in data.items():
            if hasattr(asset, key):
                setattr(asset, key, value)
        await self.db.commit()
        await self.db.refresh(asset)
        return asset

    async def delete_asset(self, asset_id: int) -> bool:
        asset = await self.get_asset(asset_id)
        if not asset:
            return False
        await self.db.delete(asset)
        await self.db.commit()
        return True
