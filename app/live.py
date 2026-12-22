"""Pushes "something changed" to open browser tabs. One process, so no broker needed."""

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator

_listeners: dict[str, set[asyncio.Queue]] = defaultdict(set)


def publish(topic: str, kind: str, **data) -> None:
    for queue in _listeners.get(topic, ()):
        if queue.qsize() < 100:  # a stalled tab will refetch when it wakes up
            queue.put_nowait({"kind": kind, **data})


async def stream(topic: str) -> AsyncIterator[str]:
    """Server-sent events for one topic: a conversation id, or "console"."""
    queue: asyncio.Queue = asyncio.Queue()
    _listeners[topic].add(queue)
    try:
        yield ": connected\n\n"
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20)
                yield f"data: {json.dumps(event)}\n\n"
            except TimeoutError:
                yield ": still here\n\n"
    finally:
        _listeners[topic].discard(queue)
        if not _listeners[topic]:
            del _listeners[topic]
