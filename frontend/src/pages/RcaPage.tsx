import { useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError, apiFetch } from "../api/client";
import type { IncidentAnalysis, IncidentDetail, IncidentPage } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { SeverityBadge, StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { useApi } from "../hooks/useApi";
import { canOperate, formatTime } from "../lib/format";

/** /rca: pick an incident. */
export function RcaListPage() {
  const { data, error, loading, reload } = useApi<IncidentPage>("/api/v1/incidents?limit=50");
  return (
    <section>
      <h1>Root Cause Analysis</h1>
      <p className="muted">Pick an incident to see the evidence-based analysis. The analysis only proposes: nothing is changed in any system.</p>
      <Feedback loading={loading && !data} error={error} onRetry={reload} />
      {data && (
        <div className="card block">
          {data.items.length === 0 ? (
            <p className="muted">No incidents yet.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Incident</th>
                  <th>Application</th>
                  <th>Severity</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((incident) => (
                  <tr key={incident.id}>
                    <td>
                      <Link to={`/rca/${incident.id}`}>{incident.title}</Link>
                    </td>
                    <td>{incident.application_id}</td>
                    <td>
                      <SeverityBadge value={incident.severity} />
                    </td>
                    <td>
                      <StatusBadge value={incident.status} />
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

/** /rca/:incidentId: the latest analysis of one incident, and a button to run a new one. */
export function RcaDetailPage() {
  const { incidentId = "" } = useParams();
  const id = encodeURIComponent(incidentId);
  const { authRequired, user } = useAuth();
  const incident = useApi<IncidentDetail>(`/api/v1/incidents/${id}`);
  const analyses = useApi<IncidentAnalysis[]>(`/api/v1/incidents/${id}/analyses?limit=1`);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);

  const analysis = analyses.data?.[0] ?? null;
  const diagnosis = analysis?.diagnosis ?? null;

  async function runNow() {
    setRunning(true);
    setRunError(null);
    try {
      const fresh = await apiFetch<IncidentAnalysis>(`/api/v1/incidents/${id}/analyze`, { method: "POST" });
      analyses.setData([fresh]);
    } catch (caught) {
      setRunError(caught instanceof ApiError ? caught.message : "The analysis could not be started");
    } finally {
      setRunning(false);
    }
  }

  return (
    <section>
      <p>
        <Link to="/rca">Back to the list</Link>
      </p>
      <Feedback loading={incident.loading && !incident.data} error={incident.error} onRetry={incident.reload} />
      {incident.data && (
        <>
          <h1>{incident.data.title}</h1>
          <p>
            <SeverityBadge value={incident.data.severity} /> <StatusBadge value={incident.data.status} />{" "}
            <Link to={`/incidents/${incident.data.id}`}>Incident details</Link>
          </p>
          {canOperate(authRequired, user?.role) && (
            <p>
              <button type="button" onClick={() => void runNow()} disabled={running}>
                {running ? "Analysing..." : "Run the analysis now"}
              </button>
            </p>
          )}
          {runError && (
            <p role="alert" className="error">
              {runError}
            </p>
          )}
        </>
      )}

      <Feedback loading={analyses.loading && !analyses.data} error={analyses.error} onRetry={analyses.reload} />
      {analyses.data && !analysis && <p className="muted">No analysis has been made for this incident yet.</p>}
      {analysis && (
        <>
          <div className="card block">
            <h2>Result</h2>
            <p>
              <span className="badge">{analysis.status}</span>{" "}
              {analysis.confidence && <span className="badge">confidence: {analysis.confidence}</span>}{" "}
              <span className="muted small">
                {analysis.trigger === "auto" ? "automatic" : "by hand"}, {formatTime(analysis.created_at)}
              </span>
            </p>
            <p>{analysis.summary || "No summary."}</p>
            {analysis.error && <p className="error">{analysis.error}</p>}
          </div>

          {diagnosis?.causes && diagnosis.causes.length > 0 && (
            <div className="card block">
              <h2>Likely causes</h2>
              {diagnosis.causes.map((cause) => (
                <div key={cause.id} className="cause">
                  <h3>
                    {cause.title} <span className="badge">{cause.confidence}</span>
                    {cause.symptom && <span className="badge warn">symptom</span>}
                    {analysis.root_cause_id === cause.id && <span className="badge healthy">root cause</span>}
                  </h3>
                  <p>{cause.explanation}</p>
                  {cause.evidence.length > 0 && (
                    <ul>
                      {cause.evidence.map((line, index) => (
                        <li key={index}>{line}</li>
                      ))}
                    </ul>
                  )}
                  {cause.guides.length > 0 && (
                    <p className="muted small">Guides: {cause.guides.map((guide) => `${guide.title} / ${guide.heading}`).join("; ")}</p>
                  )}
                </div>
              ))}
            </div>
          )}

          {diagnosis?.remediation && diagnosis.remediation.length > 0 && (
            <div className="card block">
              <h2>Proposed plan</h2>
              <p className="muted small">A proposal only. A step that changes something needs a person to approve it first (Approval Center).</p>
              <ol>
                {diagnosis.remediation.map((step) => (
                  <li key={step.order}>
                    {step.text} <span className="badge">{step.kind}</span>
                    {step.requires_approval && <span className="badge warn">needs approval</span>}
                    {step.command_hint && <pre className="hint">{step.command_hint}</pre>}
                  </li>
                ))}
              </ol>
            </div>
          )}

          {diagnosis?.warnings && diagnosis.warnings.length > 0 && (
            <div className="card block">
              <h2>Warnings</h2>
              <ul>
                {diagnosis.warnings.map((warning, index) => (
                  <li key={index}>{warning}</li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
}