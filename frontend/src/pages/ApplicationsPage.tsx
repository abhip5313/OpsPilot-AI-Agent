import { useState } from "react";
import { Link } from "react-router";

import type { ApplicationHealthPage } from "../api/types";
import { SeverityBadge, StateBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

export function ApplicationsPage() {
  const [environment, setEnvironment] = useState("");
  const query = environment ? `?environment=${encodeURIComponent(environment)}` : "";
  const { data, error, loading, reload } = useApi<ApplicationHealthPage>(`/api/v1/dashboard/applications${query}`);

  return (
    <section>
      <div className="page-head">
        <h1>Applications</h1>
        <label className="inline">
          Environment
          <select value={environment} onChange={(e) => setEnvironment(e.target.value)}>
            <option value="">All</option>
            <option value="development">development</option>
            <option value="staging">staging</option>
            <option value="production">production</option>
          </select>
        </label>
      </div>
      <Feedback loading={loading && !data} error={error} onRetry={reload} />
      {data && (
        <div className="card block">
          {data.truncated && <p className="notice">Too many applications: only a part is shown.</p>}
          {data.items.length === 0 ? (
            <p className="muted">No applications are registered{environment ? ` in ${environment}` : ""}.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Application</th>
                  <th>Environment</th>
                  <th>Cluster / namespace</th>
                  <th>State</th>
                  <th>Active incidents</th>
                  <th>Highest severity</th>
                  <th>Latest incident</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((app) => (
                  <tr key={app.id}>
                    <td>
                      <Link to={`/applications/${app.id}`}>{app.name}</Link> <span className="muted small">{app.id}</span>
                    </td>
                    <td>{app.environment}</td>
                    <td>
                      {app.cluster_id} / {app.namespace}
                    </td>
                    <td>
                      <StateBadge value={app.state} />
                    </td>
                    <td>{app.active_incidents}</td>
                    <td>
                      <SeverityBadge value={app.highest_severity} />
                    </td>
                    <td>
                      {app.latest_incident ? (
                        <Link to={`/incidents/${app.latest_incident.id}`}>{formatTime(app.latest_incident.updated_at)}</Link>
                      ) : (
                        "-"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </section>
  );
}