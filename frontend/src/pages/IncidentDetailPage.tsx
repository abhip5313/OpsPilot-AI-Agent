import { Link, useParams } from "react-router";

import type { IncidentReport } from "../api/types";
import { SeverityBadge, StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { RequestApproval } from "../components/RequestApproval";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

export function IncidentDetailPage() {
  const { incidentId = "" } = useParams();
  const id = encodeURIComponent(incidentId);
  const { data, error, loading, reload } = useApi<IncidentReport>(`/api/v1/incidents/${id}/report`);
  const incident = data?.incident;

  return (
    <section>
      <p>
        <Link to="/incidents">Back to incidents</Link>
      </p>
      <Feedback loading={loading && !data} error={error} onRetry={reload} />
      {data && incident && (
        <>
          <h1>{incident.title}</h1>
          <div className="card block">
            <p>
              <SeverityBadge value={incident.severity} /> <StatusBadge value={incident.status} />{" "}
              <Link to={`/applications/${incident.application_id}`}>{incident.application_id}</Link> ({incident.environment}
              {incident.namespace ? `, ${incident.namespace}` : ""})
            </p>
            <p>{data.outcome}</p>
            <dl className="facts">
              <dt>Opened</dt>
              <dd>{formatTime(incident.created_at)}</dd>
              <dt>Last change</dt>
              <dd>{formatTime(incident.updated_at)}</dd>
              <dt>Resolved</dt>
              <dd>{formatTime(incident.resolved_at)}</dd>
              <dt>Root cause</dt>
              <dd>{incident.root_cause ?? "not known yet"}</dd>
              <dt>Resolution</dt>
              <dd>{incident.resolution ?? "-"}</dd>
            </dl>
            <p>
              <Link to={`/rca/${incident.id}`}>Open the root cause analysis</Link>
            </p>
          </div>
          <RequestApproval incidentId={incident.id} status={incident.status} />
          {incident.findings.length > 0 && (
            <div className="card block">
              <h2>Findings</h2>
              <ul>
                {incident.findings.map((finding, index) => (
                  <li key={index}>{finding}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="card block">
            <h2>Timeline ({data.event_count} event(s))</h2>
            {data.timeline.length === 0 ? (
              <p className="muted">Nothing recorded yet.</p>
            ) : (
              <ul className="timeline">
                {data.timeline.map((entry, index) => (
                  <li key={index}>
                    <span className="muted">{formatTime(entry.at)}</span> <span className="badge">{entry.kind}</span> {entry.text}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
}