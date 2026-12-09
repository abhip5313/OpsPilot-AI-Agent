"""Parsing of Trivy JSON reports (Module 5, Step 53)."""

import json
from typing import Any

import pytest

from app.security.trivy import ReportFormatError, parse_trivy_report
from tests.security_fakes import FAKE_SECRET, misconfig_result, report, secret_result, vulnerability


def parse(data: Any, max_findings: int = 1000):
    return parse_trivy_report("r.json", data, max_findings)


def test_vulnerabilities_become_findings_with_severity_and_fix() -> None:
    parsed = parse(report())
    assert parsed.artifact == "opspilot-backend:ci" and parsed.artifact_type == "container_image"
    assert parsed.scanned_at is not None and parsed.scanned_at.year == 2026
    by_id = {f.rule_id: f for f in parsed.findings}
    assert by_id["CVE-2026-0001"].severity == "critical" and by_id["CVE-2026-0001"].fixable is True
    assert by_id["CVE-2026-0001"].fixed_version == "3.0.2" and by_id["CVE-2026-0001"].package == "openssl"
    assert by_id["CVE-2026-0002"].fixable is False and by_id["CVE-2026-0002"].fixed_version is None
    assert by_id["CVE-2026-0001"].url == "https://avd.aquasec.com/nvd/cve-2026-0001"
    assert parsed.by_severity().critical == 1 and parsed.by_severity().high == 1 and parsed.by_severity().medium == 1
    assert parsed.by_kind().vulnerability == 3 and parsed.fixable() == 2


def test_a_secret_is_reported_without_the_secret() -> None:
    parsed = parse(report(extra=[secret_result()]))
    secret = next(f for f in parsed.findings if f.kind == "secret")
    assert secret.rule_id == "aws-access-key-id" and secret.line == 3 and secret.target == "backend/.env.sample"
    assert secret.severity == "critical"
    assert FAKE_SECRET not in json.dumps([f.model_dump(mode="json") for f in parsed.findings])


def test_misconfigurations_keep_the_line_and_skip_passed_checks() -> None:
    parsed = parse(report(extra=[misconfig_result()]))
    found = [f for f in parsed.findings if f.kind == "misconfiguration"]
    assert [f.rule_id for f in found] == ["KSV014"]
    assert found[0].line == 21 and "readOnlyRootFilesystem" in (found[0].resolution or "")


def test_null_lists_and_an_empty_report_are_fine() -> None:
    assert parse({"SchemaVersion": 2, "ArtifactName": "x", "Results": None}).findings == []
    assert parse({"SchemaVersion": 2, "ArtifactName": "x"}).findings == []
    assert parse(report(vulns=[])).findings == []
    clean = {"SchemaVersion": 2, "ArtifactName": "x", "Results": [{"Target": "t", "Vulnerabilities": None}]}
    assert parse(clean).findings == []


@pytest.mark.parametrize(
    "data",
    [[], "text", 5, None, {"SchemaVersion": 1, "ArtifactName": "x"}, {"SchemaVersion": 3, "Results": []}, {"hello": "world"}],
)
def test_something_that_is_not_a_schema_2_report_is_refused(data: Any) -> None:
    with pytest.raises(ReportFormatError):
        parse(data)


def test_unknown_severity_and_odd_values_do_not_break_parsing() -> None:
    odd = [
        vulnerability("CVE-2026-1000", "SUPER-BAD"),
        {"VulnerabilityID": "CVE-2026-1001", "Severity": 7, "PkgName": ["x"], "InstalledVersion": None},
        {"PkgName": "no-id"},
        "not a dictionary",
    ]
    parsed = parse(report(vulns=odd))  # type: ignore[arg-type]
    assert {f.rule_id: f.severity for f in parsed.findings} == {"CVE-2026-1000": "unknown", "CVE-2026-1001": "unknown"}
    assert parsed.by_severity().unknown == 2


def test_texts_are_cut_cleaned_and_redacted_and_links_must_be_http() -> None:
    nasty = vulnerability("CVE-2026-2000", "LOW")
    nasty["Title"] = "x" * 5000 + "\x00\x1b[31m"
    nasty["PrimaryURL"] = "javascript:alert(1)"
    other = vulnerability("CVE-2026-2001", "LOW")
    other["Title"] = "leaked password=hunter2 in the title"
    parsed = parse(report(vulns=[nasty, other]))
    first, second = parsed.findings
    assert len(first.title) <= 300 and first.url is None
    assert "hunter2" not in second.title and "[REDACTED]" in second.title
    assert all("\x00" not in f.title and "\x1b" not in f.title for f in parsed.findings)


def test_the_same_finding_twice_is_kept_once_and_the_limit_cuts_the_rest() -> None:
    same = [vulnerability("CVE-2026-3000", "HIGH"), vulnerability("CVE-2026-3000", "HIGH")]
    assert len(parse(report(vulns=same)).findings) == 1
    many = [vulnerability(f"CVE-2026-{4000 + i}", "LOW") for i in range(10)]
    parsed = parse(report(vulns=many), max_findings=4)
    assert len(parsed.findings) == 4 and parsed.truncated is True
    assert parse(report(vulns=many), max_findings=10).truncated is False


def test_finding_ids_are_stable_and_differ_between_reports() -> None:
    a = parse_trivy_report("a.json", report(), 100).findings[0].id
    assert a == parse_trivy_report("a.json", report(), 100).findings[0].id
    assert a != parse_trivy_report("b.json", report(), 100).findings[0].id
