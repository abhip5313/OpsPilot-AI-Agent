import { useState, type FormEvent } from "react";

import type { EventSearchResult, LogSearchResult } from "../api/types";
import { Feedback } from "../components/Feedback";
import { NamespaceSelect } from "../components/NamespaceSelect";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

type Tab = "logs" | "events";

function buildPath(tab: Tab, namespace: string, application: string, contains: string, minutes: string, warningsOnly: boolean): string {
  const params = new URLSearchParams({ namespace, since_minutes: minutes, limit: "100" });
  if (application) params.set("application", application);
  if (contains.trim()) params.set("contains", contains.trim());
  if (tab === "events") {
    if (warningsOnly) params.set("warnings_only", "true");
    return `/api/v1/logs/events?${params.toString()}`;
  }
  return `/api/v1/logs/search?${params.toString()}`;
}

export function LogsPage() {
  const [tab, setTab] = useState<Tab>("logs");
  const [namespace, setNamespace] = useState("demo");
  const [application, setApplication] = useState("");
  const [contains, setContains] = useState("");
  const [minutes, setMinutes] = useState("15");
  const [warningsOnly, setWarningsOnly] = useState(false);
  // The search runs when the button is pressed (not on every key), so "applied" is what was asked last.
  const [applied, setApplied] = useState<{ tab: Tab; path: string }>({ tab: "logs", path: buildPath("logs", "demo", "", "", "15", false) });

  const apps = useApi<string[]>("/api/v1/logs/applications");
  const logs = useApi<LogSearchResult>(applied.tab === "logs" ? applied.path : null);
  const events = useApi<EventSearchResult>(applied.tab === "events" ? applied.path : null);

  function submit(event: FormEvent) {
    event.preventDefault();
    setApplied({ tab, path: buildPath(tab, namespace, application, contains, minutes, warningsOnly) });
  }

  return (
    <section>
      <h1>Logs Explorer</h1>
      <div className="actions block">
        <button type="button" className={tab === "logs" ? "" : "secondary"} onClick={() => setTab("logs")}>
          Logs
        </button>
        <button type="button" className={tab === "events" ? "" : "secondary"} onClick={() => setTab("events")}>
          Events
        </button>
      </div>
      <form onSubmit={submit} className="card block filters">
        <NamespaceSelect value={namespace} onChange={setNamespace} />
        <label className="inline">
          Application
          <select value={application} onChange={(e) => setApplication(e.target.value)}>
            <option value="">All</option>
            {(apps.data ?? []).map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label className="inline">
          Text
          <input value={contains} onChange={(e) => setContains(e.target.value)} maxLength={100} placeholder="case-sensitive" />
        </label>
        <label className="inline">
          Last
          <select value={minutes} onChange={(e) => setMinutes(e.target.value)}>
            <option value="15">15 minutes</option>
            <option value="60">1 hour</option>
            <option value="360">6 hours</option>
            <option value="1440">24 hours</option>
          </select>
        </label>
        {tab === "events" && (
          <label className="inline">
            <input type="checkbox" checked={warningsOnly} onChange={(e) => setWarningsOnly(e.target.checked)} style={{ width: "auto" }} />
            Warnings only
          </label>
        )}
        <button type="submit">Search</button>
      </form>

      {applied.tab === "logs" && (
        <>
          <Feedback loading={logs.loading && !logs.data} error={logs.error} onRetry={logs.reload} />
          {logs.data && (
            <div className="card block">
              <h2>{logs.data.count} log line(s), oldest first</h2>
              {logs.data.entries.length === 0 ? (
                <p className="muted">No log lines match.</p>
              ) : (
                <table>
                  <tbody>
                    {logs.data.entries.map((entry, index) => (
                      <tr key={index}>
                        <td className="small nowrap">{formatTime(entry.timestamp)}</td>
                        <td className="small">
                          {entry.pod ?? "-"}
                          {entry.container ? `/${entry.container}` : ""}
                        </td>
                        <td className="logline">{entry.line}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <p className="muted small">Secrets are hidden by the server. Query: {logs.data.query}</p>
            </div>
          )}
        </>
      )}

      {applied.tab === "events" && (
        <>
          <Feedback loading={events.loading && !events.data} error={events.error} onRetry={events.reload} />
          {events.data && (
            <div className="card block">
              <h2>
                {events.data.count} event(s), {events.data.warning_count} warning(s)
              </h2>
              {events.data.entries.length === 0 ? (
                <p className="muted">No events match.</p>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>Time</th>
                      <th>Type</th>
                      <th>Object</th>
                      <th>Reason</th>
                      <th>Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {events.data.entries.map((entry, index) => (
                      <tr key={index}>
                        <td className="small nowrap">{formatTime(entry.timestamp)}</td>
                        <td>
                          <span className={`badge ${entry.event_type === "Warning" ? "warn" : ""}`}>{entry.event_type ?? "-"}</span>
                        </td>
                        <td>
                          {entry.kind ?? "-"}/{entry.object_name ?? "-"}
                        </td>
                        <td>
                          {entry.reason ?? "-"}
                          {entry.count && entry.count > 1 ? ` x${entry.count}` : ""}
                        </td>
                        <td>{entry.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}