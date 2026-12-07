"""Tests for the rollout verifier: verdicts, waiting, and resolving the incident (fake read-only cluster, real SQLite files)."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from app.audit.store import SqlAuditStore
from app.core.exceptions import KubernetesUnavailableError
from app.incidents.models import IncidentCreate, IncidentStatus, IncidentUpdate
from app.incidents.store import SqlIncidentStore
from app.integrations.cluster_readers import ClusterReaders
from app.registry.models import ClusterCreate
from app.registry.store import SqlRegistryStore
from app.remediation.models import NewExecution
from app.remediation.store import SqlExecutionStore
from app.verification.models import VerificationRequest
from app.verification.service import RolloutVerifier
from app.verification.store import SqlVerificationStore
from tests.unit.verification_fakes import BEFORE, HEALTHY, RESTART, FakeReader, deployment, pod

NOW = datetime(2026, 12, 6, 10, 5, tzinfo=timezone.utc)
MISSING = "00000000-0000-0000-0000-000000000000"
CRASHING = (
    deployment(ready=1, unavailable=1),
    [pod(status="CrashLoopBackOff", ready=False, reason="CrashLoopBackOff", restarts=2), pod("demo-api-5d8f7c9b6d-fghij")],
)
STARTING = (
    deployment(ready=1, updated=1, unavailable=1),
    [pod(status="ContainerCreating", ready=False), pod("demo-api-6c7d8e9f0a-zzzzz", created=BEFORE)],
)


class Env:
    def __init__(self, tmp_path: Path, snapshots: list, error: Exception | None = None, **options: Any) -> None:
        shared = f"sqlite:///{(tmp_path / 'ops.db').as_posix()}"
        self.registry = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
        self.registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        self.incidents = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
        self.executions = SqlExecutionStore(shared)
        self.verifications = SqlVerificationStore(shared)
        self.audit = SqlAuditStore(shared)
        self.reader = FakeReader(snapshots, error)
        self.sleeps: list[float] = []
        readers = ClusterReaders(self.registry, self.reader, {}, lambda path: self.reader)  # type: ignore[arg-type]
        options.setdefault("max_wait_seconds", 120)
        options.setdefault("poll_seconds", 5)
        self.verifier = RolloutVerifier(
            self.executions, self.verifications, readers, self.incidents, sleep=self.sleeps.append, **options
        )
        self.incident_id = self.incidents.create(
            IncidentCreate(title="Container crash loop", application_id="demo-api", environment="staging", namespace="demo")
        ).id

    def execution(self, **overrides: Any) -> str:
        fields: dict[str, Any] = {
            "mode": "execute",
            "status": "succeeded",
            "message": "The rollout restart was started.",
            "approval_id": str(uuid.uuid4()),
            "incident_id": self.incident_id,
            "application_id": "demo-api",
            "cluster_id": "kind-local",
            "namespace": "demo",
            "action_type": "rollout_restart",
            "deployment": "demo-api",
            "executed_by": "alice",
            "restarted_at": RESTART,
            "started_at": NOW,
            "finished_at": NOW,
        }
        fields.update(overrides)
        return self.executions.record(NewExecution(**fields)).id

    def close(self) -> None:
        for store in (self.registry, self.incidents, self.executions, self.verifications, self.audit):
            store.close()


@pytest.fixture
def make_env(tmp_path: Path) -> Iterator[Any]:
    opened: list[Env] = []

    def build(snapshots: list, error: Exception | None = None, **options: Any) -> Env:
        env = Env(tmp_path, snapshots, error, **options)
        opened.append(env)
        return env

    yield build
    for env in opened:
        env.close()


def ask(wait: int = 0) -> VerificationRequest:
    return VerificationRequest(verified_by="alice", wait_seconds=wait)


def test_a_healthy_rollout_is_resolved_and_resolves_the_incident(make_env: Any) -> None:
    env = make_env([HEALTHY])
    result = env.verifier.verify(env.execution(), ask())
    assert result.kind == "ok" and result.verification is not None
    saved = result.verification
    assert (saved.verdict, saved.attempts, saved.incident_resolved, saved.verified_by) == ("resolved", 1, True, "alice")
    incident = env.incidents.get(env.incident_id)
    assert incident is not None and incident.status == "resolved" and incident.resolved_at is not None
    assert incident.resolution is not None and "Verified automatically" in incident.resolution
    assert env.audit.list_events(event="verification_resolved").total == 1
    assert env.sleeps == []


def test_a_written_resolution_is_never_replaced(make_env: Any) -> None:
    env = make_env([HEALTHY])
    env.incidents.update(env.incident_id, IncidentUpdate(resolution="Fixed the config map by hand"))
    result = env.verifier.verify(env.execution(), ask())
    assert result.verification is not None and result.verification.incident_resolved is True
    incident = env.incidents.get(env.incident_id)
    assert incident is not None and incident.status == "resolved" and incident.resolution == "Fixed the config map by hand"


def test_a_problem_after_the_restart_leaves_the_incident_open(make_env: Any) -> None:
    env = make_env([CRASHING])
    result = env.verifier.verify(env.execution(), ask(wait=30))
    assert result.verification is not None
    assert (result.verification.verdict, result.verification.incident_resolved) == ("not_resolved", False)
    assert result.verification.attempts == 1  # a final verdict stops the waiting
    incident = env.incidents.get(env.incident_id)
    assert incident is not None and incident.status == "open"


def test_it_waits_while_the_rollout_runs_and_stops_when_the_verdict_is_final(make_env: Any) -> None:
    env = make_env([STARTING, STARTING, HEALTHY])
    result = env.verifier.verify(env.execution(), ask(wait=20))
    assert result.verification is not None
    assert (result.verification.verdict, result.verification.attempts) == ("resolved", 3)
    assert env.sleeps == [5, 5]


def test_without_a_wish_to_wait_it_looks_once(make_env: Any) -> None:
    env = make_env([STARTING])
    result = env.verifier.verify(env.execution(), ask(wait=0))
    assert result.verification is not None
    assert (result.verification.verdict, result.verification.attempts) == ("pending", 1)
    assert result.verification.incident_resolved is False
    assert env.sleeps == [] and env.reader.looks == 1


def test_the_waiting_never_goes_beyond_the_server_limit(make_env: Any) -> None:
    env = make_env([STARTING], max_wait_seconds=10, poll_seconds=5)
    result = env.verifier.verify(env.execution(), ask(wait=600))
    assert result.verification is not None
    assert (result.verification.verdict, result.verification.attempts) == ("pending", 3)
    assert env.sleeps == [5, 5]


def test_an_unreadable_cluster_gives_unknown_and_changes_nothing(make_env: Any) -> None:
    env = make_env([HEALTHY], error=KubernetesUnavailableError("cluster is down"))
    result = env.verifier.verify(env.execution(), ask())
    assert result.verification is not None
    assert result.verification.verdict == "unknown" and "cannot be read" in result.verification.message
    incident = env.incidents.get(env.incident_id)
    assert incident is not None and incident.status == "open"


def test_a_cluster_that_is_not_registered_gives_unknown(make_env: Any) -> None:
    env = make_env([HEALTHY])
    result = env.verifier.verify(env.execution(cluster_id="ghost-cluster"), ask())
    assert result.verification is not None and result.verification.verdict == "unknown"


def test_a_missing_deployment_gives_unknown(make_env: Any) -> None:
    env = make_env([(None, [])])
    result = env.verifier.verify(env.execution(), ask())
    assert result.verification is not None and result.verification.verdict == "unknown"


def test_only_a_real_successful_execution_can_be_verified(make_env: Any) -> None:
    env = make_env([HEALTHY])
    for overrides in (
        {"mode": "dry_run", "status": "dry_run_ok", "restarted_at": None},
        {"status": "failed", "restarted_at": None},
        {"status": "refused", "restarted_at": None},
        {"restarted_at": None},
        {"restarted_at": "not a time"},
    ):
        result = env.verifier.verify(env.execution(**overrides), ask())
        assert result.kind == "refused" and result.verification is None
    assert result.code == "no_restart_time"
    assert env.reader.looks == 0
    assert env.verifications.list_verifications().total == 0


def test_an_unknown_execution_is_not_found(make_env: Any) -> None:
    env = make_env([HEALTHY])
    assert env.verifier.verify(MISSING, ask()).kind == "not_found"


def test_automatic_resolving_can_be_switched_off(make_env: Any) -> None:
    env = make_env([HEALTHY], auto_resolve=False)
    result = env.verifier.verify(env.execution(), ask())
    assert result.verification is not None
    assert (result.verification.verdict, result.verification.incident_resolved) == ("resolved", False)
    incident = env.incidents.get(env.incident_id)
    assert incident is not None and incident.status == "open"


def test_an_incident_that_is_already_resolved_stays_as_it_is(make_env: Any) -> None:
    env = make_env([HEALTHY])
    env.incidents.update(env.incident_id, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Closed by Bob"))
    result = env.verifier.verify(env.execution(), ask())
    assert result.verification is not None
    assert result.verification.incident_resolved is False and "already resolved" in result.verification.message
    incident = env.incidents.get(env.incident_id)
    assert incident is not None and incident.resolution == "Closed by Bob"


def test_the_same_execution_can_be_verified_again(make_env: Any) -> None:
    env = make_env([STARTING, HEALTHY])
    execution_id = env.execution()
    first = env.verifier.verify(execution_id, ask())
    second = env.verifier.verify(execution_id, ask())
    assert first.verification is not None and second.verification is not None
    assert (first.verification.verdict, second.verification.verdict) == ("pending", "resolved")
    assert env.verifications.list_verifications(execution_id=execution_id).total == 2