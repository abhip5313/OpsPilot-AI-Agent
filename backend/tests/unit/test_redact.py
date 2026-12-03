"""Unit tests for secret redaction."""

from app.core.redact import MAX_LINE_CHARS, REDACTED, redact_secrets, sanitize_log_line


def test_normal_line_is_unchanged() -> None:
    line = "2026-12-02T10:00:00Z INFO Tomcat started on port 8080"
    assert redact_secrets(line) == line


def test_key_value_secrets_are_redacted() -> None:
    assert redact_secrets("heartbeat password=hunter2") == f"heartbeat password={REDACTED}"
    assert redact_secrets("token: abc123") == f"token: {REDACTED}"
    assert "hunter2" not in redact_secrets('config {"password": "hunter2", "user": "bob"}')


def test_env_style_names_are_redacted() -> None:
    assert redact_secrets("DB_PASSWORD=supersecret") == f"DB_PASSWORD={REDACTED}"


def test_bearer_token_is_redacted() -> None:
    result = redact_secrets("Authorization: Bearer abcdefghijklmnop")
    assert "abcdefghijklmnop" not in result


def test_known_token_shapes_are_redacted() -> None:
    assert redact_secrets("key AKIAABCDEFGHIJKLMNOP leaked") == f"key {REDACTED} leaked"
    assert redact_secrets("ghp_" + "a" * 30) == REDACTED


def test_similar_names_are_not_redacted() -> None:
    assert redact_secrets("token_count=5") == "token_count=5"


def test_long_line_is_truncated() -> None:
    assert len(sanitize_log_line("x" * 5000)) == MAX_LINE_CHARS