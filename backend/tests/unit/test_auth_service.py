"""Login rules: same answer for every failure, lock-out, disabled users, password change (Step 45)."""

import pytest

from app.auth.models import Role
from app.auth.passwords import hash_password
from app.auth.service import AuthService, InvalidCredentialsError, LockedOutError
from app.auth.store import SqlUserStore, UserExistsError

PASSWORD = "Tr0ub4dor&3-horse"
SECRET = "s" * 40


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def parts() -> tuple[AuthService, SqlUserStore, Clock]:
    store = SqlUserStore("sqlite://")
    clock = Clock()
    service = AuthService(store, SECRET, token_minutes=30, max_failures=3, lockout_seconds=60, clock=clock)
    service.create_user("alice", PASSWORD, Role.APPROVER, actor="test")
    yield service, store, clock
    store.close()


def test_a_good_login_gives_a_token_that_finds_the_user(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, _, _ = parts
    result = service.login("Alice ", PASSWORD)  # the name is trimmed and lower-cased
    assert result.user.username == "alice"
    found = service.user_for_token(result.token)
    assert found is not None and found.role is Role.APPROVER
    assert service.user_for_token("garbage") is None


def test_every_failure_looks_the_same(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, _, _ = parts
    for username, password in [("alice", "wrong-password-123"), ("nobody", PASSWORD)]:
        with pytest.raises(InvalidCredentialsError):
            service.login(username, password)


def test_a_disabled_user_cannot_login_and_a_live_token_stops_working(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, store, _ = parts
    service.create_user("bob", PASSWORD + "x", Role.ADMIN, actor="test")  # a second admin, so alice may be disabled
    token = service.login("alice", PASSWORD).token
    store.update("alice", disabled=True)
    assert service.user_for_token(token) is None
    with pytest.raises(InvalidCredentialsError):
        service.login("alice", PASSWORD)


def test_a_role_change_works_at_once_even_for_an_old_token(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, store, _ = parts
    token = service.login("alice", PASSWORD).token
    store.update("alice", role=Role.VIEWER)
    user = service.user_for_token(token)
    assert user is not None and user.role is Role.VIEWER  # the role of the token is not used


def test_too_many_failures_lock_the_name_then_it_opens_again(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, _, clock = parts
    for _ in range(3):
        with pytest.raises(InvalidCredentialsError):
            service.login("alice", "wrong-password-123")
    with pytest.raises(LockedOutError) as locked:
        service.login("alice", PASSWORD)  # even the right password is refused while locked
    assert 1 <= locked.value.retry_after_seconds <= 61
    clock.now += 61
    assert service.login("alice", PASSWORD).user.username == "alice"


def test_a_good_login_resets_the_failures(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, _, _ = parts
    for _ in range(2):
        with pytest.raises(InvalidCredentialsError):
            service.login("alice", "wrong-password-123")
    service.login("alice", PASSWORD)
    for _ in range(2):  # two more failures do not lock: the counter started again
        with pytest.raises(InvalidCredentialsError):
            service.login("alice", "wrong-password-123")
    assert service.login("alice", PASSWORD)


def test_change_password(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, _, _ = parts
    user = service.login("alice", PASSWORD).user
    assert service.change_password(user, "wrong-password-123", "A-brand-new-pass-99") is False
    with pytest.raises(ValueError):
        service.change_password(user, PASSWORD, "short")
    assert service.change_password(user, PASSWORD, "A-brand-new-pass-99") is True
    with pytest.raises(InvalidCredentialsError):
        service.login("alice", PASSWORD)
    assert service.login("alice", "A-brand-new-pass-99")


def test_bootstrap_creates_the_first_admin_only_once(parts: tuple[AuthService, SqlUserStore, Clock]) -> None:
    service, store, _ = parts
    assert service.bootstrap_admin("root", "Another-pass-1234") is False  # there is a user already
    empty = SqlUserStore("sqlite://")
    fresh = AuthService(empty, SECRET)
    assert fresh.bootstrap_admin("root", "Another-pass-1234") is True
    assert empty.get_record("root").user.role is Role.ADMIN  # type: ignore[union-attr]
    assert fresh.bootstrap_admin("root2", "Another-pass-1234") is False
    with pytest.raises(UserExistsError):
        fresh.create_user("root", "Another-pass-1234", Role.VIEWER, actor="t")
    empty.close()
