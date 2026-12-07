"""Tests for the rules of asking for an approval (real SQLite files)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.approvals.models import ApprovalRequest
from app.approvals.service import ApprovalService
from app.approvals.store import SqlApprovalStore
from app.incidents.models import IncidentCreate, IncidentUpdate, NewAnalysis
from app.incidents.store import SqlIncidentStore
from app.registry.models import ApplicationCreate, ApplicationUpdate, ClusterCreate
from app.registry.store import SqlRegistryStore

MISSING = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    opened.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    opened.create_application(
        ApplicationCreate(
            id="shop-api",
            name="Shop API",
            environment="production",
            cluster_id="kind-local",
            namespace="shop",
        )
    )
    yield opened
    opened.close()


@pytest.fixture
def incidents(tmp_path: Path) -> Iterator[SqlIncidentStore]:
    opened = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
    yield opened
    opened.close()


@pytest.fixture
def approvals(tmp_path: Path) -> Iterator[SqlApprovalStore]:
    opened = SqlApprovalStore(f"sqlite:///{(tmp_path / 'approvals.db').as_posix()}")
    yield opened
    opened.close()


@pytest.fixture
def service(approvals: SqlApprovalStore, incidents: SqlIncidentStore, registry: SqlRegistryStore) -> ApprovalService:
    return ApprovalService(approvals, incidents, registry)


def new_incident(incidents: SqlIncidentStore, application_id: str = "shop-api", namespace: str | None = "shop") -> str:
    return incidents.create(
        IncidentCreate(
            title="Container crash loop",
            application_id=application_id,
            environment="production",
            namespace=namespace,
        )
    ).id


def body(**overrides: object) -> ApprovalRequest:
    fields: dict[str, object] = {
        "deployment": "shop-api",
        "reason": "Restart after the bad config was fixed",
        "requested_by": "carol",
    }
    fields.update(overrides)
    return ApprovalRequest(**fields)  # type: ignore[arg-type]


def test_a_request_is_kept_with_the_data_of_the_incident_and_the_registry(
    service: ApprovalService, incidents: SqlIncidentStore
) -> None:
    incident_id = new_incident(incidents)
    result = service.request(incident_id, body())
    assert result.outcome == "created" and result.approval is not None
    approval = result.approval
    assert (approval.status, approval.action_type, approval.deployment) == ("pending", "rollout_restart", "shop-api")
    assert (approval.cluster_id, approval.namespace, approval.environment) == ("kind-local", "shop", "production")
    assert approval.incident_id == incident_id and approval.analysis_id is None and approval.root_cause_id is None


def test_a_request_is_linked_to_the_latest_analysis(service: ApprovalService, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    incidents.save_analysis(incident_id, NewAnalysis(trigger="auto", status="problem_found", root_cause_id="crash_loop", summary="older"))
    latest = incidents.save_analysis(
        incident_id, NewAnalysis(trigger="manual", status="problem_found", root_cause_id="oom_killed", summary="Out of memory")
    )
    assert latest is not None
    result = service.request(incident_id, body())
    assert result.approval is not None
    assert (result.approval.analysis_id, result.approval.root_cause_id) == (latest.id, "oom_killed")


def test_the_namespace_comes_from_the_registry_when_the_incident_has_none(
    service: ApprovalService, incidents: SqlIncidentStore
) -> None:
    result = service.request(new_incident(incidents, namespace=None), body())
    assert result.approval is not None and result.approval.namespace == "shop"


def test_an_unknown_incident_is_refused(service: ApprovalService) -> None:
    assert service.request(MISSING, body()).outcome == "incident_not_found"


def test_a_resolved_incident_is_refused(service: ApprovalService, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    incidents.update(incident_id, IncidentUpdate(status="resolved", resolution="Fixed by hand"))
    assert service.request(incident_id, body()).outcome == "incident_resolved"


def test_an_application_that_is_not_registered_or_not_active_is_refused(
    service: ApprovalService, incidents: SqlIncidentStore, registry: SqlRegistryStore
) -> None:
    ghost = new_incident(incidents, application_id="ghost-app")
    assert service.request(ghost, body()).outcome == "application_unavailable"
    incident_id = new_incident(incidents)
    registry.update_application("shop-api", ApplicationUpdate(active=False))
    assert service.request(incident_id, body()).outcome == "application_unavailable"


def test_the_same_request_is_a_duplicate_while_it_waits(service: ApprovalService, incidents: SqlIncidentStore) -> None:
    incident_id = new_incident(incidents)
    first = service.request(incident_id, body())
    again = service.request(incident_id, body())
    assert again.outcome == "duplicate" and first.approval is not None and again.approval is not None
    assert again.approval.id == first.approval.id
    assert service.request(incident_id, body(deployment="shop-web")).outcome == "created"


def test_a_decision_goes_through_the_store(service: ApprovalService, incidents: SqlIncidentStore) -> None:
    created = service.request(new_incident(incidents), body()).approval
    assert created is not None
    outcome = service.decide(created.id, True, "alice", None)
    assert outcome.kind == "decided" and outcome.approval is not None and outcome.approval.status == "approved"


def test_the_request_body_is_checked() -> None:
    for fields in (
        {"deployment": "Bad_Name"},
        {"deployment": "-bad"},
        {"deployment": "a" * 64},
        {"deployment": "x; rm -rf /"},
        {"action_type": "delete_namespace"},
        {"reason": "no"},
        {"requested_by": "x"},
        {"requested_by": "a<b>"},
    ):
        with pytest.raises(ValueError):
            body(**fields)
    with pytest.raises(ValueError):
        ApprovalRequest(deployment="shop-api", reason="Restart it", requested_by="carol", namespace="kube-system")  # type: ignore[call-arg]