"""The folder reader of the security reports (Module 5, Step 53)."""

import os
from pathlib import Path

import pytest

from app.core.exceptions import SecurityReportError
from app.security.service import SecurityReportService
from tests.security_fakes import misconfig_result, report, secret_result, vulnerability, write


def service(directory: Path, **kwargs: object) -> SecurityReportService:
    return SecurityReportService(directory, cache_seconds=0, **kwargs)  # type: ignore[arg-type]


def test_a_missing_folder_is_not_an_error(tmp_path: Path) -> None:
    svc = service(tmp_path / "nope")
    assert svc.summary().directory_exists is False and svc.summary().findings == 0
    assert svc.reports().reports == [] and svc.findings().total == 0


def test_reports_are_read_counted_and_sorted_worst_first(tmp_path: Path) -> None:
    write(tmp_path, "backend-image.json", report("opspilot-backend:ci"))
    write(tmp_path, "repo-fs.json", report("/project", vulns=[], extra=[secret_result(), misconfig_result()]))
    svc = service(tmp_path)
    summary = svc.summary()
    assert summary.reports == 2 and summary.findings == 5 and summary.fixable == 2
    assert summary.by_severity.critical == 2 and summary.by_severity.high == 2 and summary.by_severity.medium == 1
    assert summary.by_kind.vulnerability == 3 and summary.by_kind.secret == 1 and summary.by_kind.misconfiguration == 1
    assert summary.newest_scan is not None
    items = svc.findings().items
    assert [f.severity for f in items] == ["critical", "critical", "high", "high", "medium"]
    assert [f.rule_id for f in items if f.severity == "high"] == ["KSV014", "CVE-2026-0002"]  # neither has a fix: by kind
    assert [f.rule_id for f in items if f.severity == "critical"][0] == "CVE-2026-0001"  # with a fix: before the secret
    names = {r.name: r for r in svc.reports().reports}
    assert names["backend-image.json"].artifact == "opspilot-backend:ci" and names["backend-image.json"].findings == 3


def test_a_broken_file_is_listed_with_a_reason_and_hides_nothing_else(tmp_path: Path) -> None:
    write(tmp_path, "good.json", report())
    (tmp_path / "broken.json").write_text('{"password": "hunter2", ', encoding="utf-8")
    write(tmp_path, "other.json", {"hello": "world", "token": "hunter2"})
    write(tmp_path, "old.json", {"SchemaVersion": 1, "ArtifactName": "x"})
    svc = service(tmp_path)
    assert [r.name for r in svc.reports().reports] == ["good.json"]
    errors = {e.name: e.reason for e in svc.reports().errors}
    assert set(errors) == {"broken.json", "other.json", "old.json"}
    assert all("hunter2" not in reason for reason in errors.values())
    assert svc.summary().errors == 3 and svc.summary().findings == 3


def test_only_plain_json_files_in_the_folder_are_read(tmp_path: Path) -> None:
    write(tmp_path, "good.json", report())
    write(tmp_path, ".hidden.json", report())
    write(tmp_path, "notes.txt", report())
    write(tmp_path / "sub", "inner.json", report())
    outside = write(tmp_path.parent / (tmp_path.name + "-outside"), "secret.json", report())
    try:
        os.symlink(outside, tmp_path / "link.json")
    except (OSError, NotImplementedError):  # Windows without the right to make links
        pass
    svc = service(tmp_path)
    assert [r.name for r in svc.reports().reports] == ["good.json"]
    assert svc.reports().errors == []  # ignored files are not even named


def test_a_file_over_the_size_limit_is_skipped(tmp_path: Path) -> None:
    write(tmp_path, "big.json", report(vulns=[vulnerability(f"CVE-2026-{5000 + i}", "LOW") for i in range(200)]))
    svc = service(tmp_path, max_report_bytes=2000)
    assert svc.reports().reports == []
    assert "bigger" in svc.reports().errors[0].reason


def test_only_the_newest_reports_are_read(tmp_path: Path) -> None:
    for index in range(4):
        path = write(tmp_path, f"r{index}.json", report(f"img{index}"))
        os.utime(path, (1_700_000_000 + index * 100, 1_700_000_000 + index * 100))
    svc = service(tmp_path, max_reports=2)
    assert [r.name for r in svc.reports().reports] == ["r3.json", "r2.json"]
    assert {e.name for e in svc.reports().errors} == {"r1.json", "r0.json"}


def test_the_limit_of_findings_per_report_is_shown_as_truncated(tmp_path: Path) -> None:
    write(tmp_path, "many.json", report(vulns=[vulnerability(f"CVE-2026-{6000 + i}", "LOW") for i in range(150)]))
    svc = service(tmp_path, max_findings_per_report=100)
    assert svc.reports().reports[0].truncated is True and svc.summary().findings == 100


def test_filters_search_and_paging(tmp_path: Path) -> None:
    write(tmp_path, "a.json", report("img-a"))
    write(tmp_path, "b.json", report("img-b", vulns=[vulnerability("CVE-2026-7000", "HIGH", "curl")], extra=[secret_result()]))
    svc = service(tmp_path)
    assert svc.findings(severity="critical").total == 2
    assert svc.findings(kind="secret").total == 1
    assert svc.findings(report="b.json").total == 2
    assert svc.findings(fixable=False).total == 2 and svc.findings(fixable=True).total == 3  # a secret has no fix
    assert [f.rule_id for f in svc.findings(text="CURL").items] == ["CVE-2026-7000"]
    assert svc.findings(text="env.sample").items[0].kind == "secret"
    page = svc.findings(limit=2, offset=1)
    assert page.total == 5 and page.count == 2
    assert svc.findings(offset=100).items == [] and svc.findings(offset=100).total == 5


def test_files_are_parsed_again_only_after_a_change_and_the_cache_time(tmp_path: Path) -> None:
    now = [0.0]
    path = write(tmp_path, "a.json", report())
    svc = SecurityReportService(tmp_path, cache_seconds=10, clock=lambda: now[0])
    assert svc.summary().findings == 3
    write(tmp_path, "a.json", report(vulns=[]))
    assert svc.summary().findings == 3  # inside the cache time
    now[0] = 11.0
    os.utime(path, (1_800_000_000, 1_800_000_000))  # make sure the change is visible even on a coarse clock
    assert svc.summary().findings == 0
    path.unlink()
    now[0] = 30.0
    assert svc.summary().reports == 0


def test_an_unreadable_folder_raises_one_safe_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "x").mkdir()
    svc = service(tmp_path / "x")

    def refuse(*args: object, **kwargs: object) -> None:
        raise PermissionError("/secret/path password=hunter2")

    monkeypatch.setattr(os, "scandir", refuse)
    with pytest.raises(SecurityReportError) as caught:
        svc.summary()
    assert "hunter2" not in str(caught.value) and "/secret" not in str(caught.value)
