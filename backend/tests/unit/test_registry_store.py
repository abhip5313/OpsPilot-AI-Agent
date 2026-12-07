"""Unit tests for the application registry (real SQLAlchemy, SQLite file in a temporary folder)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.exceptions import RegistryStoreError
from app.registry.models import ApplicationCreate, ApplicationUpdate, ClusterCreate
from app.registry.store import RegistryConflictError, RegistryRuleError, SqlRegistryStore


def url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def make_cluster(**overrides: Any) -> ClusterCreate:
    fields: dict[str, Any] = {"id": "kind-local", "name": "Local kind", "kind": "kind"}
    fields.update(overrides)
    return ClusterCreate(**fields)


def make_app(**overrides: Any) -> ApplicationCreate:
    fields: dict[str, Any] = {
        "id": "shop-api",
        "name": "Shop API",
        "environment": "production",
        "cluster_id": "kind-local",
        "namespace": "shop",
        "repository": "acme/shop-api",
        "runtime": "Python / FastAPI",
    }
    fields.update(overrides)
    return ApplicationCreate(**fields)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqlRegistryStore]:
    opened = SqlRegistryStore(url(tmp_path / "data" / "registry.db"))
    opened.create_cluster(make_cluster())
    yield opened
    opened.close()


def test_an_empty_registry_has_nothing_without_seeding(tmp_path: Path) -> None:
    opened = SqlRegistryStore(url(tmp_path / "empty.db"))
    try:
        assert opened.list_clusters() == []
        assert opened.list_applications().total == 0
    finally:
        opened.close()


def test_seeding_adds_the_demo_cluster_and_applications(tmp_path: Path) -> None:
    opened = SqlRegistryStore(url(tmp_path / "seeded.db"), seed_demo=True)
    try:
        assert [c.id for c in opened.list_clusters()] == ["kind-local"]
        page = opened.list_applications()
        assert [a.id for a in page.items] == ["demo-api", "demo-web"]
        api = opened.get_application("demo-api")
        assert api is not None
        assert (api.environment, api.namespace, api.repository, api.active) == (
            "staging",
            "demo",
            "example/demo-api",
            True,
        )
    finally:
        opened.close()


def test_seeding_never_overwrites_later_changes(tmp_path: Path) -> None:
    path = tmp_path / "seeded.db"
    first = SqlRegistryStore(url(path), seed_demo=True)
    first.update_application("demo-api", ApplicationUpdate(name="Renamed API", active=False))
    first.close()
    second = SqlRegistryStore(url(path), seed_demo=True)
    try:
        api = second.get_application("demo-api")
        assert api is not None and (api.name, api.active) == ("Renamed API", False)
        assert second.list_applications().total == 2
    finally:
        second.close()


def test_cluster_create_get_and_duplicate(store: SqlRegistryStore) -> None:
    created = store.create_cluster(make_cluster(id="minikube-dev", name="Minikube", kind="minikube", credentials_ref="mini"))
    assert created.credentials_ref == "mini" and created.created_at.tzinfo is not None
    fetched = store.get_cluster("minikube-dev")
    assert fetched is not None and fetched.kind == "minikube"
    assert store.get_cluster("missing-cluster") is None
    assert [c.id for c in store.list_clusters()] == ["kind-local", "minikube-dev"]
    with pytest.raises(RegistryConflictError):
        store.create_cluster(make_cluster(id="minikube-dev"))


def test_application_create_and_get(store: SqlRegistryStore) -> None:
    created = store.create_application(make_app())
    assert (created.id, created.active, created.cluster_id) == ("shop-api", True, "kind-local")
    assert created.created_at == created.updated_at
    fetched = store.get_application("shop-api")
    assert fetched is not None and fetched.repository == "acme/shop-api"
    assert store.get_application("nobody") is None


def test_an_application_needs_a_registered_cluster_and_a_free_id(store: SqlRegistryStore) -> None:
    with pytest.raises(RegistryRuleError, match="not registered"):
        store.create_application(make_app(cluster_id="ghost-cluster"))
    store.create_application(make_app())
    with pytest.raises(RegistryConflictError, match="already exists"):
        store.create_application(make_app())


def test_update_changes_only_the_fields_that_were_sent(store: SqlRegistryStore) -> None:
    store.create_application(make_app())
    changed = store.update_application("shop-api", ApplicationUpdate(namespace="shop-prod"))
    assert changed is not None
    assert (changed.namespace, changed.name, changed.repository, changed.environment) == (
        "shop-prod",
        "Shop API",
        "acme/shop-api",
        "production",
    )
    assert changed.updated_at >= changed.created_at


def test_update_can_clear_the_repository_and_deactivate(store: SqlRegistryStore) -> None:
    store.create_application(make_app())
    changed = store.update_application("shop-api", ApplicationUpdate(repository=None, active=False))
    assert changed is not None and changed.repository is None and changed.active is False
    assert store.find_by_repository("acme/shop-api") == []


def test_update_unknown_application_and_unknown_cluster(store: SqlRegistryStore) -> None:
    assert store.update_application("nobody", ApplicationUpdate(name="Whatever")) is None
    store.create_application(make_app())
    with pytest.raises(RegistryRuleError, match="not registered"):
        store.update_application("shop-api", ApplicationUpdate(cluster_id="ghost-cluster"))
    store.create_cluster(make_cluster(id="second-cluster", name="Second"))
    moved = store.update_application("shop-api", ApplicationUpdate(cluster_id="second-cluster"))
    assert moved is not None and moved.cluster_id == "second-cluster"


def test_list_filters_and_pages(store: SqlRegistryStore) -> None:
    store.create_cluster(make_cluster(id="second-cluster", name="Second"))
    store.create_application(make_app(id="app-a", environment="staging"))
    store.create_application(make_app(id="app-b", environment="production", cluster_id="second-cluster"))
    store.create_application(make_app(id="app-c", environment="production"))
    store.update_application("app-c", ApplicationUpdate(active=False))

    assert [a.id for a in store.list_applications().items] == ["app-a", "app-b", "app-c"]
    assert [a.id for a in store.list_applications(environment="production").items] == ["app-b", "app-c"]
    assert [a.id for a in store.list_applications(cluster_id="second-cluster").items] == ["app-b"]
    assert [a.id for a in store.list_applications(active_only=True).items] == ["app-a", "app-b"]
    page = store.list_applications(limit=2, offset=2)
    assert (page.total, page.count, [a.id for a in page.items]) == (3, 1, ["app-c"])


def test_list_rejects_bad_paging(store: SqlRegistryStore) -> None:
    with pytest.raises(ValueError):
        store.list_applications(limit=0)
    with pytest.raises(ValueError):
        store.list_applications(limit=101)
    with pytest.raises(ValueError):
        store.list_applications(offset=-1)


def test_find_by_repository_ignores_case_and_returns_every_environment(store: SqlRegistryStore) -> None:
    store.create_application(make_app(id="shop-staging", environment="staging"))
    store.create_application(make_app(id="shop-prod", environment="production"))
    store.create_application(make_app(id="other-app", repository="acme/other"))
    found = store.find_by_repository("ACME/Shop-API")
    assert [a.id for a in found] == ["shop-prod", "shop-staging"]
    assert store.find_by_repository("acme/unknown") == []


def test_models_reject_bad_input() -> None:
    with pytest.raises(ValidationError):
        make_app(id="Bad_ID")
    with pytest.raises(ValidationError):
        make_app(namespace="Not_A_Namespace")
    with pytest.raises(ValidationError):
        make_app(repository="not-a-repository")
    with pytest.raises(ValidationError):
        make_app(environment="moon")
    with pytest.raises(ValidationError):
        make_app(unknown_field="x")
    with pytest.raises(ValidationError):
        ApplicationUpdate()
    with pytest.raises(ValidationError):
        ApplicationUpdate(name=None)
    with pytest.raises(ValidationError):
        ApplicationUpdate(active=None)
    with pytest.raises(ValidationError):
        make_cluster(credentials_ref="C:\\secrets\\kubeconfig")


def test_an_unsupported_database_url_is_refused() -> None:
    with pytest.raises(ValueError):
        SqlRegistryStore("mysql://user:pw@host/db")


def test_a_database_that_cannot_be_opened_becomes_a_store_error(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    broken = SqlRegistryStore(url(blocker / "registry.db"))
    try:
        with pytest.raises(RegistryStoreError):
            broken.list_clusters()
    finally:
        broken.close()