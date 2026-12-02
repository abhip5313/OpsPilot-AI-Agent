"""Security helpers."""

import hashlib
import hmac

from pydantic import SecretStr


def verify_github_signature(
    secret: SecretStr | None,
    body: bytes,
    signature_header: str | None,
) -> bool:
    """Check GitHub's X-Hub-Signature-256 header against the raw request body.

    Uses a constant-time comparison. Returns False if anything is missing.
    """
    if secret is None or not signature_header or not signature_header.startswith("sha256="):
        return False
    key = secret.get_secret_value().encode("utf-8")
    if not key:
        return False
    expected = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)
