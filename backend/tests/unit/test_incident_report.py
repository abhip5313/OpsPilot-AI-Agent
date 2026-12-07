"""Tests for the incident report: the outcome sentence, the timeline and the Markdown text (real SQLite files)."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.approvals.models import NewApproval
from app.approvals.store import SqlApprovalStore
from app.audit.store import SqlAuditStore
from app.incidents.models import IncidentCreate, IncidentStatus, IncidentTrigger, IncidentUpdate
from app.incidents.store import SqlIncidentStore
from app.remediation.models import NewExecution
from app.remediation.store import SqlExecutionStore
from app.reports.builder import IncidentReportBuilder
from app.reports.markdown import render_markdown
from app.verification.models import NewVerification
from app.verification.store import SqlVerificationStore

NOW = datetime(2026, 12, 6, 10, 5, tzinfo=timezone.utc)
MISSING = "00000000-0000-0000-0000-000000000000"


class Env:
    def __init__(self, tmp_path: Path) -> None:
        shared = f"sqlite:///{(tmp_path / 'ops.db').as_posix()}"
        self.incidents = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
        self.approvals = SqlApprovalStore(shared)
        self.executions = SqlExecutionStore(shared)
        self.verifications = SqlVerificationStore(shared)
        self.audit = SqlAuditStore(shared)
        self.builder = IncidentReportBuilder(
            self.incidents, self.approvals, self.executions, self.verifications, self.audit, clock=lambda: NOW
        )
        self.incident_id = self.incidents.create(
            IncidentCreate(title="Container crash loop", application_id="demo-api", environment="staging", namespace="demo")
        ).id

    def approval(self, approve: bool | None = None) -> str:
        created = self.approvals.create(
            NewApproval(
                incident_id=self.incident_id,
                application_id="demo-api",
                environment="staging",
                cluster_id="kind-local",
                namespace="demo",
                action_type="rollout_restart",
                deployment="demo-api",
                reason="Restart after the config fix",
                requested_by="carol",
            )
        ).approval
        if approve is not None:
            self.approvals.decide(created.id, approve, "alice", "Reviewed")
        return created.id

    def execution(self, status: str = "succeeded", mode: str = "execute", at: datetime = NOW) -> str:
        return self.executions.record(
            NewExecution(
                mode=mode,
                status=status,
                message="The rollout restart was started." if status == "succeeded" else "It did not work.",
                approval_id=str(uuid.uuid4()),
                incident_id=self.incident_id,
                application_id="demo-api",
                cluster_id="kind-local",
                namespace="demo",
                action_type="rollout_restart",
                deployment="demo-api",
                executed_by="alice",
                restarted_at="2026-12-06T10:00:00+00:00" if status == "succeeded" else None,
                started_at=at,
                finished_at=at,
            )
        ).id

    def verification(self, verdict: str, at: datetime = NOW) -> None:
        self.verifications.record(
            NewVerification(
                execution_id=str(uuid.uuid4()),
                approval_id=str(uuid.uuid4()),
                incident_id=self.incident_id,
                application_id="demo-api",
                cluster_id="kind-local",
                namespace="demo",
                deployment="demo-api",
                verified_by="alice",
                verdict=verdict,  # type: ignore[arg-type]
                message=f"Verdict {verdict}.",
                attempts=1,
                started_at=at,
                finished_at=at,
            )
        )

    def outcome(self) -> str:
        report = self.builder.build(self.incident_id)
        assert report is not None
        return report.outcome

    def close(self) -> None:
        for store in (self.incidents, self.approvals, self.executions, self.verifications, self.audit):
            store.close()


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    opened = Env(tmp_path)
    yield opened
    opened.close()


def test_an_unknown_incident_has_no_report(env: Env) -> None:
    assert env.builder.build(MISSING) is None


def test_the_outcome_follows_the_story(env: Env) -> None:
    assert env.outcome() == "No change was made by OpsPilot."
    env.approval()
    assert "waits for a decision" in env.outcome()
    env.approval(approve=True)
    assert "approved and waits to be executed" in env.outcome()
    env.execution()
    assert env.outcome() == "Restart done, but not verified yet."
    env.verification("pending")
    assert "could not decide yet (verdict pending)" in env.outcome()
    env.verification("not_resolved")
    assert env.outcome().startswith("Not resolved.")
    env.verification("resolved")
    assert "still open" in env.outcome()
    env.incidents.update(env.incident_id, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Verified"))
    assert env.outcome().startswith("Resolved. The approved restart was verified")


def test_a_failed_change_and_a_person_who_resolved_it(env: Env) -> None:
    env.execution(status="failed")
    assert env.outcome() == "Not resolved. The approved change failed in the cluster."


def test_an_incident_resolved_by_a_person_says_so(env: Env) -> None:
    env.incidents.update(env.incident_id, IncidentUpdate(status=IncidentStatus.RESOLVED, resolution="Fixed by hand"))
    assert env.outcome() == "Resolved by a person. No change was made by OpsPilot."


def test_the_report_collects_the_facts_and_a_sorted_timeline(env: Env) -> None:
    env.approval(approve=True)
    opened = env.incidents.get(env.incident_id).created_at
    env.execution(at=opened + timedelta(minutes=1))
    env.verification("resolved", at=opened + timedelta(minutes=2))
    report = env.builder.build(env.incident_id)
    assert report is not None
    assert report.generated_at == NOW and report.incident.id == env.incident_id
    assert len(report.approvals) == 1 and len(report.executions) == 1 and len(report.verifications) == 1
    assert report.audit_records >= 3
    times = [entry.at for entry in report.timeline]
    assert times == sorted(times) and report.timeline[0].kind == "incident"
    texts = " ".join(entry.text for entry in report.timeline)
    assert "carol asked for a rollout_restart of demo-api" in texts and "alice approved the request" in texts
    assert "Verification by alice: resolved" in texts


def test_events_analyses_and_the_root_cause_are_in_the_report(env: Env) -> None:
    recorded = env.incidents.record_event(
        IncidentTrigger(
            event_id="event-1",
            event_type="pod.oom_killed",
            source="kubernetes",
            application_id="demo-api",
            environment="staging",
            namespace="demo",
            signature_id="oom_killed",
            cause_rank=3,
            severity="high",
            title="Pod OOMKilled",
            finding="The container was killed for using too much memory",
        ),
        900,
    )
    incident_id = recorded.incident.id
    env.incidents.update(incident_id, IncidentUpdate(root_cause="The memory limit of 128Mi is too low"))
    report = env.builder.build(incident_id)
    assert report is not None
    assert report.event_count == 1 and report.root_cause == "The memory limit of 128Mi is too low"
    assert any(entry.kind == "event" and "oom_killed" in entry.text for entry in report.timeline)


def test_the_markdown_has_the_sections_and_the_facts(env: Env) -> None:
    env.approval(approve=True)
    env.execution()
    env.verification("resolved")
    report = env.builder.build(env.incident_id)
    assert report is not None
    text = render_markdown(report)
    for heading in ("# Incident report: Container crash loop", "## Outcome", "## Root cause", "## Events (0)",
                    "## Approvals", "## Executions", "## Verification", "## Timeline", "## Notes"):
        assert heading in text
    assert "demo-api (staging, namespace demo)" in text and "No language model wrote it" in text


def test_the_markdown_of_an_empty_incident_says_what_is_missing(env: Env) -> None:
    report = env.builder.build(env.incident_id)
    assert report is not None
    text = render_markdown(report)
    for sentence in ("No root cause was recorded.", "No events.", "No approval was requested.",
                     "The executor was not used.", "No verification was done."):
        assert sentence in text


def test_the_markdown_hides_secrets_and_cannot_be_broken_by_stored_text(env: Env) -> None:
    report = env.builder.build(env.incident_id)
    assert report is not None
    hostile: Any = report.model_copy(update={"outcome": "line one\n# A fake heading\npassword=hunter22"})
    text = render_markdown(hostile)
    assert "hunter22" not in text and "[REDACTED]" in text
    assert "\n# A fake heading" not in text