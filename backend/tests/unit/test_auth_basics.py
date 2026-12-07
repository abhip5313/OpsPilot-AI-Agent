"""Passwords, tokens and the user store (Module 5, Step 45)."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from pydantic import SecretStr, ValidationError

from app.auth.models import Role, UserCreate, check_password_rules, role_allows
from app.auth.passwords import hash_password, verify_password
from app.auth.store import LastAdminError, SqlUserStore, UserExistsError
from app.auth.tokens import ALGORITHM, AUDIENCE, ISSUER, issue_token, read_token

SECRET = "s" * 40


def test_a_password_is_hashed_with_its_own_salt_and_checked() -> None:
    first, second = hash_password("correct horse battery"), hash_password("correct horse battery")
    assert first != second  # different salts
    assert first.startswith("scrypt$") and "correct" not in first
    assert verify_password("correct horse battery", first) is True
    assert verify_password("correct horse batterY", first) is False


@pytest.mark.parametrize("stored", ["", "plain", "scrypt$1$2", "md5$1$1$1$AA==$AA==", "scrypt$x$8$1$AA==$AA==", "scrypt$16384$8$1$!!$!!"])
def test_a_malformed_stored_hash_never_matches(stored: str) -> None:
    assert verify_password("anything at all 123", stored) is False


@pytest.mark.parametrize(
    "password,username",
    [("short", None), ("a" * 129, None), ("aaaaaaaaaaaaaaaa", None), ("my-alice-password-1", "alice")],
)
def test_weak_passwords_are_refused(password: str, username: str | None) -> None:
    with pytest.raises(ValueError):
        check_password_rules(password, username)


def test_a_good_password_is_accepted() -> None:
    assert check_password_rules("Tr0ub4dor&3-horse", "alice") == "Tr0ub4dor&3-horse"


@pytest.mark.parametrize("name", ["A", "Alice", "al ice", "../x", "a", "x" * 41, "-bob"])
def test_bad_user_names_are_refused(name: str) -> None:
    with pytest.raises(ValidationError):
        UserCreate(username=name, password=SecretStr("Tr0ub4dor&3-horse"))


def test_roles_form_a_ladder() -> None:
    assert role_allows(Role.ADMIN, Role.VIEWER) and role_allows(Role.APPROVER, Role.OPERATOR)
    assert not role_allows(Role.VIEWER, Role.OPERATOR) and not role_allows(Role.OPERATOR, Role.APPROVER)


def test_a_token_round_trips() -> None:
    token, expires = issue_token(SECRET, "user-1", "alice", 30)
    claims = read_token(SECRET, token)
    assert claims is not None and claims["sub"] == "user-1" and claims["name"] == "alice"
    assert expires > datetime.now(timezone.utc)


def test_bad_tokens_are_refused() -> None:
    token, _ = issue_token(SECRET, "user-1", "alice", 30)
    assert read_token("t" * 40, token) is None  # another secret
    assert read_token(SECRET, token[:-3] + "abc") is None  # changed signature
    assert read_token(SECRET, "not.a.token") is None
    assert read_token(SECRET, "") is None
    old, _ = issue_token(SECRET, "user-1", "alice", 5, now=datetime.now(timezone.utc) - timedelta(hours=2))
    assert read_token(SECRET, old) is None  # expired


def test_a_token_without_signature_or_with_another_algorithm_or_audience_is_refused() -> None:
    now = datetime.now(timezone.utc)
    claims = {"iss": ISSUER, "aud": AUDIENCE, "sub": "u", "iat": int(now.timestamp()), "exp": int((now + timedelta(hours=1)).timestamp())}
    assert read_token(SECRET, jwt.encode(claims, key=None, algorithm="none")) is None
    assert read_token(SECRET, jwt.encode(claims, SECRET, algorithm="HS512")) is None
    assert read_token(SECRET, jwt.encode({**claims, "aud": "other"}, SECRET, algorithm=ALGORITHM)) is None
    assert read_token(SECRET, jwt.encode({k: v for k, v in claims.items() if k != "exp"}, SECRET, algorithm=ALGORITHM)) is None


@pytest.fixture
def store() -> SqlUserStore:
    opened = SqlUserStore("sqlite://")
    yield opened
    opened.close()


def test_users_are_created_listed_and_unique(store: SqlUserStore) -> None:
    assert store.count() == 0
    created = store.create("alice", hash_password("Tr0ub4dor&3-horse"), Role.ADMIN)
    assert created.role is Role.ADMIN and created.disabled is False
    with pytest.raises(UserExistsError):
        store.create("alice", hash_password("Another-pass-1234"), Role.VIEWER)
    assert [u.username for u in store.list_users()] == ["alice"]
    record = store.get_record("alice")
    assert record is not None and record.password_hash.startswith("scrypt$")
    assert store.get_record("nobody") is None and store.get_by_id("nope") is None


def test_the_last_active_administrator_is_protected(store: SqlUserStore) -> None:
    store.create("alice", hash_password("Tr0ub4dor&3-horse"), Role.ADMIN)
    with pytest.raises(LastAdminError):
        store.update("alice", disabled=True)
    with pytest.raises(LastAdminError):
        store.update("alice", role=Role.VIEWER)
    store.create("bob", hash_password("Another-pass-1234"), Role.ADMIN)
    assert store.update("alice", role=Role.OPERATOR).role is Role.OPERATOR  # type: ignore[union-attr]
    with pytest.raises(LastAdminError):  # bob is the last one now
        store.update("bob", disabled=True)


def test_update_changes_the_password_and_reports_a_missing_user(store: SqlUserStore) -> None:
    store.create("alice", hash_password("Tr0ub4dor&3-horse"), Role.VIEWER)
    new_hash = hash_password("A-brand-new-pass-99")
    store.update("alice", password_hash=new_hash)
    record = store.get_record("alice")
    assert record is not None and verify_password("A-brand-new-pass-99", record.password_hash)
    assert store.update("ghost", disabled=True) is None
