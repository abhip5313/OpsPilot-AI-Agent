import { useState } from "react";
import { Link } from "react-router";

import { apiFetch } from "../api/client";
import type { Alert, AlertPage, AuditPage } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { SeverityBadge, StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { useAction } from "../hooks/useAction";
import { useApi } from "../hooks/useApi";
import { canOperate, formatTime } from "../lib/format";

const EVENT_PATTERN = /^[a-z][a-z0-9_]{1,63}$/;
const ALERT_PAGE = 20;
const AUDIT_PAGE = 50;

function AlertsSection({ mayAcknowledge }: { mayAcknowledge: boolean }) {
  const [status, setStatus] = useState("");
  const [severity, setSeverity] = useState("");
  const [offset, setOffset] = useState(0);
  const params = new URLSearchParams({ limit: String(ALERT_PAGE), offset: String(offset) });
  if (status) params.set("status", status);
  if (severity) params.set("severity", severity);
  const alerts = useApi<AlertPage>(`/api/v1/alerts?${params.toString()}`);
  const action = useAction();

  async function acknowledge(alert: Alert) {
    const done = await action.run(() => apiFetch<Alert>(`/api/v1/alerts/${alert.id}/acknowledge`, { method: "POST" }));
    if (done) alerts.reload();
  }

  return (
    <div className="card block">
      <div className="page-head">
        <h2>Alerts</h2>
        <label className="inline">
          Status
          <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
            <option value="">All</option>
            <option value="new">new</option>
            <option value="acknowledged">acknowledged</option>
          </select>
        </label>
        <label className="inline">
          Severity
          <select value={severity} onChange={(e) => { setSeverity(e.target.value); setOffset(0); }}>
            <option value="">All</option>
            <option value="critical">critical</option>
            <option value="high">high</option>
            <option value="medium">medium</option>
            <option value="low">low</option>
          </select>
        </label>
      </div>
      <Feedback loading={alerts.loading && !alerts.data} error={alerts.error} onRetry={alerts.reload} />
      {action.error && (
        <p role="alert" className="error">
          {action.error}
        </p>
      )}
      {alerts.data && alerts.data.items.length === 0 && <p className="muted">No alerts match.</p>}
      {alerts.data && alerts.data.items.length > 0 && (
        <>
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Severity</th>
                <th>Alert</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {alerts.data.items.map((alert) => (
                <tr key={alert.id}>
                  <td className="small">{formatTime(alert.created_at)}</td>
                  <td>
                    <SeverityBadge value={alert.severity} />
                  </td>
                  <td>
                    <Link to={`/incidents/${alert.incident_id}`}>{alert.title}</Link>
                    <p className="muted small">
                      {alert.application_id} ({alert.environment}): {alert.message}
                    </p>
                  </td>
                  <td>
                    <StatusBadge value={alert.status} />
                  </td>
                  <td>
                    {mayAcknowledge && alert.status === "new" && (
                      <button type="button" className="secondary" disabled={action.busy} onClick={() => void acknowledge(alert)}>
                        Acknowledge
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="pager">
            <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - ALERT_PAGE))}>
              Previous
            </button>
            <span className="muted">
              {offset + 1}-{offset + alerts.data.count} of {alerts.data.total}
            </span>
            <button type="button" disabled={offset + alerts.data.count >= alerts.data.total} onClick={() => setOffset(offset + ALERT_PAGE)}>
              Next
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function AuditSection() {
  const [event, setEvent] = useState("");
  const [offset, setOffset] = useState(0);
  const params = new URLSearchParams({ limit: String(AUDIT_PAGE), offset: String(offset) });
  if (EVENT_PATTERN.test(event)) params.set("event", event);
  const audit = useApi<AuditPage>(`/api/v1/audit?${params.toString()}`);

  return (
    <div className="card block">
      <div className="page-head">
        <h2>Audit trail</h2>
        <label className="inline">
          Event name
          <input
            value={event}
            onChange={(e) => {
              setEvent(e.target.value.trim());
              setOffset(0);
            }}
            placeholder="for example approval_requested"
            maxLength={64}
          />
        </label>
      </div>
      <p className="muted small">Who did what: every approval, restart and user change is recorded here. Records can not be changed.</p>
      <Feedback loading={audit.loading && !audit.data} error={audit.error} onRetry={audit.reload} />
      {audit.data && audit.data.items.length === 0 && <p className="muted">No records match.</p>}
      {audit.data && audit.data.items.length > 0 && (
        <>
          <table>
            <thead>
              <tr>
                <th>Time</th>
                <th>Event</th>
                <th>Who</th>
                <th>About</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {audit.data.items.map((item) => (
                <tr key={item.id}>
                  <td className="small">{formatTime(item.created_at)}</td>
                  <td>{item.event}</td>
                  <td>{item.actor ?? "-"}</td>
                  <td className="small">{item.application_id ?? "-"}</td>
                  <td className="small logline">{JSON.stringify(item.details).slice(0, 200)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="pager">
            <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - AUDIT_PAGE))}>
              Previous
            </button>
            <span className="muted">
              {offset + 1}-{offset + audit.data.count} of {audit.data.total}
            </span>
            <button type="button" disabled={offset + audit.data.count >= audit.data.total} onClick={() => setOffset(offset + AUDIT_PAGE)}>
              Next
            </button>
          </div>
        </>
      )}
    </div>
  );
}

export function SecurityPage() {
  const { authRequired, user } = useAuth();
  const operator = canOperate(authRequired, user?.role);
  return (
    <section>
      <h1>Security Findings</h1>
      <p className="notice small">
        Image and dependency scan results (Trivy) are not available from the API yet: they come with the security scanning step of the production readiness work. Until then this page shows the alerts and the audit trail.
      </p>
      <AlertsSection mayAcknowledge={operator} />
      {operator && <AuditSection />}
    </section>
  );
}