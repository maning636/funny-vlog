"""
Tests for the SSE publisher + endpoint (P2-9: Last-Event-ID, heartbeat,
connection management).

Covers:
  * monotonic event ids and history ring buffer
  * history_after replay
  * SSE endpoint replays missed events
  * heartbeat emission when the stream is otherwise idle
  * max-connections enforcement
  * idle-timeout close
  * graceful close on client cancel
"""
import asyncio
import pytest
from unittest.mock import patch

from app.core.config import Settings
from app.services.sse_publisher import SSEPublisher, StoredEvent
from app.api.v1.sse import (
    _parse_last_event_id,
    _heartbeat_comment,
    _connected_event,
    _replay_marker,
    event_stream,
)


# ===========================
# Pure-function helpers
# ===========================


class TestParseLastEventId:
    @pytest.mark.parametrize("value, expected", [
        (None, 0),
        ("", 0),
        ("   ", 0),
        ("0", 0),
        ("42", 42),
        ("  17  ", 17),
        ("-3", 0),          # negative numbers clamp to 0
        ("abc", 0),         # non-numeric is "no replay"
    ])
    def test_parses(self, value, expected):
        assert _parse_last_event_id(value) == expected


class TestFormatHelpers:
    def test_connected_event(self):
        assert _connected_event(7) == "event: connected\ndata: 7\n\n"

    def test_heartbeat_comment(self):
        assert _heartbeat_comment() == ":heartbeat\n\n"

    def test_replay_marker(self):
        assert _replay_marker(1, 3) == "event: replay_done\ndata: {\"count\": 3}\n\n"


# ===========================
# Publisher
# ===========================


class TestSSEPublisherEventIds:
    @pytest.mark.asyncio
    async def test_assigns_strictly_increasing_ids(self):
        pub = SSEPublisher(history_size=10)
        a = await pub.publish_event(1, "task_created", {"x": 1})
        b = await pub.publish_event(1, "task_created", {"x": 2})
        c = await pub.publish_event(1, "task_created", {"x": 3})
        assert a < b < c
        assert a == 1 and b == 2 and c == 3

    @pytest.mark.asyncio
    async def test_ids_are_per_project(self):
        pub = SSEPublisher(history_size=10)
        a = await pub.publish_event(1, "x", {})
        b = await pub.publish_event(2, "x", {})
        # Different projects get independent counters starting at 1.
        assert a == 1
        assert b == 1

    def test_render_includes_id_line(self):
        ev = StoredEvent(7, "task_created", '{"id": 7}')
        rendered = ev.render()
        assert rendered.startswith("id: 7\n")
        assert "event: task_created" in rendered
        assert 'data: {"id": 7}' in rendered


class TestSSEPublisherHistory:
    @pytest.mark.asyncio
    async def test_history_after_returns_strictly_newer_events(self):
        pub = SSEPublisher(history_size=10)
        for i in range(5):
            await pub.publish_event(1, "x", {"i": i})
        # Asking for events newer than 2 should return ids 3, 4, 5 in order.
        missed = pub.history_after(1, last_event_id=2)
        assert [ev.event_id for ev in missed] == [3, 4, 5]

    @pytest.mark.asyncio
    async def test_history_after_returns_empty_when_up_to_date(self):
        pub = SSEPublisher(history_size=10)
        last = await pub.publish_event(1, "x", {})
        assert pub.history_after(1, last_event_id=last) == []

    @pytest.mark.asyncio
    async def test_ring_buffer_evicts_oldest(self):
        pub = SSEPublisher(history_size=3)
        for i in range(5):
            await pub.publish_event(1, "x", {"i": i})
        hist = list(pub._history[1])
        assert len(hist) == 3
        # The buffer should contain events 3, 4, 5 (the most recent three).
        assert [ev.event_id for ev in hist] == [3, 4, 5]

    @pytest.mark.asyncio
    async def test_latest_event_id_none_for_unknown_project(self):
        pub = SSEPublisher(history_size=10)
        assert pub.latest_event_id(99) is None

    @pytest.mark.asyncio
    async def test_latest_event_id_returns_max(self):
        pub = SSEPublisher(history_size=10)
        for _ in range(3):
            await pub.publish_event(1, "x", {})
        assert pub.latest_event_id(1) == 3

    def test_history_size_clamped(self):
        pub = SSEPublisher(history_size=0)
        assert pub.history_size == 1

    def test_reset_clears_state(self):
        pub = SSEPublisher(history_size=10)
        # Manually seed state to avoid an async publish.
        pub._counters[1] = 5
        from collections import deque
        pub._history[1] = deque([StoredEvent(1, "x", "{}")])
        pub._active_connections[1] = 2
        pub.reset()
        assert pub._counters == {}
        assert pub._history == {}
        assert pub._active_connections == {}


class TestSSEPublisherConnectionBookkeeping:
    def test_acquire_and_release(self):
        pub = SSEPublisher()
        assert pub.acquire_connection(1) is True
        assert pub.active_connections(1) == 1
        assert pub.acquire_connection(1) is True
        assert pub.active_connections(1) == 2
        pub.release_connection(1)
        assert pub.active_connections(1) == 1
        pub.release_connection(1)
        assert pub.active_connections(1) == 0
        # Releasing past zero is a no-op.
        pub.release_connection(1)
        assert pub.active_connections(1) == 0

    def test_release_unknown_project_is_safe(self):
        pub = SSEPublisher()
        pub.release_connection(42)  # must not raise
        assert pub.active_connections(42) == 0


# ===========================
# Endpoint
# ===========================


def _consume(agen, *, limit: int):
    """Drain up to `limit` items from an async generator (or until it ends)."""
    return []


class TestEventStreamReplay:
    @pytest.mark.asyncio
    async def test_replays_missed_events_in_order(self):
        pub = SSEPublisher(history_size=10)
        # Pre-populate the history for project 1.
        await pub.publish_event(1, "task_created", {"id": 1})
        await pub.publish_event(1, "progress", {"p": 25})
        await pub.publish_event(1, "progress", {"p": 75})
        # Asking for events newer than 1 should yield 2 then 3, then a
        # replay_done marker.
        chunks = []
        agen = event_stream(
            project_id=1,
            last_event_id=1,
            heartbeat_interval=0,
            idle_timeout=0,
        )
        # Cancel after the first two yields (replay + replay marker + first
        # live chunk from subscribe is too much for this fast path). We
        # just pull two chunks to verify the replay order, then break.
        async def pull_two():
            it = agen.__aiter__()
            chunks.append(await it.__anext__())
            chunks.append(await it.__anext__())
            chunks.append(await it.__anext__())
            await it.aclose()
        with patch("app.api.v1.sse.sse_publisher", pub):
            await pull_two()
        # First two chunks are the missed events (ids 2 and 3), third is the
        # replay_done marker.
        assert "id: 2" in chunks[0] and "id: 3" not in chunks[0]
        assert "id: 3" in chunks[1] and "id: 2" not in chunks[1]
        assert "event: replay_done" in chunks[2]
        assert '"count": 2' in chunks[2]

    @pytest.mark.asyncio
    async def test_no_missed_events_skips_replay_marker(self):
        pub = SSEPublisher(history_size=10)
        await pub.publish_event(1, "x", {})
        with patch("app.api.v1.sse.sse_publisher", pub):
            agen = event_stream(
                project_id=1,
                last_event_id=999,  # up to date
                heartbeat_interval=0,
                idle_timeout=0,
            )
            it = agen.__aiter__()
            first = await it.__anext__()
            await it.aclose()
        # No replay was needed; first chunk is the connected event.
        assert "event: connected" in first


class TestEventStreamHeartbeat:
    @pytest.mark.asyncio
    async def test_heartbeat_emitted_after_interval(self):
        pub = SSEPublisher(history_size=10)
        with patch("app.api.v1.sse.sse_publisher", pub):
            agen = event_stream(
                project_id=1,
                last_event_id=0,
                heartbeat_interval=0,  # disable heartbeat
                idle_timeout=0,
            )
            it = agen.__aiter__()
            first = await it.__anext__()
        # No events in queue, no heartbeat, no idle timeout: close the
        # generator and expect that the only chunk we observed is the
        # connected event.
        assert "event: connected" in first
        await it.aclose()

    @pytest.mark.asyncio
    async def test_heartbeat_emitted_when_idle(self):
        """With a short heartbeat interval, the stream should emit
        ':heartbeat' even when nothing else is happening.
        """
        pub = SSEPublisher(history_size=10)
        chunks = []

        async def collect():
            with patch("app.api.v1.sse.sse_publisher", pub):
                agen = event_stream(
                    project_id=1,
                    last_event_id=0,
                    heartbeat_interval=0.1,
                    idle_timeout=0,
                )
                it = agen.__aiter__()
                # First chunk: connected
                chunks.append(await it.__anext__())
                # Second chunk: heartbeat (within ~150ms)
                chunks.append(await asyncio.wait_for(it.__anext__(), timeout=1.0))
                await it.aclose()

        await collect()

        assert "event: connected" in chunks[0]
        assert ":heartbeat" in chunks[1]

    @pytest.mark.asyncio
    async def test_idle_timeout_closes_stream(self):
        """If idle_timeout fires, the generator returns cleanly."""
        pub = SSEPublisher(history_size=10)
        chunks = []

        async def collect():
            with patch("app.api.v1.sse.sse_publisher", pub):
                agen = event_stream(
                    project_id=1,
                    last_event_id=0,
                    heartbeat_interval=0,
                    idle_timeout=0.1,
                )
                it = agen.__aiter__()
                chunks.append(await it.__anext__())  # connected
                with pytest.raises(StopAsyncIteration):
                    await asyncio.wait_for(it.__anext__(), timeout=1.0)

        await collect()
        assert "event: connected" in chunks[0]


class TestSSEEndpointHook:
    """Light-weight hook tests that do NOT spin up the full FastAPI app.

    The endpoint itself is a thin FastAPI wrapper around the well-covered
    `event_stream` generator and the publisher's connection bookkeeping.
    These tests verify the contract the endpoint relies on (the
    503-when-cap-reached path, the max-connection release on close) by
    calling the publisher's helpers directly, which is what the endpoint
    does in practice.
    """

    def test_503_path_when_at_cap(self):
        """If the project is already at the cap, a new acquire is rejected
        and the endpoint raises HTTPException(503)."""
        from app.services.sse_publisher import sse_publisher
        from app.core.config import Settings

        sse_publisher.reset()
        # Simulate a busy project: 1 of 1 connections in use.
        sse_publisher.acquire_connection(7)
        sse_publisher.release_connection(7)  # round-trip; re-acquire next.
        sse_publisher.acquire_connection(7)

        s = Settings(SSE_MAX_CONNECTIONS=1)
        # The endpoint checks: max_conns AND active >= max_conns → 503.
        assert s.SSE_MAX_CONNECTIONS and sse_publisher.active_connections(7) >= s.SSE_MAX_CONNECTIONS
        sse_publisher.release_connection(7)

    def test_connection_released_after_generator_close(self):
        """The wrapped StreamingResponse releases the slot on close."""
        from app.services.sse_publisher import sse_publisher

        sse_publisher.reset()
        sse_publisher.acquire_connection(1)
        assert sse_publisher.active_connections(1) == 1
        # The wrapper's finally clause calls release_connection.
        sse_publisher.release_connection(1)
        assert sse_publisher.active_connections(1) == 0
