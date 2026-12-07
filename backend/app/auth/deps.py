"""FastAPI parts of the login: the check that runs before every call, and the name of the acting user."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.auth.models import Role, User, role_allows
from app.auth.policy import PUBLIC, required_role
from app.auth.service import AuthService
from app.core.audit import audit_event


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def authorize(request: Request) -> None:
    """Runs before every API call. With AUTH_ENABLED=false it does nothing."""
    if not request.app.state.settings.auth_enabled:
        return
    need = required_role(request.method, request.url.path)
    if need is PUBLIC:
        return
    service: AuthService | None = request.app.state.auth_service
    token = _bearer(request)
    user = service.user_for_token(token) if service is not None and token else None
    if user is None:
        raise HTTPException(status_code=401, detail="Login required", headers={"WWW-Authenticate": "Bearer"})
    if not role_allows(user.role, need):
        audit_event(
            "auth_denied", actor=user.username, role=user.role.value, needs=need.value, method=request.method, path=request.url.path
        )
        raise HTTPException(status_code=403, detail=f"This needs the role {need.value}")
    request.state.user = user


def current_user(request: Request) -> User | None:
    """The logged-in user, or None when login is switched off."""
    return getattr(request.state, "user", None)


def current_actor(request: Request) -> str | None:
    user = current_user(request)
    return user.username if user else None


ActorDep = Annotated[str | None, Depends(current_actor)]
UserDep = Annotated[User | None, Depends(current_user)]


def acting_as(claimed: str, actor: str | None) -> str:
    """With login on, the name in the request body is ignored: the logged-in user is the one who acts."""
    return actor if actor is not None else claimed
