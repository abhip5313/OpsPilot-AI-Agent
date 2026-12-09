import { useState } from "react";

import type { Finding, FindingKind, FindingPage, FindingSeverity, ReportList, SecuritySummary } from "../api/types";
import { SeverityBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

const PAGE = 25;
const SEVERITIES: FindingSeverity[] = ["critical", "high", "medium", "low", "unknown"];
const KINDS: { value: FindingKind; label: string }[] = [
  { value: "vulnerability", label: "Vulnerability" },
  { value: "secret", label: "Secret" },
  { value: "misconfiguration", label: "Misconfiguration" },
];
const KIND_LABEL: Record<FindingKind, string> = { vulnerability: "Vulnerability", secret: "Secret", misconfiguration: "Misconfiguration" };
/** The rule of the API for the search text. */
const SEARCH_PATTERN = /^[A-Za-z0-9._:/@+ -]{1,64}$/;

function Where({ finding }: { finding: Finding }) {
  return (
    <>
      {finding.target}
      {finding.line !== null ? `:${finding.line}` : ""}
    </>
  );
}

function Detail({ finding }: { finding: Finding }) {
  if (finding.kind === "vulnerability") {
    return (
      <span>
        {finding.package ?? "-"} {finding.installed_version ?? ""}
        {finding.fixable ? ` -> fix: ${finding.fixed_version}` : " (no fix released yet)"}
      </span>
    );
  }
  if (finding.kind === "misconfiguration") return <span>{finding.message ?? finding.resolution ?? "-"}</span>;
  return <span>A secret is in this file. The value is not shown here: remove it and change it where it is used.</span>;
}

/** Trivy findings (vulnerabilities, secrets, configuration problems) read from the report files of the server. */
export function ScanFindingsSection() {
  const [severity, setSeverity] = useState("");
  const [kind, setKind] = useState("");
  const [report, setReport] = useState("");
  const [fixOnly, setFixOnly] = useState(false);
  const [text, setText] = useState("");
  const [offset, setOffset] = useState(0);

  const summary = useApi<SecuritySummary>("/api/v1/security/summary");
  const reports = useApi<ReportList>("/api/v1/security/reports");

  const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
  if (severity) params.set("severity", severity);
  if (kind) params.set("kind", kind);
  if (report) params.set("report", report);
  if (fixOnly) params.set("fixable", "true");
  if (SEARCH_PATTERN.test(text)) params.set("q", text);
  const hasFindings = (summary.data?.findings ?? 0) > 0;
  const findings = useApi<FindingPage>(hasFindings ? `/api/v1/security/findings?${params.toString()}` : null);

  function change(update: () => void) {
    update();
    setOffset(0);
  }

  const data = summary.data;
  return (
    <div className="card block">
      <div className="page-head">
        <h2>Scan findings (Trivy)</h2>
        {data?.newest_scan && <span className="muted small">Newest scan: {formatTime(data.newest_scan)}</span>}
      </div>
      <p className="muted small">
        Read from the Trivy report files of the server. OpsPilot never starts a scan: run scripts\scan-local.ps1 (see docs/INSTALLATION.md) and reload.
      </p>
      <Feedback loading={summary.loading && !data} error={summary.error} onRetry={summary.reload} />

      {data && !data.directory_exists && <p className="muted">The report folder does not exist yet. Run a scan to create it.</p>}
      {data && data.directory_exists && data.reports === 0 && data.errors === 0 && <p className="muted">There are no Trivy reports in the folder yet.</p>}

      {data && data.reports > 0 && (
        <div className="cards">
          {SEVERITIES.filter((name) => name !== "unknown" || data.by_severity.unknown > 0).map((name) => (
            <div className="card" key={name}>
              <h2>{name[0].toUpperCase() + name.slice(1)}</h2>
              <p className="big">{data.by_severity[name]}</p>
            </div>
          ))}
          <div className="card">
            <h2>With a fix</h2>
            <p className="big">{data.fixable}</p>
            <p className="muted small">of {data.findings} findings</p>
          </div>
        </div>
      )}

      {reports.data && reports.data.reports.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Report</th>
              <th>Scanned</th>
              <th>Findings</th>
              <th>With a fix</th>
            </tr>
          </thead>
          <tbody>
            {reports.data.reports.map((item) => (
              <tr key={item.name}>
                <td>
                  {item.name}
                  <p className="muted small">{item.artifact ?? "-"}</p>
                </td>
                <td className="small">{formatTime(item.scanned_at ?? item.modified_at)}</td>
                <td>
                  {item.findings}
                  {item.truncated && <span className="muted small"> (cut off: too many)</span>}
                </td>
                <td>{item.fixable}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {reports.data && reports.data.errors.length > 0 && (
        <ul className="muted small">
          {reports.data.errors.map((item) => (
            <li key={item.name}>
              {item.name}: {item.reason}
            </li>
          ))}
        </ul>
      )}

      {data && hasFindings && (
        <>
          <div className="filters">
            <label className="inline">
              Severity
              <select value={severity} onChange={(e) => change(() => setSeverity(e.target.value))}>
                <option value="">All</option>
                {SEVERITIES.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label className="inline">
              Kind
              <select value={kind} onChange={(e) => change(() => setKind(e.target.value))}>
                <option value="">All</option>
                {KINDS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="inline">
              Report
              <select value={report} onChange={(e) => change(() => setReport(e.target.value))}>
                <option value="">All</option>
                {(reports.data?.reports ?? []).map((item) => (
                  <option key={item.name} value={item.name}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="inline">
              <input type="checkbox" checked={fixOnly} onChange={(e) => change(() => setFixOnly(e.target.checked))} /> Only with a fix
            </label>
            <label className="inline">
              Search
              <input value={text} onChange={(e) => change(() => setText(e.target.value))} placeholder="CVE, package or file" maxLength={64} />
            </label>
          </div>
          <Feedback loading={findings.loading && !findings.data} error={findings.error} onRetry={findings.reload} />
          {findings.data && findings.data.items.length === 0 && <p className="muted">No findings match.</p>}
          {findings.data && findings.data.items.length > 0 && (
            <>
              <table>
                <thead>
                  <tr>
                    <th>Severity</th>
                    <th>Finding</th>
                    <th>Where</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {findings.data.items.map((finding) => (
                    <tr key={finding.id}>
                      <td>
                        <SeverityBadge value={finding.severity} />
                      </td>
                      <td>
                        <span className="muted small">{KIND_LABEL[finding.kind]}</span>
                        <br />
                        {finding.url ? (
                          <a href={finding.url} target="_blank" rel="noopener noreferrer">
                            {finding.rule_id}
                          </a>
                        ) : (
                          finding.rule_id
                        )}
                        <p className="muted small">{finding.title}</p>
                      </td>
                      <td className="small logline">
                        <Where finding={finding} />
                      </td>
                      <td className="small">
                        <Detail finding={finding} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="pager">
                <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                  Previous
                </button>
                <span className="muted">
                  {offset + 1}-{offset + findings.data.count} of {findings.data.total}
                </span>
                <button type="button" disabled={offset + findings.data.count >= findings.data.total} onClick={() => setOffset(offset + PAGE)}>
                  Next
                </button>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
