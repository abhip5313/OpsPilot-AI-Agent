"""Data models of the security findings (what the API returns)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

FindingSeverity = Literal["critical", "high", "medium", "low", "unknown"]
FindingKind = Literal["vulnerability", "secret", "misconfiguration"]

# The order of the list: the worst first.
SEVERITY_ORDER: tuple[FindingSeverity, ...] = ("critical", "high", "medium", "low", "unknown")


class Finding(BaseModel):
    """One finding. A secret finding NEVER carries the secret itself: only the rule, the file and the line."""

    id: str
    report: str
    kind: FindingKind
    severity: FindingSeverity
    rule_id: str  # CVE number, secret rule or misconfiguration check
    title: str
    target: str  # the file or the image layer where it was found
    package: str | None = None
    installed_version: str | None = None
    fixed_version: str | None = None
    fixable: bool = False
    line: int | None = None
    message: str | None = None
    resolution: str | None = None
    url: str | None = None


class SeverityCounts(BaseModel):
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    unknown: int = 0


class KindCounts(BaseModel):
    vulnerability: int = 0
    secret: int = 0
    misconfiguration: int = 0


class ReportInfo(BaseModel):
    """One report file."""

    name: str
    artifact: str | None = None  # what was scanned, as Trivy names it (a folder, an image)
    artifact_type: str | None = None
    scanned_at: datetime | None = None
    modified_at: datetime
    size_bytes: int
    findings: int
    fixable: int
    by_severity: SeverityCounts
    by_kind: KindCounts
    truncated: bool = False  # more findings than SECURITY_MAX_FINDINGS_PER_REPORT: the rest is not shown


class ReportError(BaseModel):
    """A file that could not be used. The reason never contains the content of the file."""

    name: str
    reason: str


class ReportList(BaseModel):
    directory_exists: bool
    reports: list[ReportInfo]
    errors: list[ReportError] = Field(default_factory=list)


class SecuritySummary(BaseModel):
    generated_at: datetime
    directory_exists: bool
    reports: int
    findings: int
    fixable: int
    by_severity: SeverityCounts
    by_kind: KindCounts
    newest_scan: datetime | None = None
    errors: int = 0


class FindingPage(BaseModel):
    total: int
    count: int
    items: list[Finding]
