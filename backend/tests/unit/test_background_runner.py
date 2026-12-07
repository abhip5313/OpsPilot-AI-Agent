"""Tests for the background runner of the incident engine (Step 43)."""

import threading
import time

import pytest

from app.incidents.background import BackgroundRunner, InlineRunner


def test_inline_runner_runs_at_once_and_swallows_errors() -> None:
    calls: list[str] = []
    runner = InlineRunner()
    assert runner.submit(lambda: calls.append("a"), key="x") == "inline"

    def boom() -> None:
        raise RuntimeError("secret detail")

    assert runner.submit(boom) == "inline"  # does not raise
    assert calls == ["a"]


def test_jobs_run_in_other_threads() -> None:
    runner = BackgroundRunner(workers=2, max_pending=5)
    names: list[str] = []
    done = threading.Event()

    def job() -> None:
        names.append(threading.current_thread().name)
        done.set()

    assert runner.submit(job) == "queued"
    assert done.wait(5)
    assert runner.shutdown(5) is True
    assert names[0].startswith("opspilot-bg")


def test_a_failing_job_does_not_stop_the_next_one() -> None:
    runner = BackgroundRunner(workers=1, max_pending=5)
    seen: list[int] = []

    def boom() -> None:
        raise ValueError("bad")

    runner.submit(boom)
    runner.submit(lambda: seen.append(1))
    assert runner.wait_idle(5) is True
    assert seen == [1]
    runner.shutdown(5)


def test_a_full_waiting_room_runs_the_job_in_the_caller_and_never_drops_it() -> None:
    runner = BackgroundRunner(workers=1, max_pending=1)  # room for 1 running + 1 waiting
    release = threading.Event()
    started = threading.Event()
    ran: list[str] = []

    def blocker() -> None:
        started.set()
        release.wait(5)
        ran.append("blocker")

    assert runner.submit(blocker) == "queued"
    assert started.wait(5)
    assert runner.submit(lambda: ran.append("waiting")) == "queued"
    caller = threading.current_thread().name
    where: list[str] = []
    placement = runner.submit(lambda: where.append(threading.current_thread().name))
    assert placement == "inline"
    assert where == [caller]  # it ran here, at once
    release.set()
    assert runner.wait_idle(5) is True
    assert sorted(ran) == ["blocker", "waiting"]
    assert runner.stats()["inline_total"] == 1
    runner.shutdown(5)


def test_jobs_with_the_same_key_never_run_together_but_other_keys_do() -> None:
    runner = BackgroundRunner(workers=4, max_pending=20)
    lock = threading.Lock()
    running = {"same": 0, "max_same": 0}
    other_started = threading.Event()

    def same_key_job() -> None:
        with lock:
            running["same"] += 1
            running["max_same"] = max(running["max_same"], running["same"])
        time.sleep(0.05)
        with lock:
            running["same"] -= 1

    for _ in range(6):
        runner.submit(same_key_job, key="incident-1")
    runner.submit(other_started.set, key="incident-2")
    assert other_started.wait(5)  # a different key is not held back by the busy key
    assert runner.wait_idle(10) is True
    assert running["max_same"] == 1
    runner.shutdown(5)


def test_keyed_locks_are_forgotten() -> None:
    runner = BackgroundRunner(workers=2, max_pending=20)
    for number in range(30):
        runner.submit(lambda: None, key=f"incident-{number}")
    assert runner.wait_idle(5) is True
    assert runner._keys.size() == 0  # noqa: SLF001 - the table must not grow without limit
    runner.shutdown(5)


def test_shutdown_waits_for_running_jobs_then_jobs_run_inline() -> None:
    runner = BackgroundRunner(workers=1, max_pending=5)
    finished: list[str] = []
    runner.submit(lambda: (time.sleep(0.2), finished.append("slow")))
    assert runner.shutdown(5) is True
    assert finished == ["slow"]
    assert runner.submit(lambda: finished.append("late")) == "inline"
    assert finished == ["slow", "late"]


def test_shutdown_reports_jobs_that_did_not_finish() -> None:
    runner = BackgroundRunner(workers=1, max_pending=5)
    release = threading.Event()
    runner.submit(lambda: release.wait(5))
    assert runner.shutdown(0.1) is False
    release.set()


@pytest.mark.parametrize("workers,pending", [(0, 5), (65, 5), (1, 0), (1, 10_001)])
def test_invalid_sizes_are_refused(workers: int, pending: int) -> None:
    with pytest.raises(ValueError):
        BackgroundRunner(workers=workers, max_pending=pending)
