import { useState } from "react";

import { apiFetch } from "../api/client";
import type { DeploymentInfo, ExecutionPage, Verification, VerificationPage } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ActorField, useActor } from "../components/Actor";
import { StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { NamespaceSelect } from "../components/NamespaceSelect";
import { useAction } from "../hooks/useAction";
import { useApi } from "../hooks/useApi";
import { canOperate, formatTime } from "../lib/format";

export function DeploymentsPage() {
  const { authRequired, user } = useAuth();
  const actor = useActor();
  const [namespace, setNamespace] = useState("demo");
  const deployments = useApi<DeploymentInfo[]>(`/api/v1/k8s/deployments?namespace=${encodeURIComponent(namespace)}`);
  const executions = useApi<ExecutionPage>("/api/v1/executions?limit=20");
  const verifications = useApi<VerificationPage>("/api/v1/verifications?limit=10");
  const [lastVerdict, setLastVerdict] = useState<Verification | null>(null);
  const action = useAction();
  const mayVerify = canOperate(authRequired, user?.role);

  async function verify(executionId: string) {
    const result = await action.run(() =>
      apiFetch<Verification>(`/api/v1/executions/${executionId}/verify`, { method: "POST", body: { verified_by: actor.name, wait_seconds: 0 } }),
    );
    if (result) {
      setLastVerdict(result);
      verifications.reload();
    }
  }

  return (
    <section>
      <div className="page-head">
        <h1>Deployments</h1>
        <NamespaceSelect value={namespace} onChange={setNamespace} />
        {mayVerify && <ActorField actor={actor} />}
      </div>

      <div className="card block">
        <h2>Deployments now</h2>
        <Feedback loading={deployments.loading && !deployments.data} error={deployments.error} onRetry={deployments.reload} />
        {deployments.data && deployments.data.length === 0 && <p className="muted">No Deployments in this namespace.</p>}
        {deployments.data && deployments.data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Deployment</th>
                <th>Application</th>
                <th>Ready</th>
                <th>Unavailable</th>
                <th>Health</th>
              </tr>
            </thead>
            <tbody>
              {deployments.data.map((item) => (
                <tr key={item.name}>
                  <td>{item.name}</td>
                  <td>{item.application_id ?? "-"}</td>
                  <td>
                    {item.ready_replicas}/{item.desired_replicas}
                  </td>
                  <td>{item.unavailable_replicas}</td>
                  <td>
                    <span className={`badge ${item.healthy ? "healthy" : "critical"}`}>{item.healthy ? "healthy" : "unhealthy"}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card block">
        <h2>Restarts done by OpsPilot</h2>
        <Feedback loading={executions.loading && !executions.data} error={executions.error} onRetry={executions.reload} />
        {action.error && (
          <p role="alert" className="error">
            {action.error}
          </p>
        )}
        {lastVerdict && (
          <p role="status" className="notice">
            Verdict for {lastVerdict.deployment}: {lastVerdict.verdict}. {lastVerdict.message}
          </p>
        )}
        {executions.data && executions.data.items.length === 0 && <p className="muted">Nothing has been executed.</p>}
        {executions.data && executions.data.items.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Deployment</th>
                <th>Mode</th>
                <th>Result</th>
                <th>By</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {executions.data.items.map((item) => (
                <tr key={item.id}>
                  <td>{formatTime(item.started_at)}</td>
                  <td>
                    {item.deployment} <span className="muted small">{item.application_id}</span>
                  </td>
                  <td>{item.mode === "dry_run" ? "dry run" : "execute"}</td>
                  <td>
                    <StatusBadge value={item.status} />
                    <p className="muted small">{item.message}</p>
                  </td>
                  <td>{item.executed_by}</td>
                  <td>
                    {mayVerify && item.mode === "execute" && item.status === "succeeded" && (
                      <button type="button" disabled={!actor.valid || action.busy} onClick={() => void verify(item.id)}>
                        Verify
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card block">
        <h2>Checks after a restart</h2>
        <Feedback loading={verifications.loading && !verifications.data} error={verifications.error} onRetry={verifications.reload} />
        {verifications.data && verifications.data.items.length === 0 && <p className="muted">No checks yet.</p>}
        {verifications.data && verifications.data.items.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Deployment</th>
                <th>Verdict</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {verifications.data.items.map((item) => (
                <tr key={item.id}>
                  <td>{formatTime(item.finished_at)}</td>
                  <td>{item.deployment}</td>
                  <td>
                    <span className={`badge ${item.verdict === "resolved" ? "healthy" : item.verdict === "not_resolved" ? "critical" : "warn"}`}>{item.verdict}</span>
                  </td>
                  <td>{item.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}