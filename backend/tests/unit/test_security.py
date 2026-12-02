"""Unit tests for GitHub signature verification."""

import hashlib
import hmac

from pydantic import SecretStr

from app.core.security import verify_github_signature


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_valid_signature_is_accepted() -> None:
    body = b'{"a": 1}'
    assert verify_github_signature(SecretStr("s3cret"), body, sign(body, "s3cret")) is True


def test_wrong_secret_is_rejected() -> None:
    body = b'{"a": 1}'
    assert verify_github_signature(SecretStr("s3cret"), body, sign(body, "other")) is False


def test_tampered_body_is_rejected() -> None:
    header = sign(b'{"a": 1}', "s3cret")
    assert verify_github_signature(SecretStr("s3cret"), b'{"a": 2}', header) is False


def test_missing_or_malformed_header_is_rejected() -> None:
    assert verify_github_signature(SecretStr("s3cret"), b"x", None) is False
    assert verify_github_signature(SecretStr("s3cret"), b"x", "md5=abc") is False


def test_missing_secret_is_rejected() -> None:
    body = b"x"
    assert verify_github_signature(None, body, sign(body, "s3cret")) is False
    assert verify_github_signature(SecretStr(""), body, sign(body, "")) is False
