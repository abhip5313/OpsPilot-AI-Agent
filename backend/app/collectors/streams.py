"""Helpers shared by the event collectors."""

import queue
import threading
from collections.abc import Callable, Iterable, Iterator
from typing import Any, TypeVar

T = TypeVar("T")


def stream_with_heartbeat(source: Callable[[], Iterable[T]], heartbeat_seconds: float = 1.0) -> Iterator[T | None]:
    """Run a blocking iterable in a background thread and yield its items.

    While the source is silent this yields None every heartbeat_seconds, so the
    caller can notice a shutdown request (Ctrl+C) even when no events arrive.
    An error raised by the source is re-raised in the caller.
    """
    items: queue.Queue[Any] = queue.Queue(maxsize=1000)
    end_marker = object()

    def pump() -> None:
        try:
            for item in source():
                items.put(item)
        except Exception as exc:  # noqa: BLE001 - handed to the consumer, which reconnects
            items.put(exc)
        else:
            items.put(end_marker)

    threading.Thread(target=pump, name="collector-stream", daemon=True).start()
    while True:
        try:
            item = items.get(timeout=heartbeat_seconds)
        except queue.Empty:
            yield None
            continue
        if item is end_marker:
            return
        if isinstance(item, Exception):
            raise item
        yield item