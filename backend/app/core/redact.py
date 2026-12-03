"""Remove likely secrets from text before it reaches API responses or the LLM."""

import re

REDACTED = "[REDACTED]"
MAX_LINE_CHARS = 1000

_BEARER = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{8,}")
_KEY_VALUE = re.compile(
    r"(?i)\b([a-z0-9_.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|authorization))\b"
    r"([\"']?\s*[=:]\s*)"
    r"(\"[^\"]*\"|'[^']*'|\S+)"
)
_TOKEN_SHAPES = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
)


def redact_secrets(text: str) -> str:
    """Replace values that look like passwords, tokens or keys with [REDACTED]."""
    text = _BEARER.sub(REDACTED, text)
    text = _KEY_VALUE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    for pattern in _TOKEN_SHAPES:
        text = pattern.sub(REDACTED, text)
    return text


def sanitize_log_line(line: str) -> str:
    """Cut a log line to a safe length, then redact secrets."""
    return redact_secrets(line[:MAX_LINE_CHARS])