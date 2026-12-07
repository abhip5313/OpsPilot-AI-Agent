"""Users, roles and the shapes of the login API."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, SecretStr, StringConstraints, field_validator

USERNAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{1,39}$"  # also a valid "person" of the approval and execution records
MIN_PASSWORD_CHARS = 12
MAX_PASSWORD_CHARS = 128

Username = Annotated[str, StringConstraints(strip_whitespace=True, pattern=USERNAME_PATTERN)]


class Role(StrEnum):
    """From least to most power. A role may do everything the roles before it may do."""

    VIEWER = "viewer"  # read everything except the audit log
    OPERATOR = "operator"  # chat, analysis, ask for an approval, verify, acknowledge alerts, notes
    APPROVER = "approver"  # approve or reject, dry run and execute an approved change
    ADMIN = "admin"  # users, clusters and applications


_RANK = {Role.VIEWER: 1, Role.OPERATOR: 2, Role.APPROVER: 3, Role.ADMIN: 4}


def role_allows(have: Role, need: Role) -> bool:
    """True if a user with the role `have` may do what the role `need` is for."""
    return _RANK[have] >= _RANK[need]


def check_password_rules(password: str, username: str | None = None) -> str:
    """Return the password if it is acceptable, otherwise raise ValueError (the message is safe to show)."""
    if not MIN_PASSWORD_CHARS <= len(password) <= MAX_PASSWORD_CHARS:
        raise ValueError(f"The password must have {MIN_PASSWORD_CHARS} to {MAX_PASSWORD_CHARS} characters")
    if len(set(password)) < 5:
        raise ValueError("The password is too simple")
    if username and username.lower() in password.lower():
        raise ValueError("The password must not contain the user name")
    return password


class User(BaseModel):
    """A user as the API shows it (never the password or its hash)."""

    model_config = ConfigDict(frozen=True)

    id: str
    username: str
    role: Role
    disabled: bool
    created_at: datetime
    last_login_at: datetime | None = None


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    password: SecretStr
    role: Role = Role.VIEWER

    @field_validator("password")
    @classmethod
    def _password_ok(cls, value: SecretStr, info: object) -> SecretStr:
        check_password_rules(value.get_secret_value())
        return value


class UserUpdate(BaseModel):
    """Change a user. Only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    role: Role | None = None
    disabled: bool | None = None
    password: SecretStr | None = None

    @field_validator("password")
    @classmethod
    def _password_ok(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            check_password_rules(value.get_secret_value())
        return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    password: SecretStr


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: SecretStr
    new_password: SecretStr

    @field_validator("new_password")
    @classmethod
    def _new_ok(cls, value: SecretStr) -> SecretStr:
        check_password_rules(value.get_secret_value())
        return value


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: User


class AuthStatus(BaseModel):
    """What a client may know before it logs in."""

    enabled: bool
