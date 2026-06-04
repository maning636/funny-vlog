from fastapi import APIRouter
from app.services.pipeline_loader import PipelineLoader
from typing import List, Dict, Any

router = APIRouter(prefix="/pipelines", tags=["pipelines"])
loader = PipelineLoader()


@router.get("/")
async def list_pipelines() -> List[str]:
    return loader.list_pipeline_names()


@router.get("/{pipeline_name}")
async def get_pipeline(pipeline_name: str) -> Dict[str, Any]:
    pipeline = loader.get_pipeline(pipeline_name)
    if not pipeline:
        return {"error": "Pipeline not found"}
    return pipeline


@router.get("/{pipeline_name}/stages")
async def get_pipeline_stages(pipeline_name: str) -> List[Dict[str, Any]]:
    stages = loader.get_stages(pipeline_name)
    return stages
