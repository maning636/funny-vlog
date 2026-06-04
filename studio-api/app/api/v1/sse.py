from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from app.services.sse_publisher import sse_publisher
import asyncio

router = APIRouter(tags=["sse"])


async def event_stream(project_id: int, heartbeat_interval: int = 30):
    """SSE stream with heartbeat and structured events."""
    try:
        # Send initial connection event
        yield f"event: connected\ndata: {project_id}\n\n"
        async for message in sse_publisher.subscribe(project_id):
            yield message
    except asyncio.CancelledError:
        pass


@router.get("/sse/projects/{project_id}")
async def sse_endpoint(project_id: int, request: Request):
    return StreamingResponse(
        event_stream(project_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
