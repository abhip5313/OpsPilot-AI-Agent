import { useState } from "react";

import type { ApplicationPage, PipelineStatus, RunJobs } from "../api/types";
import { Feedback } from "../components/Feedback";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

function runBadge(status: string, conclusion: string | null): string {
  if (status !== "completed") return "warn";
  if (conclusion === "success") return "healthy";
  return "critical";
}

export function CicdPage() {
  const apps = useApi<ApplicationPage>("/api/v1/applications?active_only=true&limit=100");
  const [chosen, setChosen] = useState("");
  const [runId, setRunId] = useState<number | null>(null);

  const withRepo = (apps.data?.items ?? []).filter((app) => app.repository);
  const selected = chosen || withRepo[0]?.id || "";
  const id = encodeURIComponent(selected);
  const status = useApi<PipelineStatus>(selected ? `/api/v1/cicd/applications/${id}/runs?limit=20` : null);
  const jobs = useApi<RunJobs>(selected && runId !== null ? `/api/v1/cicd/applications/${id}/runs/${runId}/jobs` : null);

  return (
    <section>
      <div className="page-head">
        <h1>CI/CD Pipelines</h1>
        <label className="inline">
          Application
          <select
            value={selected}
            onChange={(e) => {
              setChosen(e.target.value);
              setRunId(null);
            }}
          >
            {withRepo.map((app) => (
              <option key={app.id} value={app.id}>
                {app.name} ({app.repository})
              </option>
            ))}
          </select>
        </label>
      </div>
      <Feedback loading={apps.loading && !apps.data} error={apps.error} onRetry={apps.reload} />
      {apps.data && withRepo.length === 0 && <p className="muted">No application has a GitHub repository registered.</p>}

      {selected && (
        <>
          <Feedback loading={status.loading && !status.data} error={status.error} onRetry={status.reload} />
          {status.data && (
            <div className="card block">
              <h2>
                Workflow runs of {status.data.repository} ({status.data.failed} failed of {status.data.total})
              </h2>
              {status.data.findings.length > 0 && (
                <ul>
                  {status.data.findings.map((line, index) => (
                    <li key={index}>{line}</li>
                  ))}
                </ul>
              )}
              {status.data.runs.length === 0 ? (
                <p className="muted">No runs.</p>
              ) : (
                <table>
                  <thead>
                    <tr>
                      <th>Workflow</th>
                      <th>Result</th>
                      <th>Branch</th>
                      <th>Event</th>
                      <th>Commit</th>
                      <th>By</th>
                      <th>Updated</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {status.data.runs.map((run) => (
                      <tr key={run.run_id}>
                        <td>
                          {run.workflow_name} #{run.run_number}
                        </td>
                        <td>
                          <span className={`badge ${runBadge(run.status, run.conclusion)}`}>{run.conclusion ?? run.status}</span>
                        </td>
                        <td>{run.branch ?? "-"}</td>
                        <td>{run.event}</td>
                        <td className="small">{run.commit_sha.slice(0, 7)}</td>
                        <td>{run.actor ?? "-"}</td>
                        <td>{formatTime(run.updated_at)}</td>
                        <td className="actions">
                          <button type="button" className="secondary" onClick={() => setRunId(run.run_id)}>
                            Jobs
                          </button>
                          {run.url && run.url.startsWith("https://") && (
                            <a href={run.url} target="_blank" rel="noreferrer noopener" className="small">
                              GitHub
                            </a>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
          {runId !== null && (
            <div className="card block">
              <h2>Jobs of run {runId}</h2>
              <Feedback loading={jobs.loading && !jobs.data} error={jobs.error} onRetry={jobs.reload} />
              {jobs.data && jobs.data.jobs.length === 0 && <p className="muted">No jobs.</p>}
              {jobs.data && jobs.data.jobs.length > 0 && (
                <ul>
                  {jobs.data.jobs.map((job) => (
                    <li key={job.job_id}>
                      {job.name} <span className={`badge ${runBadge(job.status, job.conclusion)}`}>{job.conclusion ?? job.status}</span>
                      {job.failed_steps.length > 0 && <span className="error small"> failed step: {job.failed_steps.join(", ")}</span>}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}