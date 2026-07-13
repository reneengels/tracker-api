"""
File: test_event_bus.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import asyncio

import pytest

from app.services.event_bus import InMemoryEventBus


@pytest.mark.unit
class TestInMemoryEventBus:
    """Pure pub/sub mechanics — no DB, no Postgres."""

    async def test_a_subscriber_receives_a_published_event(self) -> None:
        """A single subscriber gets exactly what was published."""
        bus = InMemoryEventBus()
        queue = bus.subscribe()

        await bus.publish(None, {"event": "status_transition", "task_id": "t1"})

        event = queue.get_nowait()
        assert event == {"event": "status_transition", "task_id": "t1"}

    async def test_multiple_subscribers_all_receive_the_event(self) -> None:
        """Every subscriber gets its own copy of the same event."""
        bus = InMemoryEventBus()
        queue_a = bus.subscribe()
        queue_b = bus.subscribe()

        await bus.publish(None, {"event": "comment_created"})

        assert queue_a.get_nowait() == {"event": "comment_created"}
        assert queue_b.get_nowait() == {"event": "comment_created"}

    async def test_unsubscribed_queue_receives_nothing(self) -> None:
        """Unsubscribing stops further delivery to that queue."""
        bus = InMemoryEventBus()
        queue = bus.subscribe()
        bus.unsubscribe(queue)

        await bus.publish(None, {"event": "status_transition"})

        with pytest.raises(asyncio.QueueEmpty):
            queue.get_nowait()

    async def test_unsubscribe_is_idempotent(self) -> None:
        """Unsubscribing twice doesn't raise."""
        bus = InMemoryEventBus()
        queue = bus.subscribe()
        bus.unsubscribe(queue)

        bus.unsubscribe(queue)  # must not raise

    async def test_publish_with_no_subscribers_is_a_no_op(self) -> None:
        """Publishing with nobody subscribed doesn't raise."""
        bus = InMemoryEventBus()

        await bus.publish(
            None, {"event": "status_transition"}
        )  # must not raise
