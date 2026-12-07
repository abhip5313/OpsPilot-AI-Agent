"""Login, token checking, password change and the first administrator."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from app.auth.models import Role, User, check_password_rules
from app.auth.passwords import hash_password, spend_time_like_a_check, verify_password
from app.auth.store import UserExistsError, UserStore
from app.auth.tokens import issue_token, read_token
from app.core.audit import audit_event

MAX_TRACKED_NAMES = 5000


class InvalidCredentialsError(Exception):
    """Wrong user name or password (the same answer for both, and for a disabled user)."""


class LockedOutError(Exception):
    """Too many failed logins for this user name."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("locked")
        self.retry_after_seconds = retry_after_seconds


@dataclass
class _Failures:
    count: int = 0
    first_at: float = 0.0
    locked_until: float = 0.0


@dataclass(frozen=True)
class LoginResult:
    token: str
    expires_at: datetime
    user: User


class AuthService:
    """All the rules of logging in. The clock can be replaced in tests."""

    def __init__(
        self,
        store: UserStore,
        secret: str,
        token_minutes: int = 60,
        max_failures: int = 5,
        lockout_seconds: int = 300,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._secret = secret
        self._token_minutes = token_minutes
        self._max_failures = max_failures
        self._lockout_seconds = lockout_seconds
        self._clock = clock
        self._failures: dict[str, _Failures] = {}
        self._lock = threading.Lock()

    # ---- login ----

    def login(self, username: str, password: str) -> LoginResult:
        """Raises InvalidCredentialsError or LockedOutError. Every outcome is written to the audit log."""
        name = username.strip().lower()
        self._check_not_locked(name)
        record = self._store.get_record(name)
        if record is None:
            spend_time_like_a_check(password)
            self._fail(name, "unknown_user")
        assert record is not None  # _fail always raises
        if not verify_password(password, record.password_hash):
            self._fail(name, "wrong_password")
        if record.user.disabled:
            self._fail(name, "disabled_user")
        self._forget_failures(name)
        self._store.touch_login(record.user.id)
        token, expires = issue_token(self._secret, record.user.id, record.user.username, self._token_minutes)
        audit_event("auth_login_succeeded", actor=record.user.username, role=record.user.role.value)
        return LoginResult(token, expires, record.user)

    def _check_not_locked(self, name: str) -> None:
        with self._lock:
            entry = self._failures.get(name)
            if entry and entry.locked_until > self._clock():
                remaining = int(entry.locked_until - self._clock()) + 1
                audit_event("auth_login_locked", username=_safe_name(name))
                raise LockedOutError(remaining)

    def _fail(self, name: str, reason: str) -> None:
        now = self._clock()
        with self._lock:
            if len(self._failures) >= MAX_TRACKED_NAMES:
                self._failures = {k: v for k, v in self._failures.items() if v.locked_until > now}
            entry = self._failures.setdefault(name, _Failures(first_at=now))
            if now - entry.first_at > self._lockout_seconds:
                entry.count, entry.first_at = 0, now
            entry.count += 1
            if entry.count >= self._max_failures:
                entry.locked_until = now + self._lockout_seconds
                entry.count = 0
        audit_event("auth_login_failed", username=_safe_name(name), reason=reason)
        raise InvalidCredentialsError

    def _forget_failures(self, name: str) -> None:
        with self._lock:
            self._failures.pop(name, None)

    # ---- tokens ----

    def user_for_token(self, token: str) -> User | None:
        """The active user of a valid token, or None. The role comes from the database, not from the token."""
        claims = read_token(self._secret, token)
        if claims is None:
            return None
        user = self._store.get_by_id(claims["sub"])
        if user is None or user.disabled:
            return None
        return user

    # ---- passwords and users ----

    def change_password(self, user: User, current: str, new: str) -> bool:
        """False if the current password is wrong. Raises ValueError if the new one is not acceptable."""
        record = self._store.get_record(user.username)
        if record is None or not verify_password(current, record.password_hash):
            audit_event("auth_password_change_failed", actor=user.username)
            return False
        check_password_rules(new, user.username)
        self._store.update(user.username, password_hash=hash_password(new))
        audit_event("auth_password_changed", actor=user.username)
        return True

    def create_user(self, username: str, password: str, role: Role, actor: str) -> User:
        """Raises UserExistsError or ValueError (password rules)."""
        check_password_rules(password, username)
        user = self._store.create(username, hash_password(password), role)
        audit_event("user_created", actor=actor, username=username, role=role.value)
        return user

    def bootstrap_admin(self, username: str, password: str) -> bool:
        """Create the first administrator if there is no user yet. True if it was created."""
        if self._store.count() > 0:
            return False
        try:
            self.create_user(username, password, Role.ADMIN, actor="bootstrap")
        except UserExistsError:
            return False
        return True


def _safe_name(name: str) -> str:
    """A user name for the audit log: only if it looks like one (a mistyped password must not be logged)."""
    return name if len(name) <= 40 and name.replace(".", "").replace("_", "").replace("-", "").isalnum() else "(invalid)"
