"""Unit tests for the shared collector stream helper."""

import threading
from collections.abc import Iterator

import pytest

from app.collectors.streams import stream_with_heartbeat


def test_yields_all_items_then_ends() -> None:
    assert list(stream_with_heartbeat(lambda: [1, 2, 3])) == [1, 2, 3]


def test_source_error_is_raised_in_the_caller() -> None:
    def failing() -> Iterator[int]:
        yield 1
        raise ConnectionError("boom")

    stream = stream_with_heartbeat(failing)
    assert next(stream) == 1
    with pytest.raises(ConnectionError):
        next(stream)


def test_heartbeats_are_sent_while_the_source_is_silent() -> None:
    release = threading.Event()

    def slow() -> Iterator[str]:
        release.wait(5)
        yield "late"

    stream = stream_with_heartbeat(slow, heartbeat_seconds=0.05)
    assert next(stream) is None  # nothing arrived yet, but the caller got control back
    release.set()
    result = next(stream)
    while result is None:
        result = next(stream)
    assert result == "late"