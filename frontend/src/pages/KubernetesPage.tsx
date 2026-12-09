import { useState } from "react";
import { Link } from "react-router";

import type { DeploymentInfo, K8sEventInfo, PodInfo } from "../api/types";
import { Feedback } from "../components/Feedback";
import { NamespaceSelect } from "../components/NamespaceSelect";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

export function KubernetesPage() {
  const [namespace, setNamespace] = useState("demo");
  const ns = encodeURIComponent(namespace);
  const pods = useApi<PodInfo[]>(`/api/v1/k8s/pods?namespace=${ns}`);
  const deployments = useApi<DeploymentInfo[]>(`/api/v1/k8s/deployments?namespace=${ns}`);
  const events = useApi<K8sEventInfo[]>(`/api/v1/k8s/namespaces/${ns}/events?limit=30`);

  return (
    <section>
      <div className="page-head">
        <h1>Kubernetes</h1>
        <NamespaceSelect value={namespace} onChange={setNamespace} />
      </div>

      <div className="card block">
        <h2>Deployments</h2>
        <Feedback loading={deployments.loading && !deployments.data} error={deployments.error} onRetry={deployments.reload} />
        {deployments.data && deployments.data.length === 0 && <p className="muted">No Deployments in this namespace.</p>}
        {deployments.data && deployments.data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Deployment</th>
                <th>Ready</th>
                <th>Updated</th>
                <th>Available</th>
                <th>Health</th>
              </tr>
            </thead>
            <tbody>
              {deployments.data.map((item) => (
                <tr key={item.name}>
                  <td>
                    {item.name}
                    {item.application_id && (
                      <>
                        {" "}
                        <Link to={`/applications/${item.application_id}`} className="small">
                          {item.application_id}
                        </Link>
                      </>
                    )}
                  </td>
                  <td>
                    {item.ready_replicas}/{item.desired_replicas}
                  </td>
                  <td>{item.updated_replicas}</td>
                  <td>{item.available_replicas}</td>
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
        <h2>Pods</h2>
        <Feedback loading={pods.loading && !pods.data} error={pods.error} onRetry={pods.reload} />
        {pods.data && pods.data.length === 0 && <p className="muted">No pods in this namespace.</p>}
        {pods.data && pods.data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Pod</th>
                <th>Status</th>
                <th>Restarts</th>
                <th>Containers</th>
              </tr>
            </thead>
            <tbody>
              {pods.data.map((pod) => (
                <tr key={pod.name}>
                  <td>{pod.name}</td>
                  <td>
                    <span className={`badge ${pod.ready ? "healthy" : "warn"}`}>{pod.status_summary}</span>
                  </td>
                  <td>{pod.restart_count}</td>
                  <td className="small">
                    {pod.containers.map((container) => (
                      <div key={container.name}>
                        {container.name}: {container.state}
                        {container.reason ? ` (${container.reason})` : ""}
                        {container.last_termination_reason ? `, last end: ${container.last_termination_reason}` : ""}
                      </div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card block">
        <h2>Events</h2>
        <Feedback loading={events.loading && !events.data} error={events.error} onRetry={events.reload} />
        {events.data && events.data.length === 0 && <p className="muted">No events.</p>}
        {events.data && events.data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Last seen</th>
                <th>Type</th>
                <th>Object</th>
                <th>Reason</th>
                <th>Message</th>
              </tr>
            </thead>
            <tbody>
              {events.data.map((event, index) => (
                <tr key={index}>
                  <td>{formatTime(event.last_seen)}</td>
                  <td>
                    <span className={`badge ${event.type === "Warning" ? "warn" : ""}`}>{event.type}</span>
                  </td>
                  <td>
                    {event.object_kind}/{event.object_name}
                  </td>
                  <td>
                    {event.reason}
                    {event.count > 1 ? ` x${event.count}` : ""}
                  </td>
                  <td>{event.message}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}