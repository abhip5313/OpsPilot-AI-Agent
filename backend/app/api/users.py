"""User administration (role admin). Passwords are never returned."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from app.auth.deps import ActorDep
from app.auth.models import USERNAME_PATTERN, User, UserCreate, UserUpdate
from app.auth.passwords import hash_password
from app.auth.service import AuthService
from app.auth.store import LastAdminError, UserExistsError, UserStore
from app.core.audit import audit_event
from app.core.exceptions import AuthStoreError

router = APIRouter(prefix="/api/v1/users", tags=["users"])


def _store(request: Request) -> UserStore:
    return request.app.state.user_store


def _service(request: Request) -> AuthService:
    service = request.app.state.auth_service
    if service is None:
        raise HTTPException(status_code=404, detail="Login is not enabled")
    return service


StoreDep = Annotated[UserStore, Depends(_store)]
ServiceDep = Annotated[AuthService, Depends(_service)]
UsernamePath = Annotated[str, Path(pattern=USERNAME_PATTERN)]


@router.get("", response_model=list[User])
def list_users(store: StoreDep, _: ServiceDep) -> list[User]:
    """All users."""
    try:
        return store.list_users()
    except AuthStoreError:
        raise HTTPException(status_code=503, detail="The user database is not available") from None


@router.post("", response_model=User, status_code=201)
def create_user(body: UserCreate, service: ServiceDep, actor: ActorDep) -> User:
    """Create a user."""
    try:
        return service.create_user(body.username, body.password.get_secret_value(), body.role, actor or "unknown")
    except UserExistsError:
        raise HTTPException(status_code=409, detail="That user name is taken") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except AuthStoreError:
        raise HTTPException(status_code=503, detail="The user database is not available") from None


@router.patch("/{username}", response_model=User)
def update_user(username: UsernamePath, body: UserUpdate, store: StoreDep, _: ServiceDep, actor: ActorDep) -> User:
    """Change the role, disable or enable a user, or set a new password. The last active administrator is protected."""
    if body.role is None and body.disabled is None and body.password is None:
        raise HTTPException(status_code=422, detail="Nothing to change")
    try:
        changed = store.update(
            username,
            role=body.role,
            disabled=body.disabled,
            password_hash=hash_password(body.password.get_secret_value()) if body.password else None,
        )
    except LastAdminError:
        raise HTTPException(status_code=409, detail="There must be at least one active administrator") from None
    except AuthStoreError:
        raise HTTPException(status_code=503, detail="The user database is not available") from None
    if changed is None:
        raise HTTPException(status_code=404, detail="User not found")
    audit_event(
        "user_updated",
        actor=actor or "unknown",
        username=username,
        role=body.role.value if body.role else None,
        disabled=body.disabled,
        password_reset=body.password is not None,
    )
    return changed
