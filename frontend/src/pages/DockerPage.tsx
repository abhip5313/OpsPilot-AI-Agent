import { useState } from "react";

import type { ContainerLogs, ContainerStats, DockerContainer } from "../api/types";
import { Feedback } from "../components/Feedback";
import { useApi } from "../hooks/useApi";

type View = { name: string; kind: "stats" | "logs" };

export function DockerPage() {
  const [showAll, setShowAll] = useState(false);
  const [view, setView] = useState<View | null>(null);
  const containers = useApi<DockerContainer[]>(`/api/v1/docker/containers?all=${showAll}`);
  const name = view ? encodeURIComponent(view.name) : "";
  const stats = useApi<ContainerStats>(view?.kind === "stats" ? `/api/v1/docker/containers/${name}/stats` : null);
  const logs = useApi<ContainerLogs>(view?.kind === "logs" ? `/api/v1/docker/containers/${name}/logs?tail=100` : null);

  return (
    <section>
      <div className="page-head">
        <h1>Docker</h1>
        <label className="inline">
          <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} style={{ width: "auto" }} />
          Show stopped containers too
        </label>
      </div>
      <Feedback loading={containers.loading && !containers.data} error={containers.error} onRetry={containers.reload} />
      {containers.data && (
        <div className="card block">
          {containers.data.length === 0 ? (
            <p className="muted">No containers.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Container</th>
                  <th>Image</th>
                  <th>Status</th>
                  <th>Health</th>
                  <th>Application</th>
                  <th>Restarts</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {containers.data.map((item) => (
                  <tr key={item.name}>
                    <td>{item.name}</td>
                    <td className="small">{item.image}</td>
                    <td>
                      {item.status}
                      {item.oom_killed && <span className="badge critical">OOMKilled</span>}
                      {item.exit_code !== null && item.exit_code !== 0 && <span className="muted small"> exit {item.exit_code}</span>}
                    </td>
                    <td>
                      <span className={`badge ${item.health === "healthy" ? "healthy" : item.health === "unhealthy" ? "critical" : ""}`}>{item.health}</span>
                    </td>
                    <td>{item.application_id ?? "-"}</td>
                    <td>{item.restart_count}</td>
                    <td className="actions">
                      <button type="button" className="secondary" onClick={() => setView({ name: item.name, kind: "stats" })}>
                        Stats
                      </button>
                      <button type="button" className="secondary" onClick={() => setView({ name: item.name, kind: "logs" })}>
                        Logs
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
      {view?.kind === "stats" && (
        <div className="card block">
          <h2>Resource use of {view.name}</h2>
          <Feedback loading={stats.loading && !stats.data} error={stats.error} onRetry={stats.reload} />
          {stats.data && (
            <p>
              CPU {stats.data.cpu_percent.toFixed(1)}%, memory {stats.data.memory_usage_mb.toFixed(1)} MB
              {stats.data.memory_limit_mb !== null && ` of ${stats.data.memory_limit_mb.toFixed(0)} MB`}
              {stats.data.memory_percent !== null && ` (${stats.data.memory_percent.toFixed(1)}%)`}
            </p>
          )}
        </div>
      )}
      {view?.kind === "logs" && (
        <div className="card block">
          <h2>Last lines of {view.name}</h2>
          <Feedback loading={logs.loading && !logs.data} error={logs.error} onRetry={logs.reload} />
          {logs.data && <pre className="hint">{logs.data.lines.length ? logs.data.lines.join("\n") : "No log lines."}</pre>}
        </div>
      )}
    </section>
  );
}