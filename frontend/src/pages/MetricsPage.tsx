import { useState } from "react";

import type { MetricSnapshot, TargetInfo } from "../api/types";
import { Feedback } from "../components/Feedback";
import { NamespaceSelect } from "../components/NamespaceSelect";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

function mib(value: number | null): string {
  return value === null ? "-" : value.toFixed(0);
}

export function MetricsPage() {
  const [namespace, setNamespace] = useState("demo");
  const snapshot = useApi<MetricSnapshot>(`/api/v1/metrics/snapshot?namespace=${encodeURIComponent(namespace)}`);
  const targets = useApi<TargetInfo[]>("/api/v1/metrics/targets");

  return (
    <section>
      <div className="page-head">
        <h1>Metrics</h1>
        <NamespaceSelect value={namespace} onChange={setNamespace} />
        <button type="button" className="secondary" onClick={() => { snapshot.reload(); targets.reload(); }}>
          Refresh
        </button>
      </div>
      <p className="muted small">From Prometheus. Needs the Prometheus port-forward to be open.</p>

      <Feedback loading={snapshot.loading && !snapshot.data} error={snapshot.error} onRetry={snapshot.reload} />
      {snapshot.data && (
        <>
          {snapshot.data.findings.length > 0 && (
            <div className="card block">
              <h2>Findings</h2>
              <ul>
                {snapshot.data.findings.map((line, index) => (
                  <li key={index}>{line}</li>
                ))}
              </ul>
            </div>
          )}
          {snapshot.data.warnings.length > 0 && (
            <p className="notice">
              Partial data: {snapshot.data.warnings.join("; ")}
            </p>
          )}
          <div className="card block">
            <h2>Containers (taken {formatTime(snapshot.data.taken_at)})</h2>
            {snapshot.data.containers.length === 0 ? (
              <p className="muted">No containers.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Container</th>
                    <th>Restarts</th>
                    <th>Waiting</th>
                    <th>Last end</th>
                    <th>Memory (MiB)</th>
                    <th>CPU (cores)</th>
                  </tr>
                </thead>
                <tbody>
                  {snapshot.data.containers.map((item) => (
                    <tr key={`${item.pod}/${item.container}`}>
                      <td>{`${item.pod}/${item.container}`}</td>
                      <td>{item.restarts ?? "-"}</td>
                      <td>{item.waiting_reason ?? "-"}</td>
                      <td>{item.last_terminated_reason ?? "-"}</td>
                      <td>
                        {mib(item.memory_mib)} / {mib(item.memory_limit_mib)}
                      </td>
                      <td>{item.cpu_cores === null ? "-" : item.cpu_cores.toFixed(3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="card block">
            <h2>Deployments</h2>
            {snapshot.data.deployments.length === 0 ? (
              <p className="muted">No Deployments.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Deployment</th>
                    <th>Available / wanted</th>
                    <th>Health</th>
                  </tr>
                </thead>
                <tbody>
                  {snapshot.data.deployments.map((item) => (
                    <tr key={item.name}>
                      <td>{item.name}</td>
                      <td>
                        {item.available_replicas ?? "-"} / {item.desired_replicas ?? "-"}
                      </td>
                      <td>
                        <span className={`badge ${item.healthy ? "healthy" : "critical"}`}>{item.healthy ? "healthy" : "unhealthy"}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}

      <div className="card block">
        <h2>Prometheus targets</h2>
        <Feedback loading={targets.loading && !targets.data} error={targets.error} onRetry={targets.reload} />
        {targets.data && targets.data.length === 0 && <p className="muted">No targets.</p>}
        {targets.data && targets.data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Job</th>
                <th>Health</th>
                <th>Address</th>
                <th>Last error</th>
              </tr>
            </thead>
            <tbody>
              {targets.data.map((item, index) => (
                <tr key={index}>
                  <td>{item.job}</td>
                  <td>
                    <span className={`badge ${item.health === "up" ? "healthy" : "critical"}`}>{item.health}</span>
                  </td>
                  <td className="small">{item.scrape_url ?? "-"}</td>
                  <td className="small">{item.last_error ?? "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}