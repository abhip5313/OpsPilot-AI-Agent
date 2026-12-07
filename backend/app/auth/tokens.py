"""Signed access tokens (JWT, HS256). A token holds who the user is; the role is always read from the database
again, so disabling a user or changing a role works at once."""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

ISSUER = "opspilot"
AUDIENCE = "opspilot-api"
ALGORITHM = "HS256"
MIN_SECRET_CHARS = 32


def issue_token(secret: str, user_id: str, username: str, minutes: int, now: datetime | None = None) -> tuple[str, datetime]:
    """Return the token and the time it stops being valid."""
    issued = now or datetime.now(timezone.utc)
    expires = issued + timedelta(minutes=minutes)
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": user_id,
        "name": username,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM), expires


def read_token(secret: str, token: str) -> dict[str, Any] | None:
    """The claims of a valid token, or None (bad signature, expired, wrong audience, wrong algorithm, malformed)."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],  # never trust the algorithm named inside the token
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.PyJWTError:
        return None
    return claims if isinstance(claims.get("sub"), str) else None
