"""Guards for .github/workflows/ci.yml (Step 54): a change that weakens the pipeline fails here, before GitHub sees it."""

import re
from pathlib import Path
from typing import Any

import pytest

from app.security.service import REPORT_NAME

yaml = pytest.importorskip("yaml")

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "ci.yml"
pytestmark = pytest.mark.skipif(not WORKFLOW.is_file(), reason="the workflow file is not part of this checkout")

# The only actions the pipeline may use. Adding one is a decision: check its releases and pin a full commit SHA.
ALLOWED_ACTIONS = {"actions/checkout", "actions/upload-artifact", "aquasecurity/trivy-action"}
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(?P<action>[\w.-]+/[\w./-]+)@(?P<ref>\S+)(?P<rest>.*)$")


def load() -> dict[str, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def steps(job: str) -> list[dict[str, Any]]:
    return load()["jobs"][job]["steps"]


def test_every_action_is_on_the_list_and_pinned_to_a_full_commit_sha_with_a_version_comment() -> None:
    found = 0
    for line in WORKFLOW.read_text(encoding="utf-8").splitlines():
        match = USES.match(line)
        if match is None:
            continue
        found += 1
        assert match["action"] in ALLOWED_ACTIONS, f"action not on the list: {match['action']}"
        assert re.fullmatch(r"[0-9a-f]{40}", match["ref"]), f"{match['action']} is not pinned to a full commit SHA"
        assert re.search(r"#\s*v\d+\.\d+\.\d+", match["rest"]), f"{match['action']} has no version comment"
    assert found >= 10


def test_the_token_is_read_only_and_no_job_asks_for_more() -> None:
    workflow = load()
    assert workflow["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in workflow["jobs"].values())


def test_checkout_never_keeps_the_token_in_the_workspace() -> None:
    for name, job in load()["jobs"].items():
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False, name


def test_the_gates_still_fail_the_build() -> None:
    gates = {
        "repo-scan": ("Vulnerabilities and secrets (gate)", "HIGH,CRITICAL"),
        "images": ("Vulnerabilities (gate)", "CRITICAL"),
    }
    for job, (name, severity) in gates.items():
        step = next(s for s in steps(job) if s.get("name") == name)
        assert step["with"]["exit-code"] == "1" and step["with"]["ignore-unfixed"] is True
        assert step["with"]["severity"] == severity


@pytest.mark.parametrize("job", ["repo-scan", "images"])
def test_reports_are_saved_before_the_gate_and_use_names_that_opspilot_can_read(job: str) -> None:
    job_steps = steps(job)
    names = [s.get("name") for s in job_steps]
    gate = next(i for i, n in enumerate(names) if n and n.endswith("(gate)"))
    uploads = [i for i, s in enumerate(job_steps) if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
    assert uploads and all(i < gate for i in uploads), "the report must be kept even when the gate fails"
    for index in uploads:
        upload = job_steps[index]["with"]
        assert upload["if-no-files-found"] == "error" and int(upload["retention-days"]) <= 30
        written = job_steps[index - 1]["with"]
        assert written["format"] == "json" and written["output"] == upload["path"] and written["exit-code"] == "0"
        assert written["output"].startswith("${{ runner.temp }}/"), "a report inside the workspace would be scanned itself"
        file_name = re.sub(r"\$\{\{ matrix\.name \}\}", "backend", written["output"].rsplit("/", 1)[1])
        assert REPORT_NAME.match(file_name), f"{file_name} would be ignored by the report folder reader"
