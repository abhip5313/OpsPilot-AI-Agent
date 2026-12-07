"""Tests for the rules that decide whether a restart fixed the problem (pure functions)."""

from datetime import datetime, timezone

from app.verification.checks import evaluate, parse_time, pods_of_deployment
from tests.unit.verification_fakes import BEFORE, deployment, pod

RESTARTED = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)


def test_a_complete_rollout_with_healthy_new_pods_is_resolved() -> None:
    result = evaluate(deployment(), [pod("demo-api-5d8f7c9b6d-abcde"), pod("demo-api-5d8f7c9b6d-fghij")], RESTARTED)
    assert result.verdict == "resolved"
    assert result.ready_replicas == 2 and len(result.pods) == 2 and all(item.new for item in result.pods)


def test_a_problem_of_an_old_pod_is_ignored_when_the_rollout_is_complete() -> None:
    old = pod("demo-api-6c7d8e9f0a-zzzzz", created=BEFORE, status="CrashLoopBackOff", ready=False, reason="CrashLoopBackOff")
    result = evaluate(deployment(), [old, pod("demo-api-5d8f7c9b6d-abcde"), pod("demo-api-5d8f7c9b6d-fghij")], RESTARTED)
    assert result.verdict == "resolved"
    assert [item.new for item in result.pods] == [False, True, True]
    assert result.pods[0].problem is None


def test_a_new_pod_in_a_crash_loop_is_not_resolved() -> None:
    crashing = pod(status="CrashLoopBackOff", ready=False, reason="CrashLoopBackOff", restarts=2)
    result = evaluate(deployment(ready=1, unavailable=1), [crashing, pod("demo-api-5d8f7c9b6d-fghij")], RESTARTED)
    assert result.verdict == "not_resolved"
    assert "demo-api-5d8f7c9b6d-abcde" in result.message and "CrashLoopBackOff" in result.message


def test_a_new_pod_that_was_oom_killed_is_not_resolved() -> None:
    killed = pod(last="OOMKilled", restarts=1)
    result = evaluate(deployment(), [killed, pod("demo-api-5d8f7c9b6d-fghij")], RESTARTED)
    assert result.verdict == "not_resolved" and "OOMKilled" in result.message


def test_a_new_pod_that_restarted_is_not_resolved() -> None:
    flapping = pod(restarts=1)
    result = evaluate(deployment(), [flapping, pod("demo-api-5d8f7c9b6d-fghij")], RESTARTED)
    assert result.verdict == "not_resolved" and "restarted 1 time" in result.message


def test_an_unfinished_rollout_without_problems_is_pending() -> None:
    starting = pod("demo-api-5d8f7c9b6d-abcde", status="ContainerCreating", ready=False)
    old = pod("demo-api-6c7d8e9f0a-zzzzz", created=BEFORE)
    result = evaluate(deployment(ready=1, updated=1, unavailable=1), [old, starting], RESTARTED)
    assert result.verdict == "pending" and "1 of 2" in result.message


def test_a_missing_deployment_or_zero_replicas_cannot_be_judged() -> None:
    assert evaluate(None, [], RESTARTED).verdict == "unknown"
    scaled_down = evaluate(deployment(desired=0, ready=0, updated=0), [], RESTARTED)
    assert scaled_down.verdict == "unknown" and "scaled to 0" in scaled_down.message


def test_a_pod_created_a_few_seconds_before_the_restart_time_still_counts_as_new() -> None:
    # pod times have a precision of one second and the clocks may differ a little
    close = pod(created="2026-12-06T09:59:58+00:00", status="ImagePullBackOff", ready=False, reason="ImagePullBackOff")
    result = evaluate(deployment(ready=1, unavailable=1), [close, pod("demo-api-5d8f7c9b6d-fghij")], RESTARTED)
    assert result.verdict == "not_resolved"


def test_only_the_pods_of_the_deployment_are_looked_at() -> None:
    pods = [
        pod("demo-api-5d8f7c9b6d-abcde"),
        pod("demo-api-v2-5d8f7c9b6d-abcde"),  # another Deployment whose name starts the same
        pod("demo-web-5d8f7c9b6d-abcde"),
        pod("demo-api-5d8f7c9b6d-abcdef"),  # suffix too long
    ]
    assert [item.name for item in pods_of_deployment(pods, "demo-api")] == ["demo-api-5d8f7c9b6d-abcde"]


def test_parse_time_reads_iso_times_and_survives_garbage() -> None:
    assert parse_time("2026-12-06T10:00:00Z") == RESTARTED
    assert parse_time("2026-12-06T10:00:00+00:00") == RESTARTED
    assert parse_time("2026-12-06T10:00:00") == RESTARTED  # no time zone: UTC
    assert parse_time(None) is None and parse_time("") is None and parse_time("yesterday") is None