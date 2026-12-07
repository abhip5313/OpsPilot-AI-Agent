"""Tests for the controlled executor: every rule, the order of the steps and the single use (fake cluster, real SQLite files)."""

import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.approvals.models import Approval, NewApproval
from app.approvals.store import SqlApprovalStore
from app.audit.store import SqlAuditStore
from app.core.exceptions import KubernetesRequestError, KubernetesUnavailableError
from app.registry.models import ApplicationCreate, ApplicationUpdate, ClusterCreate
from app.registry.store import SqlRegistryStore
from app.remediation.cluster_writers import ClusterWriters
from app.remediation.executor import RemediationExecutor
from app.remediation.models import ExecutionRequest
from app.remediation.store import SqlExecutionStore
from tests.unit.remediation_fakes import STAMP, FakeWriter

INCIDENT = "11111111-1111-4111-8111-111111111111"
MISSING = "00000000-0000-0000-0000-000000000000"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.clock = FakeClock()
        shared = f"sqlite:///{(tmp_path / 'ops.db').as_posix()}"
        self.registry = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
        self.registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        self.registry.create_application(
            ApplicationCreate(id="demo-api", name="Demo API", environment="staging", cluster_id="kind-local", namespace="demo")
        )
        self.approvals = SqlApprovalStore(shared, ttl_seconds=3600, valid_seconds=1800, clock=self.clock)
        self.executions = SqlExecutionStore(shared)
        self.audit = SqlAuditStore(shared)
        self.writer = FakeWriter()

    def executor(self, writer: FakeWriter | None = None, **options: Any) -> RemediationExecutor:
        chosen = writer or self.writer
        kubeconfigs = options.pop("kubeconfigs", {"kind-local": "writer.yaml"})
        options.setdefault("enabled", True)
        return RemediationExecutor(
            self.approvals,
            self.registry,
            ClusterWriters(kubeconfigs, lambda path: chosen),
            self.executions,
            clock=self.clock,
            **options,
        )

    def pending(self, **overrides: Any) -> Approval:
        fields: dict[str, Any] = {
            "incident_id": INCIDENT,
            "application_id": "demo-api",
            "environment": "staging",
            "cluster_id": "kind-local",
            "namespace": "demo",
            "action_type": "rollout_restart",
            "deployment": "demo-api",
            "reason": "Restart after the config fix",
            "requested_by": "carol",
        }
        fields.update(overrides)
        return self.approvals.create(NewApproval(**fields)).approval

    def approved(self, **overrides: Any) -> Approval:
        created = self.pending(**overrides)
        outcome = self.approvals.decide(created.id, True, "alice", "OK")
        assert outcome.approval is not None
        return outcome.approval

    def close(self) -> None:
        for store in (self.registry, self.approvals, self.executions, self.audit):
            store.close()


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    opened = Env(tmp_path)
    yield opened
    opened.close()


def request(**overrides: Any) -> ExecutionRequest:
    fields: dict[str, Any] = {"executed_by": "alice", "confirm_deployment": "demo-api"}
    fields.update(overrides)
    return ExecutionRequest(**fields)


def test_a_dry_run_changes_nothing_and_spends_nothing(env: Env) -> None:
    approval = env.approved()
    result = env.executor().dry_run(approval.id, request())
    assert result.kind == "ok" and result.execution is not None
    assert (result.execution.status, result.execution.mode, result.execution.restarted_at) == ("dry_run_ok", "dry_run", None)
    assert result.execution.before is not None and result.execution.before["desired_replicas"] == 2
    assert env.writer.calls == [("demo", "demo-api", True)]
    read = env.approvals.get(approval.id)
    assert read is not None and read.status == "approved"
    assert env.audit.list_events(event="execution_dry_run_ok").total == 1


def test_an_approved_change_is_made_once_after_a_dry_run(env: Env) -> None:
    approval = env.approved()
    result = env.executor().execute(approval.id, request())
    assert result.kind == "ok" and result.execution is not None
    execution = result.execution
    assert (execution.status, execution.mode, execution.restarted_at, execution.executed_by) == ("succeeded", "execute", STAMP, "alice")
    assert env.writer.calls == [("demo", "demo-api", True), ("demo", "demo-api", False)]  # dry run FIRST
    read = env.approvals.get(approval.id)
    assert read is not None and read.status == "used"
    assert env.audit.list_events(event="execution_succeeded").total == 1
    assert env.audit.list_events(event="approval_used").total == 1

    again = env.executor().execute(approval.id, request())
    assert again.kind == "refused" and again.execution is not None and again.execution.code == "approval_used"
    assert env.writer.applied == 1


def test_the_executor_is_off_by_default(env: Env) -> None:
    approval = env.approved()
    result = env.executor(enabled=False).execute(approval.id, request())
    assert result.kind == "refused" and result.execution is not None and result.execution.code == "executor_disabled"
    assert env.writer.calls == [] and env.writer.reads == []
    read = env.approvals.get(approval.id)
    assert read is not None and read.status == "approved"


def test_the_deployment_name_must_be_typed_again(env: Env) -> None:
    approval = env.approved()
    result = env.executor().execute(approval.id, request(confirm_deployment="demo-web"))
    assert result.kind == "refused" and result.execution is not None and result.execution.code == "confirmation_mismatch"
    assert env.writer.calls == []


def test_an_approval_that_is_not_approved_is_refused(env: Env) -> None:
    executor = env.executor()
    pending = env.pending()
    assert _code(executor.execute(pending.id, request())) == "approval_pending"
    rejected = env.pending(deployment="demo-web")
    env.approvals.decide(rejected.id, False, "bob", "No")
    assert _code(executor.execute(rejected.id, request(confirm_deployment="demo-web"))) == "approval_rejected"
    old = env.approved(deployment="demo-worker")
    env.clock.advance(1801)
    assert _code(executor.execute(old.id, request(confirm_deployment="demo-worker"))) == "approval_expired"
    assert env.writer.calls == []


def test_an_unknown_approval_is_not_found(env: Env) -> None:
    result = env.executor().execute(MISSING, request())
    assert result.kind == "not_found" and result.execution is None


def test_protected_and_not_listed_namespaces_are_refused(env: Env) -> None:
    system = env.approved(namespace="kube-system")
    assert _code(env.executor().execute(system.id, request())) == "namespace_protected"
    assert _code(env.executor(allowed_namespaces=("kube-system",)).execute(system.id, request())) == "namespace_protected"
    other = env.approved(deployment="demo-web")
    assert _code(env.executor(allowed_namespaces=("prod",)).execute(other.id, request(confirm_deployment="demo-web"))) == "namespace_not_allowed"
    assert env.writer.calls == []


def test_an_application_that_changed_since_the_approval_is_refused(env: Env) -> None:
    moved = env.approved(cluster_id="other-cluster", deployment="demo-web")
    assert _code(env.executor().execute(moved.id, request(confirm_deployment="demo-web"))) == "application_changed"
    elsewhere = env.approved(namespace="prod", deployment="demo-worker")
    assert _code(env.executor().execute(elsewhere.id, request(confirm_deployment="demo-worker"))) == "application_changed"
    approval = env.approved()
    env.registry.update_application("demo-api", ApplicationUpdate(active=False))
    assert _code(env.executor().execute(approval.id, request())) == "application_changed"
    assert env.writer.calls == []


def test_the_same_deployment_is_not_restarted_again_within_the_cooldown(env: Env) -> None:
    executor = env.executor(cooldown_seconds=300)
    first = env.approved()
    assert executor.execute(first.id, request()).kind == "ok"
    second = env.approved()
    env.clock.advance(100)
    assert _code(executor.execute(second.id, request())) == "cooldown"
    read = env.approvals.get(second.id)
    assert read is not None and read.status == "approved"  # not spent
    env.clock.advance(250)
    assert executor.execute(second.id, request()).kind == "ok"
    assert env.writer.applied == 2


def test_a_cluster_without_an_executor_kubeconfig_is_refused(env: Env) -> None:
    approval = env.approved()
    result = env.executor(kubeconfigs={}).execute(approval.id, request())
    assert _code(result) == "cluster_not_writable"
    read = env.approvals.get(approval.id)
    assert read is not None and read.status == "approved"


def test_a_missing_forbidden_or_paused_deployment_is_refused(env: Env) -> None:
    approval = env.approved()
    assert _code(env.executor(FakeWriter(missing=True)).execute(approval.id, request())) == "deployment_not_found"
    assert _code(env.executor(FakeWriter(forbidden=True)).execute(approval.id, request())) == "writer_forbidden"
    paused = FakeWriter(paused=True)
    assert _code(env.executor(paused).execute(approval.id, request())) == "deployment_paused"
    assert paused.calls == []
    read = env.approvals.get(approval.id)
    assert read is not None and read.status == "approved"


def test_a_failed_dry_run_does_not_spend_the_approval(env: Env) -> None:
    approval = env.approved()
    broken = FakeWriter(dry_run_error=KubernetesRequestError("Kubernetes rejected the request for deployment demo-api"))
    result = env.executor(broken).execute(approval.id, request())
    assert result.kind == "failed" and result.execution is not None
    assert (result.execution.status, result.execution.code) == ("dry_run_failed", "dry_run_failed")
    assert broken.applied == 0
    read = env.approvals.get(approval.id)
    assert read is not None and read.status == "approved"
    assert env.executor().execute(approval.id, request()).kind == "ok"  # it can be tried again


def test_a_failed_change_spends_the_approval(env: Env) -> None:
    approval = env.approved()
    broken = FakeWriter(apply_error=KubernetesUnavailableError("Kubernetes API error 500"))
    result = env.executor(broken).execute(approval.id, request())
    assert result.kind == "failed" and result.execution is not None
    assert (result.execution.status, result.execution.code) == ("failed", "apply_failed")
    assert broken.calls == [("demo", "demo-api", True), ("demo", "demo-api", False)]
    read = env.approvals.get(approval.id)
    assert read is not None and read.status == "used"
    assert _code(env.executor().execute(approval.id, request())) == "approval_used"
    assert env.audit.list_events(event="execution_failed").total == 1


def test_two_people_executing_at_the_same_moment_make_one_change(env: Env) -> None:
    approval = env.approved()
    executor = env.executor()
    results: list[str] = []
    barrier = threading.Barrier(2)

    def run() -> None:
        barrier.wait()
        results.append(executor.execute(approval.id, request()).kind)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["ok", "refused"]
    assert env.writer.applied == 1


def _code(result: Any) -> str | None:
    assert result.execution is not None
    return result.execution.code