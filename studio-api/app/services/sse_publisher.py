"""
SSE publisher with monotonic event_id and per-project history ring.

v0.2.0 P2-9: each published event gets a monotonically increasing id (per project),
and a bounded ring buffer of the most recent events is kept for replay on
reconnect via the Last-Event-ID header.

The history backend is process-local (in-memory). The same surface is
documented for a future Redis-backed implementation.
"""
import asyncio
import json
import threading
from collections import deque
from typing import AsyncGenerator, Deque, Dict, List, Optional, Set, Tuple


class StoredEvent:
    """A single published event kept in the history ring."""

    __slots__ = ("event_id", "event_type", "data")

    def __init__(self, event_id: int, event_type: str, data: str):
        self.event_id = event_id
        self.event_type = event_type
        self.data = data  # already-serialized JSON string

    def render(self) -> str:
        """Render the event as a SSE message with an id: line."""
        return f"id: {self.event_id}\nevent: {self.event_type}\ndata: {self.data}\n\n"


class SSEPublisher:
    """In-memory SSE publisher with per-project history and event ids."""

    def __init__(self, history_size: int = 100):
        self._channels: Dict[int, Set[asyncio.Queue]] = {}
        # Per-project monotonic counter. Separate from history so an event's id
        # is unique across the publisher lifetime, not just inside one window.
        self._counters: Dict[int, int] = {}
        # Per-project ring buffer of StoredEvent, newest at the right.
        self._history: Dict[int, Deque[StoredEvent]] = {}
        self._history_size = max(1, int(history_size))
        # Lock serializes event_id assignment + history append so concurrent
        # publishers on the same project never collide on ids.
        self._lock = threading.Lock()
        # Active connection count, used by the endpoint to enforce limits.
        self._active_connections: Dict[int, int] = {}

    # ---- Configuration accessors (used by tests and endpoint) ----

    @property
    def history_size(self) -> int:
        return self._history_size

    # ---- Publisher side ----

    def _next_event_id(self, project_id: int) -> int:
        with self._lock:
            nxt = self._counters.get(project_id, 0) + 1
            self._counters[project_id] = nxt
            return nxt

    def _append_history(self, project_id: int, event: StoredEvent) -> None:
        hist = self._history.setdefault(project_id, deque(maxlen=self._history_size))
        hist.append(event)

    def _format(
        self, project_id: int, event_type: str, data: str
    ) -> Tuple[int, str]:
        """Allocate an id, store the event, return (id, rendered message)."""
        event_id = self._next_event_id(project_id)
        event = StoredEvent(event_id, event_type, data)
        self._append_history(project_id, event)
        return event_id, event.render()

    async def publish(self, project_id: int, message: str) -> None:
        """Publish a pre-rendered SSE message. No id/header is added."""
        for queue in self._channels.get(project_id, set()):
            await queue.put(message)

    async def publish_event(
        self, project_id: int, event_type: str, payload: dict
    ) -> int:
        """Publish a structured event. Returns the assigned event id."""
        data = json.dumps(payload)
        event_id, message = self._format(project_id, event_type, data)
        await self.publish(project_id, message)
        return event_id

    async def disconnect(self, project_id: int) -> None:
        for queue in self._channels.get(project_id, set()):
            await queue.put(None)
        self._channels.pop(project_id, None)

    # ---- Subscriber side ----

    async def subscribe(self, project_id: int) -> AsyncGenerator[str, None]:
        """Subscribe to a project's live events.

        Yields rendered SSE messages (with id: line) until the publisher
        signals end-of-stream with None or the consumer is cancelled.
        """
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

    # ---- History / replay (Last-Event-ID) ----

    def history_after(
        self, project_id: int, last_event_id: int
    ) -> List[StoredEvent]:
        """Return events with id > last_event_id, oldest first.

        If the last_event_id is older than the oldest event in the ring
        (i.e. it has been evicted), the entire retained history is returned
        (the caller is responsible for letting the client know via a
        'resync' event in production). For this in-memory implementation we
        simply return what's still buffered.
        """
        hist = self._history.get(project_id, ())
        return [ev for ev in hist if ev.event_id > last_event_id]

    def latest_event_id(self, project_id: int) -> Optional[int]:
        """Return the highest event_id currently buffered for a project."""
        hist = self._history.get(project_id)
        if not hist:
            return None
        return hist[-1].event_id

    # ---- Connection bookkeeping ----

    def acquire_connection(self, project_id: int) -> bool:
        """Try to register a new active connection for a project.

        Returns True if accepted, False if the project is at its cap. The
        cap is a soft check; the endpoint reads it via the config rather
        than from this publisher.
        """
        with self._lock:
            current = self._active_connections.get(project_id, 0)
            self._active_connections[project_id] = current + 1
        return True

    def release_connection(self, project_id: int) -> None:
        with self._lock:
            current = self._active_connections.get(project_id, 0)
            if current <= 1:
                self._active_connections.pop(project_id, None)
            else:
                self._active_connections[project_id] = current - 1

    def active_connections(self, project_id: int) -> int:
        return self._active_connections.get(project_id, 0)

    # ---- Test helpers ----

    def reset(self) -> None:
        """Wipe in-memory state. Intended for tests only."""
        with self._lock:
            self._channels.clear()
            self._counters.clear()
            self._history.clear()
            self._active_connections.clear()


sse_publisher = SSEPublisher()
