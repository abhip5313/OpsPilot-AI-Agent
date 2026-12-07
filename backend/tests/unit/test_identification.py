"""Unit tests for identifying applications through the registry."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.core.exceptions import RegistryStoreError
from app.events.identification import ApplicationRef, identify_application_by_id, identify_application_by_repository
from app.registry.models import ApplicationCreate, ApplicationUpdate, ClusterCreate
from app.registry.store import SqlRegistryStore


def make_app(**overrides: Any) -> ApplicationCreate:
    fields: dict[str, Any] = {
        "id": "shop-api",
        "name": "Shop API",
        "environment": "production",
        "cluster_id": "kind-local",
        "namespace": "shop",
        "repository": "acme/shop-api",
    }
    fields.update(overrides)
    return ApplicationCreate(**fields)


@pytest.fixture
def registry(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    opened.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
    opened.create_cluster(ClusterCreate(id="second-cluster", name="Second"))
    opened.create_application(make_app())
    yield opened
    opened.close()


class BrokenRegistry:
    def get_application(self, application_id: str) -> None:
        raise RegistryStoreError("boom")

    def find_by_repository(self, repository: str) -> None:
        raise RegistryStoreError("boom")


def test_identify_by_id_returns_environment_cluster_and_namespace(registry: SqlRegistryStore) -> None:
    assert identify_application_by_id("shop-api", registry) == ApplicationRef("shop-api", "production", "kind-local", "shop")


def test_unknown_and_inactive_applications_are_not_identified(registry: SqlRegistryStore) -> None:
    assert identify_application_by_id("nobody", registry) is None
    registry.update_application("shop-api", ApplicationUpdate(active=False))
    assert identify_application_by_id("shop-api", registry) is None
    assert identify_application_by_repository("acme/shop-api", registry) is None


def test_the_cluster_must_match_when_one_is_given(registry: SqlRegistryStore) -> None:
    assert identify_application_by_id("shop-api", registry, "kind-local") is not None
    assert identify_application_by_id("shop-api", registry, "second-cluster") is None


def test_identify_by_repository_ignores_case(registry: SqlRegistryStore) -> None:
    found = identify_application_by_repository("ACME/Shop-API", registry)
    assert found is not None and found.application_id == "shop-api"
    assert identify_application_by_repository("acme/unknown", registry) is None


def test_a_repository_shared_by_two_applications_is_not_attributed(
    registry: SqlRegistryStore, caplog: pytest.LogCaptureFixture
) -> None:
    registry.create_application(make_app(id="shop-staging", environment="staging"))
    caplog.set_level(logging.WARNING, logger="opspilot.identification")
    assert identify_application_by_repository("acme/shop-api", registry) is None
    text = " ".join(record.getMessage() for record in caplog.records)
    assert "not attributed" in text and "shop-api" in text and "shop-staging" in text


def test_the_old_sample_data_is_only_used_without_a_registry(registry: SqlRegistryStore) -> None:
    assert identify_application_by_id("demo-api") == ApplicationRef("demo-api", "staging")
    assert identify_application_by_repository("example/demo-web") == ApplicationRef("demo-web", "staging")
    assert identify_application_by_id("demo-api", registry) is None  # not registered in this empty registry
    assert identify_application_by_repository("example/demo-api", registry) is None


def test_a_registry_failure_is_not_hidden() -> None:
    with pytest.raises(RegistryStoreError):
        identify_application_by_id("shop-api", BrokenRegistry())  # type: ignore[arg-type]
    with pytest.raises(RegistryStoreError):
        identify_application_by_repository("acme/shop-api", BrokenRegistry())  # type: ignore[arg-type]