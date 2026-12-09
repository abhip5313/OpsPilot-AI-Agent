import { useState } from "react";
import { Link } from "react-router";

import type { IncidentPage } from "../api/types";
import { SeverityBadge, StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

const PAGE_SIZE = 20;

export function IncidentsPage() {
  const [status, setStatus] = useState("");
  const [severity, setSeverity] = useState("");
  const [offset, setOffset] = useState(0);

  const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
  if (status) params.set("status", status);
  if (severity) params.set("severity", severity);
  const { data, error, loading, reload } = useApi<IncidentPage>(`/api/v1/incidents?${params.toString()}`);

  function changeFilter(setter: (value: string) => void, value: string) {
    setter(value);
    setOffset(0);
  }

  return (
    <section>
      <div className="page-head">
        <h1>Incidents</h1>
        <label className="inline">
          Status
          <select value={status} onChange={(e) => changeFilter(setStatus, e.target.value)}>
            <option value="">All</option>
            <option value="open">open</option>
            <option value="investigating">investigating</option>
            <option value="resolved">resolved</option>
          </select>
        </label>
        <label className="inline">
          Severity
          <select value={severity} onChange={(e) => changeFilter(setSeverity, e.target.value)}>
            <option value="">All</option>
            <option value="critical">critical</option>
            <option value="high">high</option>
            <option value="medium">medium</option>
            <option value="low">low</option>
          </select>
        </label>
      </div>
      <Feedback loading={loading && !data} error={error} onRetry={reload} />
      {data && (
        <div className="card block">
          {data.items.length === 0 ? (
            <p className="muted">No incidents match.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Incident</th>
                  <th>Application</th>
                  <th>Environment</th>
                  <th>Severity</th>
                  <th>Status</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((incident) => (
                  <tr key={incident.id}>
                    <td>
                      <Link to={`/incidents/${incident.id}`}>{incident.title}</Link>
                    </td>
                    <td>{incident.application_id}</td>
                    <td>{incident.environment}</td>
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
          <div className="pager">
            <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
              Previous
            </button>
            <span className="muted">
              {data.total === 0 ? 0 : offset + 1}-{offset + data.count} of {data.total}
            </span>
            <button type="button" disabled={offset + data.count >= data.total} onClick={() => setOffset(offset + PAGE_SIZE)}>
              Next
            </button>
          </div>
        </div>
      )}
    </section>
  );
}