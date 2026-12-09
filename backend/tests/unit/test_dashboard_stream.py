"""The live stream logic without a server: messages, time limit, login check and release of the slot."""

import asyncio
import json
from datetime import datetime, timezone

from app.dashboard.models import AlertSummary, ApprovalSummary, IncidentSummary, Overview, RegistrySummary
from app.dashboard.stream import StreamLimiter, overview_stream, sse_message


def make_overview(version: str) -> Overview:
    return Overview(
        generated_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
        version=version,
        health="healthy",
        incidents=IncidentSummary(),
        alerts=AlertSummary(),
        approvals=ApprovalSummary(),
        registry=RegistrySummary(),
        recent_incidents=[],
    )


class World:
    """A fake clock: sleeping moves the time, so the tests need no real waiting."""

    def __init__(self) -> None:
        self.now = 0.0
        self.versions: list[object] = ["v1"]  # one entry is used per look; the last one stays; an Exception is raised
        self.looks = 0
        self.allowed = True
        self.disconnect_after_looks: int | None = None
        self.released = 0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds

    async def is_disconnected(self) -> bool:
        return self.disconnect_after_looks is not None and self.looks >= self.disconnect_after_looks

    async def load(self) -> Overview:
        entry = self.versions[min(self.looks, len(self.versions) - 1)]
        self.looks += 1
        if isinstance(entry, Exception):
            raise entry
        return make_overview(str(entry))

    async def still_allowed(self) -> bool:
        return self.allowed

    def release(self) -> None:
        self.released += 1


def run(world: World, poll: float = 1.0, max_seconds: float = 10.0, heartbeat: float = 3.0) -> list[str]:
    async def collect() -> list[str]:
        return [
            message
            async for message in overview_stream(
                is_disconnected=world.is_disconnected,
                load_overview=world.load,
                still_allowed=world.still_allowed,
                release=world.release,
                poll_seconds=poll,
                max_seconds=max_seconds,
                heartbeat_seconds=heartbeat,
                clock=world.clock,
                sleep=world.sleep,
            )
        ]

    return asyncio.run(collect())


def kinds(messages: list[str]) -> list[str]:
    out = []
    for message in messages:
        if message.startswith("retry:"):
            out.append("retry")
        elif message.startswith(":"):
            out.append("keepalive")
        else:
            out.append(next(line for line in message.splitlines() if line.startswith("event:")).removeprefix("event: "))
    return out


def test_the_first_message_is_the_overview_and_unchanged_data_is_not_sent_again() -> None:
    world = World()
    messages = run(world, max_seconds=2.5, heartbeat=100)
    assert kinds(messages) == ["retry", "overview", "bye"]
    assert "id: v1" in messages[1] and json.loads(messages[1].split("data: ", 1)[1])["version"] == "v1"
    assert json.loads(messages[-1].split("data: ", 1)[1]) == {"reason": "max_duration"}
    assert world.released == 1


def test_a_change_is_sent_and_a_quiet_stream_sends_keepalives() -> None:
    world = World()
    world.versions = ["v1", "v1", "v1", "v1", "v2"]
    assert kinds(run(world, max_seconds=5.5, heartbeat=3)) == ["retry", "overview", "keepalive", "overview", "bye"]


def test_an_error_is_told_once_and_the_stream_goes_on_when_the_data_comes_back() -> None:
    world = World()
    world.versions = ["v1", RuntimeError("db down"), RuntimeError("db down"), "v1"]
    result = kinds(run(world, max_seconds=4.5, heartbeat=100))
    assert result == ["retry", "overview", "error", "overview", "bye"]  # the same version is sent again after the outage


def test_the_stream_ends_when_the_user_may_no_longer_read() -> None:
    world = World()
    original = world.still_allowed

    async def revoked_after_two_looks() -> bool:
        world.allowed = world.looks < 2
        return await original()

    world.still_allowed = revoked_after_two_looks  # type: ignore[method-assign]
    messages = run(world, max_seconds=100)
    assert kinds(messages)[-1] == "bye" and json.loads(messages[-1].split("data: ", 1)[1]) == {"reason": "login"}
    assert world.looks == 2 and world.released == 1


def test_a_closed_connection_ends_the_stream_and_gives_the_slot_back() -> None:
    world = World()
    world.disconnect_after_looks = 2
    messages = run(world, max_seconds=100)
    assert kinds(messages) == ["retry", "overview"]
    assert world.released == 1


def test_the_slot_is_given_back_when_the_stream_is_cancelled() -> None:
    world = World()

    async def cancel_early() -> None:
        stream = overview_stream(
            is_disconnected=world.is_disconnected,
            load_overview=world.load,
            still_allowed=world.still_allowed,
            release=world.release,
            poll_seconds=1,
            max_seconds=100,
            heartbeat_seconds=3,
            clock=world.clock,
            sleep=world.sleep,
        )
        await stream.__anext__()
        await stream.aclose()

    asyncio.run(cancel_early())
    assert world.released == 1


def test_sse_messages_have_the_right_shape() -> None:
    assert sse_message("overview", '{"a": 1}', event_id="abc") == 'id: abc\nevent: overview\ndata: {"a": 1}\n\n'
    assert sse_message("x", "line one\nline two") == "event: x\ndata: line one\ndata: line two\n\n"


def test_the_limiter_counts_releases_and_forgets_old_leases() -> None:
    now = [0.0]
    limiter = StreamLimiter(2, lease_seconds=60, clock=lambda: now[0])
    first, second = limiter.acquire(), limiter.acquire()
    assert first is not None and second is not None and limiter.active == 2
    assert limiter.acquire() is None  # full
    limiter.release(first)
    limiter.release(first)  # twice is harmless
    assert limiter.active == 1
    assert limiter.acquire() is not None
    now[0] += 61  # leases that were never released run out
    assert limiter.active == 0 and limiter.acquire() is not None
