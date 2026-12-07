"""Login API. With AUTH_ENABLED=false the login and the profile answer 404 and /auth/status says so."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from app.auth.deps import UserDep
from app.auth.models import AuthStatus, LoginRequest, PasswordChange, TokenResponse, User
from app.auth.service import AuthService, InvalidCredentialsError, LockedOutError
from app.core.exceptions import AuthStoreError

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def get_auth_service(request: Request) -> AuthService:
    service = request.app.state.auth_service
    if service is None:
        raise HTTPException(status_code=404, detail="Login is not enabled")
    return service


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


@router.get("/status", response_model=AuthStatus)
def auth_status(request: Request) -> AuthStatus:
    """Tells a client (the dashboard) whether it has to log in."""
    return AuthStatus(enabled=bool(request.app.state.settings.auth_enabled))


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, service: AuthServiceDep) -> TokenResponse | JSONResponse:
    """Exchange a user name and password for a token. The same answer for a wrong name, a wrong password and a disabled user."""
    try:
        result = service.login(body.username, body.password.get_secret_value())
    except InvalidCredentialsError:
        raise HTTPException(status_code=401, detail="Invalid user name or password") from None
    except LockedOutError as exc:
        raise HTTPException(
            status_code=429,
            detail="Too many failed logins. Try again later.",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from None
    except AuthStoreError:
        raise HTTPException(status_code=503, detail="The user database is not available") from None
    return TokenResponse(access_token=result.token, expires_at=result.expires_at, user=result.user)


@router.get("/me", response_model=User)
def me(user: UserDep) -> User:
    """The logged-in user."""
    if user is None:
        raise HTTPException(status_code=404, detail="Login is not enabled")
    return user


@router.post("/password", status_code=204)
def change_password(body: PasswordChange, user: UserDep, service: AuthServiceDep) -> None:
    """Change your own password."""
    if user is None:
        raise HTTPException(status_code=404, detail="Login is not enabled")
    try:
        done = service.change_password(user, body.current_password.get_secret_value(), body.new_password.get_secret_value())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except AuthStoreError:
        raise HTTPException(status_code=503, detail="The user database is not available") from None
    if not done:
        raise HTTPException(status_code=403, detail="The current password is wrong")
