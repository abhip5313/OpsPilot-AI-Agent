"""Reads the Trivy reports from one folder and answers the questions of the Security page. Read-only.

Rules that keep this safe:
- Only files named like <letters, digits, . _ ->.json that sit DIRECTLY in the folder are read. A link (symlink), a
  sub-folder or any other file is ignored, so a file can not point outside the folder.
- A file bigger than SECURITY_MAX_REPORT_MB is not read. Only the newest SECURITY_MAX_REPORTS files are used.
- One broken file never hides the others: it is listed with a short reason (never with its content).
- The files are parsed again only when they change, and the result is shared for SECURITY_CACHE_SECONDS.
"""

import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app.core.exceptions import SecurityReportError
from app.security.models import (
    SEVERITY_ORDER,
    Finding,
    FindingKind,
    FindingPage,
    FindingSeverity,
    KindCounts,
    ReportError,
    ReportInfo,
    ReportList,
    SecuritySummary,
    SeverityCounts,
)
from app.security.trivy import ParsedReport, ReportFormatError, parse_trivy_report

logger = logging.getLogger("opspilot.security")

REPORT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.json$")
_RANK = {name: index for index, name in enumerate(SEVERITY_ORDER)}


@dataclass
class _Snapshot:
    exists: bool = False
    reports: list[ReportInfo] = field(default_factory=list)
    errors: list[ReportError] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)  # sorted: worst first


class SecurityReportService:
    """The Trivy reports of one folder."""

    def __init__(
        self,
        directory: str | Path,
        *,
        max_report_bytes: int = 20 * 1024 * 1024,
        max_reports: int = 30,
        max_findings_per_report: int = 5000,
        cache_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._directory = Path(directory)
        self._max_bytes = max_report_bytes
        self._max_reports = max_reports
        self._max_findings = max_findings_per_report
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._snapshot = _Snapshot()
        self._loaded_at: float | None = None
        # file name -> ((modified time, size), parsed report): a file is parsed again only when it changed
        self._parsed: dict[str, tuple[tuple[int, int], ParsedReport]] = {}

    # ---- reading the folder ----

    def _snapshot_now(self) -> _Snapshot:
        with self._lock:
            now = self._clock()
            if self._loaded_at is not None and now - self._loaded_at < self._cache_seconds:
                return self._snapshot
            self._snapshot = self._load()
            self._loaded_at = now
            return self._snapshot

    def _load(self) -> _Snapshot:
        try:
            if not self._directory.is_dir():
                self._parsed.clear()
                return _Snapshot(exists=False)
            entries = []
            with os.scandir(self._directory) as scan:
                for entry in scan:
                    if REPORT_NAME.match(entry.name) and entry.is_file(follow_symlinks=False):
                        entries.append((entry.name, entry.stat(follow_symlinks=False)))
        except OSError as exc:
            logger.warning("The security report folder can not be read (%s)", type(exc).__name__)
            raise SecurityReportError("The security report folder can not be read") from exc

        entries.sort(key=lambda item: (item[1].st_mtime_ns, item[0]), reverse=True)
        snapshot = _Snapshot(exists=True)
        for name, stat in entries[self._max_reports :]:
            snapshot.errors.append(ReportError(name=name, reason=f"skipped: only the newest {self._max_reports} reports are read"))
        kept = entries[: self._max_reports]
        for gone in set(self._parsed) - {name for name, _ in kept}:
            del self._parsed[gone]

        for name, stat in kept:
            if stat.st_size > self._max_bytes:
                snapshot.errors.append(ReportError(name=name, reason="skipped: the file is bigger than SECURITY_MAX_REPORT_MB"))
                continue
            key = (stat.st_mtime_ns, stat.st_size)
            cached = self._parsed.get(name)
            if cached is not None and cached[0] == key:
                parsed = cached[1]
            else:
                try:
                    parsed = self._parse_file(name)
                except ReportFormatError as exc:
                    snapshot.errors.append(ReportError(name=name, reason=str(exc)))
                    continue
                except (OSError, ValueError, RecursionError):
                    snapshot.errors.append(ReportError(name=name, reason="the file can not be read or is not valid JSON"))
                    continue
                self._parsed[name] = (key, parsed)
            snapshot.reports.append(
                ReportInfo(
                    name=name,
                    artifact=parsed.artifact,
                    artifact_type=parsed.artifact_type,
                    scanned_at=parsed.scanned_at,
                    modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
                    size_bytes=stat.st_size,
                    findings=len(parsed.findings),
                    fixable=parsed.fixable(),
                    by_severity=parsed.by_severity(),
                    by_kind=parsed.by_kind(),
                    truncated=parsed.truncated,
                )
            )
            snapshot.findings.extend(parsed.findings)
        snapshot.findings.sort(key=lambda f: (_RANK[f.severity], not f.fixable, f.kind, f.report, f.target, f.rule_id))
        return snapshot

    def _parse_file(self, name: str) -> ParsedReport:
        with open(self._directory / name, "rb") as handle:
            raw = handle.read(self._max_bytes + 1)
        if len(raw) > self._max_bytes:
            raise ReportFormatError("the file is bigger than SECURITY_MAX_REPORT_MB")
        return parse_trivy_report(name, json.loads(raw), self._max_findings)

    # ---- questions ----

    def reports(self) -> ReportList:
        snapshot = self._snapshot_now()
        return ReportList(directory_exists=snapshot.exists, reports=snapshot.reports, errors=snapshot.errors)

    def summary(self) -> SecuritySummary:
        snapshot = self._snapshot_now()
        by_severity = SeverityCounts()
        by_kind = KindCounts()
        for finding in snapshot.findings:
            setattr(by_severity, finding.severity, getattr(by_severity, finding.severity) + 1)
            setattr(by_kind, finding.kind, getattr(by_kind, finding.kind) + 1)
        scans = [report.scanned_at or report.modified_at for report in snapshot.reports]
        return SecuritySummary(
            generated_at=datetime.now(timezone.utc),
            directory_exists=snapshot.exists,
            reports=len(snapshot.reports),
            findings=len(snapshot.findings),
            fixable=sum(1 for finding in snapshot.findings if finding.fixable),
            by_severity=by_severity,
            by_kind=by_kind,
            newest_scan=max(scans) if scans else None,
            errors=len(snapshot.errors),
        )

    def findings(
        self,
        *,
        severity: FindingSeverity | None = None,
        kind: FindingKind | None = None,
        report: str | None = None,
        fixable: bool | None = None,
        text: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> FindingPage:
        wanted = text.lower() if text else None
        matches = [
            finding
            for finding in self._snapshot_now().findings
            if (severity is None or finding.severity == severity)
            and (kind is None or finding.kind == kind)
            and (report is None or finding.report == report)
            and (fixable is None or finding.fixable == fixable)
            and (
                wanted is None
                or wanted in finding.rule_id.lower()
                or wanted in finding.title.lower()
                or wanted in finding.target.lower()
                or wanted in (finding.package or "").lower()
            )
        ]
        page = matches[offset : offset + limit]
        return FindingPage(total=len(matches), count=len(page), items=page)
