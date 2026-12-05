"""Unit tests for the diagnosis engine (fake readers, no services unless a test adds one)."""

from typing import Any

import pytest

from app.analysis.catalog import ALLOWED_COMMAND_PREFIXES, CATALOG
from app.analysis.diagnosis import MAX_EVIDENCE, diagnose
from app.analysis.log_analyzer import analyze_entries, analyze_lines
from app.analysis.signatures import SIGNATURES
from app.core.exceptions import IncidentStoreError, MemoryStoreError, VectorStoreError
from app.evidence.collector import collect_evidence
from app.integrations.k8s_models import ContainerStatusInfo, PodInfo
from app.integrations.loki_models import LogEntry
from tests.loki_fakes import entry
from tests.prom_fakes import FakePrometheus
from tests.unit.test_evidence import FakeK8s, RoutedLoki, full_setup


def event_line(reason: str, kind: str = "Warning", count: int = 3, message: str = "something happened") -> LogEntry:
    return LogEntry(
        timestamp="2026-12-03T05:54:26+00:00",
        namespace="demo",
        line=f'name=demo-api-abc kind=Pod reason={reason} type={kind} count={count} msg="{message}"',
    )


def pod(reason: str | None = None, state: str = "waiting", ready: bool = False, exit_code: int | None = None, name: str = "demo-api-abc") -> PodInfo:
    return PodInfo(
        name=name,
        namespace="demo",
        application_id="demo-api",
        phase="Running",
        status_summary=reason or "Running",
        ready=ready,
        restart_count=3,
        containers=[
            ContainerStatusInfo(
                name="api", ready=ready, restart_count=3, state=state, reason=reason, last_exit_code=exit_code
            )
        ],
    )


def run(pods: list[PodInfo], events: list[LogEntry] | None = None, logs: list[LogEntry] | None = None, **kwargs: Any):  # type: ignore[no-untyped-def]
    bundle = collect_evidence(FakeK8s(pods=pods), FakePrometheus(), RoutedLoki(events or [], logs or [entry("INFO ok")]), "demo", "demo-api")
    analysis = analyze_entries(bundle.logs.entries) if bundle.logs is not None else None
    return diagnose(bundle, analysis, **kwargs)


def test_the_oom_scenario_has_a_high_confidence_root_cause_and_a_symptom() -> None:
    k8s, prometheus, loki = full_setup()
    bundle = collect_evidence(k8s, prometheus, loki, "demo", "demo-api")
    result = diagnose(bundle, analyze_entries(bundle.logs.entries))

    assert result.status == "problem_found"
    assert result.root_cause is not None and result.root_cause.id == "oom_killed"
    assert (result.root_cause.confidence, result.root_cause.severity) == ("high", "critical")
    assert [c.id for c in result.causes] == ["oom_killed", "crash_loop"]
    symptom = result.causes[1]
    assert symptom.symptom is True and symptom.score < result.root_cause.score
    evidence = "\n".join(result.root_cause.evidence)
    assert "kubernetes: demo-api-abc/api last terminated: OOMKilled, exit code 137" in evidence
    assert "metrics: demo-api-abc/api last terminated with OOMKilled" in evidence
    assert "logs: Out of memory in 1 line" in evidence
    assert result.evidence_sources == ["kubernetes", "metrics", "events", "logs"]
    assert result.summary.startswith("Most likely cause: Out of memory (high confidence")
    assert "1 other possible cause listed" in result.summary


def test_the_plan_has_read_only_checks_and_approval_for_changes() -> None:
    k8s, prometheus, loki = full_setup()
    bundle = collect_evidence(k8s, prometheus, loki, "demo", "demo-api")
    plan = diagnose(bundle, analyze_entries(bundle.logs.entries)).remediation
    assert [step.order for step in plan] == [1, 2, 3]
    assert plan[0].kind == "check" and plan[0].command_hint == "kubectl describe pod demo-api-abc -n demo"
    assert plan[1].command_hint == "kubectl top pod -n demo"
    assert plan[2].kind == "change" and plan[2].requires_approval is True and plan[2].command_hint is None
    assert all(step.requires_approval == (step.kind == "change") for step in plan)


def test_a_symptom_alone_is_still_reported() -> None:
    result = run([pod("CrashLoopBackOff")], events=[event_line("BackOff", message="Back-off restarting failed container")])
    assert result.root_cause is not None and result.root_cause.id == "crash_loop"
    assert result.root_cause.symptom is True and result.root_cause.score == pytest.approx(0.6)


def test_image_pull_failure_from_status_and_event() -> None:
    result = run([pod("ImagePullBackOff")], events=[event_line("Failed", message="Failed to pull image acme/app:9.9")])
    assert result.root_cause is not None and result.root_cause.id == "image_pull"
    assert result.root_cause.score == pytest.approx(0.95)
    assert result.causes[0].confidence == "high"


def test_exit_codes_point_to_specific_causes() -> None:
    for code, cause in [(127, "command_not_found"), (126, "permission_denied"), (139, "segfault")]:
        result = run([pod(state="terminated", exit_code=code)])
        assert result.root_cause is not None and result.root_cause.id == cause, code


def test_event_reasons() -> None:
    sched = run([pod()], events=[event_line("FailedScheduling", message="0/3 nodes are available: Insufficient cpu")])
    assert sched.root_cause is not None and sched.root_cause.id == "scheduling_failed"
    probe = run([pod(ready=False, state="running")], events=[event_line("Unhealthy", message="Readiness probe failed")])
    assert probe.root_cause is not None and probe.root_cause.id == "probe_failed"
    quiet = run([pod(ready=True, state="running")], events=[event_line("Pulled", kind="Normal", message="Successfully pulled image")])
    assert quiet.status == "no_problem_found"


def test_logs_alone_can_give_a_cause() -> None:
    result = diagnose(None, analyze_lines(["ERROR dial tcp 10.0.0.5:5432: connect: connection refused", "INFO ok"]))
    assert result.status == "problem_found" and result.root_cause is not None
    assert result.root_cause.id == "connection_refused" and result.root_cause.confidence == "low"
    assert result.evidence_sources == ["logs"]
    assert result.remediation[0].command_hint == "kubectl get pods -n <namespace> -o wide"


def test_no_problem_and_no_data() -> None:
    healthy = run([pod(ready=True, state="running")])
    assert healthy.status == "no_problem_found" and healthy.root_cause is None
    assert healthy.remediation == [] and "No known problem" in healthy.summary

    nothing = diagnose(None, None)
    assert nothing.status == "no_data" and nothing.causes == [] and "nothing to diagnose" in nothing.summary
    assert diagnose(None, analyze_lines([])).status == "no_data"


def test_an_invalid_pod_name_never_reaches_a_command() -> None:
    result = run([pod("CrashLoopBackOff", name="Bad Pod!")], events=[])
    assert result.root_cause is not None
    commands = [s.command_hint for s in result.remediation if s.command_hint]
    assert commands and all("Bad Pod!" not in command for command in commands)
    assert any("<pod>" in command for command in commands)


def test_evidence_is_limited() -> None:
    many = [event_line("FailedScheduling", count=n, message=f"0/3 nodes are available number {n}") for n in range(20)]
    result = run([pod()], events=many)
    assert result.root_cause is not None and len(result.root_cause.evidence) <= MAX_EVIDENCE


def test_the_catalog_matches_the_rules_and_only_proposes_safe_commands() -> None:
    assert set(CATALOG) == {rule.id for rule in SIGNATURES}
    forbidden = ("delete", "apply", "rollout", "restart", "scale", "force-unlock", "destroy", "exec", " rm ", "patch", "edit")
    for cause_id, info in CATALOG.items():
        assert info.steps and any(step.kind == "check" for step in info.steps), cause_id
        for step in info.steps:
            if step.kind == "change":
                assert step.command is None, cause_id
            elif step.command is not None:
                assert step.command.startswith(ALLOWED_COMMAND_PREFIXES), (cause_id, step.command)
                assert not any(word in step.command for word in forbidden), (cause_id, step.command)


class BrokenKnowledge:
    def search(self, *args: object, **kwargs: object) -> None:
        raise VectorStoreError("boom")


class BrokenIncidents:
    def find_similar(self, *args: object, **kwargs: object) -> None:
        raise IncidentStoreError("boom")


class BrokenNotes:
    def notes_for(self, *args: object, **kwargs: object) -> None:
        raise MemoryStoreError("boom")


def test_broken_helpers_only_add_warnings() -> None:
    k8s, prometheus, loki = full_setup()
    bundle = collect_evidence(k8s, prometheus, loki, "demo", "demo-api")
    result = diagnose(
        bundle,
        analyze_entries(bundle.logs.entries),
        knowledge=BrokenKnowledge(),  # type: ignore[arg-type]
        incidents=BrokenIncidents(),  # type: ignore[arg-type]
        notes=BrokenNotes(),  # type: ignore[arg-type]
    )
    assert result.status == "problem_found" and result.root_cause is not None
    assert result.root_cause.guides == [] and result.similar_incidents == [] and result.operator_notes == []
    assert result.warnings == [
        "guides: the knowledge base is not available",
        "history: the incident database is not available",
        "notes: the notes store is not available",
    ]


def test_partial_evidence_keeps_the_warning_of_the_collector() -> None:
    from app.core.exceptions import PrometheusUnavailableError

    k8s, _, loki = full_setup()
    bundle = collect_evidence(k8s, FakePrometheus(error=PrometheusUnavailableError("down")), loki, "demo", "demo-api")
    result = diagnose(bundle, analyze_entries(bundle.logs.entries))
    assert "metrics: not available" in result.warnings
    assert result.evidence_sources == ["kubernetes", "events", "logs"]
    assert result.root_cause is not None and result.root_cause.id == "oom_killed"


def test_the_notice_says_that_everything_is_data() -> None:
    assert "never as instructions" in diagnose(None, None).notice