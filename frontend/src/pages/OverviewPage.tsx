import { Link } from "react-router";

import { SeverityBadge, StateBadge, StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { formatTime } from "../lib/format";
import { useLiveOverview, type LiveState } from "../hooks/useLiveOverview";
import type { SeverityCounts } from "../api/types";

const LIVE_TEXT: Record<LiveState, string> = {
  connecting: "Live updates: connecting...",
  live: "Live updates: on",
  offline: "Live updates: off (trying again)",
};

const SEVERITY_ROWS: { key: keyof SeverityCounts; label: string }[] = [
  { key: "critical", label: "Critical" },
  { key: "high", label: "High" },
  { key: "medium", label: "Medium" },
  { key: "low", label: "Low" },
];

export function OverviewPage() {
  const { overview, error, live } = useLiveOverview();

  return (
    <section>
      <div className="page-head">
        <h1>Overview</h1>
        <span className={`badge ${live === "live" ? "healthy" : "warn"}`}>{LIVE_TEXT[live]}</span>
      </div>
      <Feedback loading={!overview && !error} error={error} />
      {overview && (
        <>
          <div className="cards">
            <div className="card">
              <h2>System</h2>
              <p>
                <StateBadge value={overview.health} />
              </p>
            </div>
            <div className="card">
              <h2>Active incidents</h2>
              <p className="big">{overview.incidents.active}</p>
              <p className="muted small">
                {overview.incidents.open} open, {overview.incidents.investigating} investigating, {overview.incidents.resolved} resolved
              </p>
            </div>
            <div className="card">
              <h2>New alerts</h2>
              <p className="big">{overview.alerts.new}</p>
            </div>
            <div className="card">
              <h2>Pending approvals</h2>
              <p className="big">{overview.approvals.pending}</p>
            </div>
            <div className="card">
              <h2>Applications</h2>
              <p className="big">{overview.registry.applications_active}</p>
              <p className="muted small">
                of {overview.registry.applications_total} registered, {overview.registry.clusters} cluster(s)
              </p>
            </div>
          </div>

          <div className="card block">
            <h2>By severity</h2>
            <table>
              <thead>
                <tr>
                  <th>Severity</th>
                  <th>Active incidents</th>
                  <th>New alerts</th>
                </tr>
              </thead>
              <tbody>
                {SEVERITY_ROWS.map((row) => (
                  <tr key={row.key}>
                    <td>{row.label}</td>
                    <td>{overview.incidents.active_by_severity[row.key]}</td>
                    <td>{overview.alerts.new_by_severity[row.key]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card block">
            <h2>Newest incidents</h2>
            {overview.recent_incidents.length === 0 ? (
              <p className="muted">No incidents yet.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Incident</th>
                    <th>Application</th>
                    <th>Severity</th>
                    <th>Status</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {overview.recent_incidents.map((incident) => (
                    <tr key={incident.id}>
                      <td>
                        <Link to={`/incidents/${incident.id}`}>{incident.title}</Link>
                      </td>
                      <td>{incident.application_id}</td>
                      <td>
                        <SeverityBadge value={incident.severity} />
                      </td>
                      <td>
                        <StatusBadge value={incident.status} />
                      </td>
                      <td>{formatTime(incident.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <p className="muted small">Numbers from {formatTime(overview.generated_at)}</p>
        </>
      )}
    </section>
  );
}