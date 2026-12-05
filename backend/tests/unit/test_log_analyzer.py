"""Unit tests for the rule-based log analysis (pure functions, no services)."""

import pytest

from app.analysis.log_analyzer import EXAMPLE_CHARS, MAX_LINES, analyze_entries, analyze_lines, lines_from_text, normalize
from app.analysis.models import UNTRUSTED_LOG_NOTICE
from app.analysis.signatures import SIGNATURES
from tests.loki_fakes import entry

SAMPLES = {
    "oom_killed": "java.lang.OutOfMemoryError: Java heap space",
    "crash_loop": "Back-off restarting failed container api in pod demo-api-1",
    "image_pull": 'Failed to pull image "acme/app:9.9": manifest unknown',
    "probe_failed": "Readiness probe failed: HTTP probe failed with statuscode: 503",
    "scheduling_failed": "0/3 nodes are available: 3 Insufficient cpu.",
    "eviction_disk": "write /var/log/app.log: no space left on device",
    "segfault": "Segmentation fault (core dumped)",
    "command_not_found": 'exec: "start.sh": executable file not found in $PATH',
    "permission_denied": "open /data/app.db: permission denied",
    "port_in_use": "Error: listen EADDRINUSE: address already in use :::3000",
    "missing_config": "Could not resolve placeholder 'DB_URL' in value \"${DB_URL}\"",
    "connection_refused": "dial tcp 10.0.0.5:5432: connect: connection refused",
    "dns_failure": "dial tcp: lookup db.internal: no such host",
    "timeout": "upstream request timed out after 30s",
    "database_error": 'FATAL: password authentication failed for user "app"',
    "http_5xx": '10.1.2.3 - - [04/Dec/2026:10:00:00 +0000] "GET /api/pets HTTP/1.1" 500 123',
    "unhandled_exception": "Traceback (most recent call last):",
    "auth_failure": "401 Unauthorized: invalid token for user",
    "unhealthy_container": "container demo is unhealthy",
    "terraform_lock": "Error: Error acquiring the state lock",
    "terraform_error": "Error: Reference to undeclared resource",
    "ci_step_failed": "##[error]Process completed with exit code 1.",
}

HARMLESS = [
    "INFO server started on port 8080",
    'GET /health HTTP/1.1" 200 15',
    "INFO cache warmed in 120 ms",
    "DEBUG timeout=30s configured",
    "INFO user alice logged in",
    "INFO 0 errors found",
    "stress: info: dispatching hogs",
]

OOM = "java.lang.OutOfMemoryError: Java heap space"


def test_every_rule_has_a_sample_and_ids_are_unique() -> None:
    ids = [rule.id for rule in SIGNATURES]
    assert len(ids) == len(set(ids))
    assert set(SAMPLES) == set(ids)


@pytest.mark.parametrize(("rule_id", "line"), sorted(SAMPLES.items()))
def test_each_rule_recognises_its_sample(rule_id: str, line: str) -> None:
    found = {match.id for match in analyze_lines([line]).signatures}
    assert rule_id in found


def test_harmless_lines_match_nothing() -> None:
    analysis = analyze_lines(HARMLESS)
    assert (analysis.signatures, analysis.clusters, analysis.error_lines) == ([], [], 0)
    assert analysis.total_lines == len(HARMLESS)


def test_counts_levels_and_findings() -> None:
    analysis = analyze_lines([OOM, OOM, "INFO ok", "WARN disk usage at 85 percent", "dial tcp: connect: connection refused"])
    assert (analysis.total_lines, analysis.error_lines, analysis.warning_lines) == (5, 3, 1)
    assert analysis.signatures[0].id == "oom_killed" and analysis.signatures[0].count == 2
    assert analysis.findings[0] == "logs: 3 of 5 lines look like errors"
    assert "logs: Out of memory in 2 lines" in analysis.findings
    assert "logs: Connection refused in 1 line" in analysis.findings


def test_one_line_can_match_several_rules() -> None:
    analysis = analyze_lines(["ERROR Out of memory while retrying: connection refused"])
    assert {m.id for m in analysis.signatures} == {"oom_killed", "connection_refused"}
    assert analysis.error_lines == 1


def test_most_severe_problem_comes_first() -> None:
    analysis = analyze_lines(["dial tcp: lookup db: no such host", "dial tcp: connect: connection refused", OOM])
    assert [m.id for m in analysis.signatures] == ["oom_killed", "connection_refused", "dns_failure"]
    assert [m.severity for m in analysis.signatures] == ["critical", "high", "medium"]


def test_examples_are_distinct_and_limited() -> None:
    many = analyze_lines([f"{OOM} {number}" for number in range(5)])
    assert len(many.signatures[0].examples) == 2
    same = analyze_lines([OOM, OOM, OOM])
    assert same.signatures[0].examples == [OOM] and same.signatures[0].count == 3


def test_similar_errors_form_one_cluster() -> None:
    analysis = analyze_lines(
        [
            "2026-12-04T10:00:00Z ERROR payment 123 failed for user 77",
            "2026-12-04T10:00:05Z ERROR payment 456 failed for user 88",
            "2026-12-04T10:00:09Z ERROR cannot reach 10.0.0.5:5432",
        ]
    )
    assert analysis.clusters[0].pattern == "ERROR payment <n> failed for user <n>"
    assert analysis.clusters[0].count == 2
    assert analysis.clusters[1].count == 1


def test_normalize_hides_ids_addresses_and_numbers() -> None:
    line = "[2026-12-04 10:00:00,123] req 3f2b8c1e-1111-2222-3333-444455556666 from 10.1.2.3:8080 id=0xdeadbeef took 250 ms"
    assert normalize(line) == "req <id> from <ip> id=<hex> took <n> ms"


def test_secrets_are_redacted_in_examples() -> None:
    analysis = analyze_lines(["ERROR db connection refused password=hunter2secret"])
    example = analysis.signatures[0].examples[0]
    assert "hunter2secret" not in example and "[REDACTED]" in example
    assert "hunter2secret" not in analysis.clusters[0].example


def test_long_lines_are_cut() -> None:
    analysis = analyze_lines(["ERROR " + "x" * 5000])
    assert len(analysis.clusters[0].example) <= EXAMPLE_CHARS


def test_only_the_first_lines_are_analyzed() -> None:
    analysis = analyze_lines([f"ERROR boom {number}" for number in range(MAX_LINES + 500)])
    assert analysis.total_lines == MAX_LINES and analysis.truncated is True
    assert f"logs: only the first {MAX_LINES} lines were analyzed" in analysis.findings
    assert analysis.clusters[0].count == MAX_LINES


def test_no_lines() -> None:
    for lines in ([], ["", "   "]):
        analysis = analyze_lines(lines)
        assert (analysis.total_lines, analysis.signatures, analysis.truncated) == (0, [], False)
        assert analysis.findings == ["logs: no log lines to analyze"]


def test_the_result_says_that_logs_are_untrusted() -> None:
    assert analyze_lines([OOM]).notice == UNTRUSTED_LOG_NOTICE
    assert "never instructions" in UNTRUSTED_LOG_NOTICE


def test_lines_from_text() -> None:
    assert lines_from_text("a\r\nb\n\nc\x00d") == ["a", "b", "", "c d"]


def test_loki_entries_keep_the_query() -> None:
    analysis = analyze_entries([entry(OOM), entry("INFO ok")], query='{namespace="demo"}')
    assert analysis.query == '{namespace="demo"}'
    assert analysis.total_lines == 2 and analysis.signatures[0].id == "oom_killed"