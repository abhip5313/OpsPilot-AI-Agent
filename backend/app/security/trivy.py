"""Turn the JSON of one Trivy report (trivy ... --format json) into findings.

Trivy writes a list "Results"; every result has a Target and up to three lists:
Vulnerabilities, Misconfigurations and Secrets. Nothing in the file is trusted: every text is cut to a safe length,
cleaned of control characters and redacted, a link must be http(s), and the matched text of a secret is never read.
"""

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

from app.core.redact import redact_secrets
from app.security.models import Finding, FindingKind, FindingSeverity, KindCounts, SeverityCounts

SUPPORTED_SCHEMA = 2
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SEVERITIES: dict[str, FindingSeverity] = {
    "CRITICAL": "critical",
    "HIGH": "high",
    "MEDIUM": "medium",
    "LOW": "low",
}


class ReportFormatError(ValueError):
    """The file is JSON but not a Trivy report that OpsPilot understands. The message is safe to show."""


class ParsedReport:
    """The result of parsing one report."""

    def __init__(
        self,
        artifact: str | None,
        artifact_type: str | None,
        scanned_at: datetime | None,
        findings: list[Finding],
        truncated: bool,
    ) -> None:
        self.artifact = artifact
        self.artifact_type = artifact_type
        self.scanned_at = scanned_at
        self.findings = findings
        self.truncated = truncated

    def by_severity(self) -> SeverityCounts:
        counts = SeverityCounts()
        for finding in self.findings:
            setattr(counts, finding.severity, getattr(counts, finding.severity) + 1)
        return counts

    def by_kind(self) -> KindCounts:
        counts = KindCounts()
        for finding in self.findings:
            setattr(counts, finding.kind, getattr(counts, finding.kind) + 1)
        return counts

    def fixable(self) -> int:
        return sum(1 for finding in self.findings if finding.fixable)


def _text(value: Any, limit: int) -> str | None:
    """A short, clean, redacted text, or None if the value is not a usable string."""
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL.sub(" ", value).strip()
    if not cleaned:
        return None
    return redact_secrets(cleaned[:limit])


def _url(value: Any) -> str | None:
    text = _text(value, 300)
    if text is None or not re.match(r"^https?://[^\s<>\"']+$", text):
        return None
    return text


def _line(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 10_000_000 else None


def _severity(value: Any) -> FindingSeverity:
    return _SEVERITIES.get(str(value).upper(), "unknown") if isinstance(value, str) else "unknown"


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _finding_id(*parts: object) -> str:
    return hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:16]


def _dicts(value: Any) -> list[dict[str, Any]]:
    """The dictionaries of a list. Trivy writes null for an empty list; anything else is ignored."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _vulnerability(report: str, target: str, item: dict[str, Any]) -> Finding | None:
    rule_id = _text(item.get("VulnerabilityID"), 80)
    if rule_id is None:
        return None
    package = _text(item.get("PkgName"), 200)
    installed = _text(item.get("InstalledVersion"), 100)
    fixed = _text(item.get("FixedVersion"), 200)
    return Finding(
        id=_finding_id(report, "vulnerability", target, rule_id, package, installed),
        report=report,
        kind="vulnerability",
        severity=_severity(item.get("Severity")),
        rule_id=rule_id,
        title=_text(item.get("Title"), 300) or rule_id,
        target=target,
        package=package,
        installed_version=installed,
        fixed_version=fixed,
        fixable=fixed is not None,
        url=_url(item.get("PrimaryURL")),
    )


def _misconfiguration(report: str, target: str, item: dict[str, Any]) -> Finding | None:
    if str(item.get("Status", "FAIL")).upper() == "PASS":
        return None
    rule_id = _text(item.get("ID"), 80) or _text(item.get("AVDID"), 80)
    if rule_id is None:
        return None
    cause = item.get("CauseMetadata")
    line = _line(cause.get("StartLine")) if isinstance(cause, dict) else None
    return Finding(
        id=_finding_id(report, "misconfiguration", target, rule_id, line),
        report=report,
        kind="misconfiguration",
        severity=_severity(item.get("Severity")),
        rule_id=rule_id,
        title=_text(item.get("Title"), 300) or rule_id,
        target=target,
        line=line,
        message=_text(item.get("Message"), 500),
        resolution=_text(item.get("Resolution"), 500),
        url=_url(item.get("PrimaryURL")),
    )


def _secret(report: str, target: str, item: dict[str, Any]) -> Finding | None:
    """A secret is reported by rule, file and line. The fields Match and Code are never read."""
    rule_id = _text(item.get("RuleID"), 80)
    if rule_id is None:
        return None
    line = _line(item.get("StartLine"))
    return Finding(
        id=_finding_id(report, "secret", target, rule_id, line),
        report=report,
        kind="secret",
        severity=_severity(item.get("Severity")),
        rule_id=rule_id,
        title=_text(item.get("Title"), 300) or rule_id,
        target=target,
        line=line,
    )


def parse_trivy_report(report: str, data: Any, max_findings: int) -> ParsedReport:
    """Parse one decoded report. Raises ReportFormatError if it is not a Trivy report of schema 2."""
    if not isinstance(data, dict):
        raise ReportFormatError("not a Trivy report (the top level is not an object)")
    schema = data.get("SchemaVersion")
    if schema is not None and schema != SUPPORTED_SCHEMA:
        raise ReportFormatError(f"unsupported report schema {_text(str(schema), 20)}")
    if "Results" not in data and "ArtifactName" not in data:
        raise ReportFormatError("not a Trivy report (no ArtifactName and no Results)")

    findings: list[Finding] = []
    seen: set[str] = set()
    truncated = False
    for result in _dicts(data.get("Results")):
        target = _text(result.get("Target"), 300) or "unknown"
        groups: tuple[tuple[str, FindingKind], ...] = (
            ("Vulnerabilities", "vulnerability"),
            ("Misconfigurations", "misconfiguration"),
            ("Secrets", "secret"),
        )
        for key, kind in groups:
            for item in _dicts(result.get(key)):
                if kind == "vulnerability":
                    finding = _vulnerability(report, target, item)
                elif kind == "misconfiguration":
                    finding = _misconfiguration(report, target, item)
                else:
                    finding = _secret(report, target, item)
                if finding is None or finding.id in seen:
                    continue
                if len(findings) >= max_findings:
                    truncated = True
                    continue
                seen.add(finding.id)
                findings.append(finding)
    return ParsedReport(
        artifact=_text(data.get("ArtifactName"), 300),
        artifact_type=_text(data.get("ArtifactType"), 60),
        scanned_at=_when(data.get("CreatedAt")),
        findings=findings,
        truncated=truncated,
    )
