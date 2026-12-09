"""A small but realistic Trivy report (trivy ... --format json, schema 2) for the security tests."""

import json
from pathlib import Path
from typing import Any

FAKE_SECRET = "AKIAABCDEFGHIJKLMNOP"  # shape of an AWS key; it must never appear in an answer of the API


def vulnerability(cve: str, severity: str, package: str = "openssl", fixed: str | None = "3.0.2") -> dict[str, Any]:
    item: dict[str, Any] = {
        "VulnerabilityID": cve,
        "PkgName": package,
        "InstalledVersion": "3.0.1",
        "Severity": severity,
        "Title": f"{package}: problem {cve}",
        "PrimaryURL": f"https://avd.aquasec.com/nvd/{cve.lower()}",
    }
    if fixed:
        item["FixedVersion"] = fixed
    return item


def report(artifact: str = "opspilot-backend:ci", *, vulns: list[dict[str, Any]] | None = None, extra: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    results: list[dict[str, Any]] = [
        {
            "Target": f"{artifact} (debian 12.5)",
            "Class": "os-pkgs",
            "Type": "debian",
            "Vulnerabilities": vulns
            if vulns is not None
            else [
                vulnerability("CVE-2026-0001", "CRITICAL"),
                vulnerability("CVE-2026-0002", "HIGH", fixed=None),
                vulnerability("CVE-2026-0003", "MEDIUM", "zlib"),
            ],
        }
    ]
    results.extend(extra or [])
    return {
        "SchemaVersion": 2,
        "CreatedAt": "2026-12-09T08:00:00.123456789+00:00",
        "ArtifactName": artifact,
        "ArtifactType": "container_image",
        "Results": results,
    }


def secret_result() -> dict[str, Any]:
    return {
        "Target": "backend/.env.sample",
        "Class": "secret",
        "Secrets": [
            {
                "RuleID": "aws-access-key-id",
                "Category": "AWS",
                "Severity": "CRITICAL",
                "Title": "AWS Access Key ID",
                "StartLine": 3,
                "EndLine": 3,
                "Match": f"AWS_KEY={FAKE_SECRET}",
                "Code": {"Lines": [{"Number": 3, "Content": f"AWS_KEY={FAKE_SECRET}"}]},
            }
        ],
    }


def misconfig_result() -> dict[str, Any]:
    return {
        "Target": "k8s/10-demo-apps.yaml",
        "Class": "config",
        "Type": "kubernetes",
        "Misconfigurations": [
            {
                "ID": "KSV014",
                "AVDID": "AVD-KSV-0014",
                "Title": "Root file system is not read-only",
                "Message": "Container 'app' should set readOnlyRootFilesystem to true",
                "Resolution": "Change 'containers[].securityContext.readOnlyRootFilesystem' to 'true'.",
                "Severity": "HIGH",
                "Status": "FAIL",
                "PrimaryURL": "https://avd.aquasec.com/misconfig/ksv014",
                "CauseMetadata": {"StartLine": 21, "EndLine": 30},
            },
            {"ID": "KSV001", "Title": "Passed check", "Severity": "LOW", "Status": "PASS"},
        ],
    }


def write(directory: Path, name: str, data: Any) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path
