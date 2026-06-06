"""
SSE endpoint with Last-Event-ID replay, periodic heartbeat, and connection
management (graceful close, max-connection cap, optional idle timeout).

v0.2.0 P2-9.
"""
from __future__ import annotations

import asyncio
from typing import AsyncGenerator, Optional

from fastapi import APIRouter, Header, HTTPException, Request

from app.core.config import get_settings
from app.services.sse_publisher import sse_publisher

router = APIRouter(tags=["sse"])


# --- Sentinel event sent after a Last-Event-ID replay so the client knows
#     how many events it just received. ---
def _replay_marker(project_id: int, count: int) -> str:
    return f"event: replay_done\ndata: {{\"count\": {count}}}\n\n"


def _connected_event(project_id: int) -> str:
    return f"event: connected\ndata: {project_id}\n\n"


def _heartbeat_comment() -> str:
    # SSE comments (line starting with ':') are ignored by EventSource but
    # keep the connection alive and let clients / proxies detect liveness.
    return ":heartbeat\n\n"


def _parse_last_event_id(header_value: Optional[str]) -> int:
    if header_value is None:
        return 0
    raw = header_value.strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError:
        # Non-numeric headers are treated as "no replay" rather than 400.
        return 0
    return max(0, value)


async def event_stream(
    project_id: int,
    last_event_id: int,
    heartbeat_interval: int,
    idle_timeout: int,
) -> AsyncGenerator[str, None]:
    """Yield SSE messages: replay missed events, then live stream + heartbeats.

    The stream ends when:
      * the client disconnects (generator is cancelled) — graceful close,
      * the server-side publisher is torn down (sentinel None is published),
      * an idle timeout elapses without any live event being sent.
    """
    # 1) Replay missed events from history.
    missed = sse_publisher.history_after(project_id, last_event_id)
    if missed:
        for ev in missed:
            yield ev.render()
        yield _replay_marker(project_id, len(missed))

    # 2) Subscribe to live events with optional heartbeat + idle timeout.
    queue: asyncio.Queue = asyncio.Queue()
    sse_publisher._channels.setdefault(project_id, set()).add(queue)
    try:
        yield _connected_event(project_id)

        while True:
            # Build the wait task for the next live event, and a parallel
            # timer for the heartbeat. asyncio.wait returns when EITHER
            # fires; we then decide what to do.
            get_task: asyncio.Future = asyncio.ensure_future(queue.get())
            if heartbeat_interval > 0:
                heartbeat_task: Optional[asyncio.Future] = (
                    asyncio.ensure_future(asyncio.sleep(heartbeat_interval))
                )
            else:
                heartbeat_task = None
            timeout_task: Optional[asyncio.Future] = (
                asyncio.ensure_future(asyncio.sleep(idle_timeout))
                if idle_timeout and idle_timeout > 0
                else None
            )

            try:
                done, pending = await asyncio.wait(
                    {get_task, heartbeat_task, timeout_task} - {None},
                    return_when=asyncio.FIRST_COMPLETED,
                )
            except asyncio.CancelledError:
                get_task.cancel()
                if heartbeat_task:
                    heartbeat_task.cancel()
                if timeout_task:
                    timeout_task.cancel()
                raise

            for t in pending:
                t.cancel()

            if get_task in done:
                message = get_task.result()
                if message is None:
                    # Publisher signalled end-of-stream.
                    return
                yield message
                # Any real event resets the idle timer for the next iteration.
                continue

            if timeout_task is not None and timeout_task in done:
                # No activity for idle_timeout seconds — close gracefully.
                return

            if heartbeat_task is not None and heartbeat_task in done:
                yield _heartbeat_comment()
                # Loop again so the next heartbeat / event resets naturally.
                continue
    finally:
        sse_publisher._channels.get(project_id, set()).discard(queue)


@router.get("/sse/projects/{project_id}")
async def sse_endpoint(
    project_id: int,
    request: Request,
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
):
    """SSE stream for a project.

    Headers:
      * ``Last-Event-ID`` — optional. If set to a numeric id, the server
        replays every event with a strictly greater id that is still
        buffered, then resumes the live stream.

    Connection rules:
      * The server enforces a per-project cap
        (``settings.SSE_MAX_CONNECTIONS``). Exceeding it returns 503.
      * If ``settings.SSE_TIMEOUT_SECONDS`` > 0, the server closes the
        stream after that many seconds with no live event.
      * A 30-second ``:heartbeat`` comment is emitted whenever the stream
        is otherwise idle.
    """
    settings = get_settings()
    max_conns = settings.SSE_MAX_CONNECTIONS
    if max_conns and sse_publisher.active_connections(project_id) >= max_conns:
        raise HTTPException(
            status_code=503,
            detail=f"Max SSE connections reached for project {project_id}",
        )

    last_id = _parse_last_event_id(last_event_id)
    sse_publisher.acquire_connection(project_id)
    try:
        gen = event_stream(
            project_id=project_id,
            last_event_id=last_id,
            heartbeat_interval=settings.SSE_HEARTBEAT_INTERVAL,
            idle_timeout=settings.SSE_TIMEOUT_SECONDS,
        )
        return _wrap_with_release(
            gen, project_id, media_type="text/event-stream"
        )
    except Exception:
        sse_publisher.release_connection(project_id)
        raise


def _wrap_with_release(gen, project_id: int, media_type: str):
    """Build a StreamingResponse that releases the connection slot on close.

    FastAPI's StreamingResponse runs the generator in a background task and
    closes it on disconnect. We piggyback on that to release the
    connection-count slot whether the client disconnects, the server
    cancels us, or the generator ends naturally.
    """

    from fastapi.responses import StreamingResponse

    async def wrapped():
        try:
            async for chunk in gen:
                yield chunk
        finally:
            sse_publisher.release_connection(project_id)

    return StreamingResponse(
        wrapped(),
        media_type=media_type,
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
