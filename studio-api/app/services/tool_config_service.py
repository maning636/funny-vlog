from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List, Optional
from app.models.tool_config import ToolConfig
from app.services.crypto_service import encrypt_api_key, decrypt_api_key


class ToolConfigService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_tools(self, skip: int = 0, limit: int = 200) -> List[ToolConfig]:
        result = await self.db.execute(select(ToolConfig).offset(skip).limit(limit))
        return result.scalars().all()

    async def get_tool(self, tool_id: int) -> Optional[ToolConfig]:
        result = await self.db.execute(select(ToolConfig).where(ToolConfig.id == tool_id))
        return result.scalar_one_or_none()

    async def get_tool_by_name(self, tool_name: str) -> Optional[ToolConfig]:
        result = await self.db.execute(select(ToolConfig).where(ToolConfig.tool_name == tool_name))
        return result.scalar_one_or_none()

    async def create_tool(self, data: dict) -> ToolConfig:
        # Encrypt API key before storing
        api_key = data.pop("api_key", None)
        if api_key:
            data["api_key_encrypted"] = encrypt_api_key(api_key)
        tool = ToolConfig(**data)
        self.db.add(tool)
        await self.db.commit()
        await self.db.refresh(tool)
        return tool

    async def update_tool(self, tool_id: int, data: dict) -> Optional[ToolConfig]:
        tool = await self.get_tool(tool_id)
        if not tool:
            return None
        api_key = data.pop("api_key", None)
        if api_key:
            data["api_key_encrypted"] = encrypt_api_key(api_key)
        for key, value in data.items():
            if hasattr(tool, key):
                setattr(tool, key, value)
        await self.db.commit()
        await self.db.refresh(tool)
        return tool

    async def delete_tool(self, tool_id: int) -> bool:
        tool = await self.get_tool(tool_id)
        if not tool:
            return False
        await self.db.delete(tool)
        await self.db.commit()
        return True

    async def get_decrypted_api_key(self, tool_name: str) -> Optional[str]:
        tool = await self.get_tool_by_name(tool_name)
        if not tool or not tool.api_key_encrypted:
            return None
        return decrypt_api_key(tool.api_key_encrypted)
