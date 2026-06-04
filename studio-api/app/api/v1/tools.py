from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.core.database import get_db
from app.services.tool_config_service import ToolConfigService
from app.services.tool_registry import ToolRegistryService
from pydantic import BaseModel, Field
from datetime import datetime

router = APIRouter(prefix="/tools", tags=["tools"])


class ToolCreate(BaseModel):
    tool_name: str = Field(..., max_length=100)
    api_key: str | None = Field(None, max_length=1000)
    is_active: bool = True
    quota_remaining: int | None = None
    config: dict | None = None


class ToolUpdate(BaseModel):
    tool_name: str | None = Field(None, max_length=100)
    api_key: str | None = Field(None, max_length=1000)
    is_active: bool | None = None
    quota_remaining: int | None = None
    config: dict | None = None


class ToolOut(BaseModel):
    id: int
    tool_name: str
    is_active: bool
    quota_remaining: int | None
    config: dict | None
    created_at: datetime

    class Config:
        from_attributes = True


@router.get("/", response_model=List[ToolOut])
async def list_tools(skip: int = 0, limit: int = 200, db: AsyncSession = Depends(get_db)):
    svc = ToolConfigService(db)
    return await svc.list_tools(skip=skip, limit=limit)


@router.post("/", response_model=ToolOut, status_code=201)
async def create_tool(payload: ToolCreate, db: AsyncSession = Depends(get_db)):
    svc = ToolConfigService(db)
    return await svc.create_tool(payload.model_dump(exclude_unset=True))


@router.put("/{tool_id}", response_model=ToolOut)
async def update_tool(tool_id: int, payload: ToolUpdate, db: AsyncSession = Depends(get_db)):
    svc = ToolConfigService(db)
    tool = await svc.update_tool(tool_id, payload.model_dump(exclude_unset=True))
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")
    return tool


# ---- ToolRegistry endpoints (real data) ----

@router.get("/status")
async def tools_status():
    """Return aggregate tool health status from ToolRegistry."""
    registry = ToolRegistryService()
    return registry.get_status_summary()


@router.get("/recommendations")
async def tool_recommendations(capability: str | None = None):
    """Get tool recommendations sorted by quality_score from ToolRegistry."""
    registry = ToolRegistryService()
    return registry.get_recommendations(capability=capability)


@router.get("/capabilities")
async def list_capabilities():
    """List all unique tool capabilities."""
    registry = ToolRegistryService()
    return {"capabilities": registry.get_capabilities()}


@router.get("/registry/{tool_name}")
async def get_tool_registry(tool_name: str):
    """Get detailed info for a specific tool from ToolRegistry."""
    registry = ToolRegistryService()
    tool = registry.get_tool(tool_name)
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found in registry")
    return {
        "tool_name": tool.name,
        "capability": tool.capability,
        "status": tool.status,
        "quality_score": tool.quality_score,
        "historical_success_rate": tool.historical_success_rate,
        "latency_p50_seconds": tool.latency_p50_seconds,
        "quota_remaining": tool.quota_remaining,
        "is_active": tool.is_active,
    }
