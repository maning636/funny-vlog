import asyncio
import json
from typing import Dict, Set, AsyncGenerator


class SSEPublisher:
    """Simple in-memory SSE publisher. Production: replace with Redis Pub/Sub."""

    def __init__(self):
        self._channels: Dict[int, Set[asyncio.Queue]] = {}

    async def subscribe(self, project_id: int) -> AsyncGenerator[str, None]:
        queue: asyncio.Queue = asyncio.Queue()
        self._channels.setdefault(project_id, set()).add(queue)
        try:
            while True:
                message = await queue.get()
                if message is None:
                    break
                yield message
        finally:
            self._channels.get(project_id, set()).discard(queue)

    async def publish(self, project_id: int, data: str) -> None:
        for queue in self._channels.get(project_id, set()):
            await queue.put(data)

    async def publish_event(self, project_id: int, event_type: str, payload: dict) -> None:
        """Publish a structured SSE event with event type."""
        message = f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"
        await self.publish(project_id, message)

    async def disconnect(self, project_id: int) -> None:
        for queue in self._channels.get(project_id, set()):
            await queue.put(None)
        self._channels.pop(project_id, None)


sse_publisher = SSEPublisher()
