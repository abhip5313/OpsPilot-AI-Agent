import { Link, useParams } from "react-router";

import type { Application, IncidentPage } from "../api/types";
import { SeverityBadge, StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

export function ApplicationDetailPage() {
  const { applicationId = "" } = useParams();
  const id = encodeURIComponent(applicationId);
  const app = useApi<Application>(`/api/v1/applications/${id}`);
  const incidents = useApi<IncidentPage>(`/api/v1/incidents?application_id=${id}&limit=20`);

  return (
    <section>
      <p>
        <Link to="/applications">Back to applications</Link>
      </p>
      <Feedback loading={app.loading && !app.data} error={app.error} onRetry={app.reload} />
      {app.data && (
        <>
          <h1>{app.data.name}</h1>
          <div className="card block">
            <dl className="facts">
              <dt>ID</dt>
              <dd>{app.data.id}</dd>
              <dt>Environment</dt>
              <dd>{app.data.environment}</dd>
              <dt>Cluster</dt>
              <dd>{app.data.cluster_id}</dd>
              <dt>Namespace</dt>
              <dd>{app.data.namespace}</dd>
              <dt>Repository</dt>
              <dd>{app.data.repository ?? "-"}</dd>
              <dt>Runtime</dt>
              <dd>{app.data.runtime ?? "-"}</dd>
              <dt>Watched</dt>
              <dd>{app.data.active ? "yes" : "no (inactive)"}</dd>
            </dl>
          </div>
          <div className="card block">
            <h2>Incidents of this application</h2>
            <Feedback loading={incidents.loading && !incidents.data} error={incidents.error} onRetry={incidents.reload} />
            {incidents.data && incidents.data.items.length === 0 && <p className="muted">No incidents.</p>}
            {incidents.data && incidents.data.items.length > 0 && (
              <table>
                <thead>
                  <tr>
                    <th>Incident</th>
                    <th>Severity</th>
                    <th>Status</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {incidents.data.items.map((incident) => (
                    <tr key={incident.id}>
                      <td>
                        <Link to={`/incidents/${incident.id}`}>{incident.title}</Link>
                      </td>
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
        </>
      )}
    </section>
  );
}