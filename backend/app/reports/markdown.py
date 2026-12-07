"""The incident report as a Markdown text (for people). Secrets are redacted once more before the text is returned."""

from app.core.redact import redact_secrets
from app.reports.models import IncidentReport


def _line(text: str) -> str:
    """One line of plain text: no line breaks, so a stored text cannot break the layout."""
    return " ".join(str(text).split())


def render_markdown(report: IncidentReport) -> str:
    incident = report.incident
    lines: list[str] = [
        f"# Incident report: {_line(incident.title)}",
        "",
        f"- Incident: {incident.id}",
        f"- Application: {incident.application_id} ({incident.environment}"
        + (f", namespace {incident.namespace}" if incident.namespace else "")
        + ")",
        f"- Severity: {incident.severity}",
        f"- Status: {incident.status}",
        f"- Opened: {incident.created_at.isoformat()}",
        f"- Resolved: {incident.resolved_at.isoformat() if incident.resolved_at else 'not resolved'}",
        f"- Report created: {report.generated_at.isoformat()}",
        "",
        "## Outcome",
        "",
        _line(report.outcome),
        "",
        "## Root cause",
        "",
        _line(report.root_cause) if report.root_cause else "No root cause was recorded.",
    ]
    analysis = report.latest_analysis
    if analysis is not None:
        extra = f", cause {analysis.root_cause_id}" if analysis.root_cause_id else ""
        confidence = f", confidence {analysis.confidence}" if analysis.confidence else ""
        lines += ["", f"Latest analysis ({analysis.trigger}, {analysis.created_at.isoformat()}): {analysis.status}{extra}{confidence}."]

    lines += ["", f"## Events ({report.event_count})", ""]
    if report.events:
        for event in report.events[:30]:
            lines.append(f"- {event.created_at.isoformat()} {event.event_type} ({event.source}), problem {event.signature_id}, severity {event.severity}")
        if report.event_count > 30:
            lines.append(f"- ... and {report.event_count - 30} more")
    else:
        lines.append("No events.")

    lines += ["", "## Approvals", ""]
    for approval in report.approvals or []:
        decided = f", decided by {approval.decided_by}" if approval.decided_by else ""
        lines.append(
            f"- {approval.id}: {approval.action_type} of {approval.deployment} ({approval.namespace}), "
            f"status {approval.status}, requested by {approval.requested_by}{decided}. Reason: {_line(approval.reason)}"
        )
    if not report.approvals:
        lines.append("No approval was requested.")

    lines += ["", "## Executions", ""]
    for execution in report.executions or []:
        lines.append(
            f"- {execution.id}: {execution.mode} {execution.status}"
            + (f" (code {execution.code})" if execution.code else "")
            + f" by {execution.executed_by}. {_line(execution.message)}"
        )
    if not report.executions:
        lines.append("The executor was not used.")

    lines += ["", "## Verification", ""]
    for check in report.verifications or []:
        lines.append(
            f"- {check.id}: {check.verdict} by {check.verified_by} after {check.attempts} look(s). {_line(check.message)}"
        )
    if not report.verifications:
        lines.append("No verification was done.")

    lines += ["", "## Timeline", ""]
    for entry in report.timeline:
        lines.append(f"- {entry.at.isoformat()} [{entry.kind}] {_line(entry.text)}")

    lines += [
        "",
        "## Notes",
        "",
        f"- Audit records for this incident: {report.audit_records} (GET /api/v1/audit?incident_id=...).",
        "- This report is built from stored facts only. No language model wrote it.",
        "- Names of people (requested_by, decided_by, executed_by, verified_by) are given by the caller: there is no login yet.",
        "",
    ]
    return redact_secrets("\n".join(lines))