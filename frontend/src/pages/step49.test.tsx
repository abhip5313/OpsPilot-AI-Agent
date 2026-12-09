import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { setAuthToken } from "../api/client";
import type { Application, Approval, Execution, Incident, IncidentReport } from "../api/types";
import { AuthProvider } from "../auth/AuthContext";
import { VERA, mockApi } from "../test/mockApi";

afterEach(() => setAuthToken(null));

function open(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

const OFF = { "GET /api/v1/auth/status": { body: { enabled: false } } };
const NAMESPACES = { "GET /api/v1/k8s/namespaces": { body: [{ name: "demo", status: "Active" }] } };

const PENDING: Approval = {
  id: "ap1",
  incident_id: "inc1",
  application_id: "demo-api",
  environment: "development",
  cluster_id: "kind-local",
  namespace: "demo",
  action_type: "rollout_restart",
  deployment: "web-app",
  reason: "Pods keep crashing",
  requested_by: "bob",
  status: "pending",
  created_at: "2026-12-07T10:00:00Z",
  expires_at: "2026-12-07T11:00:00Z",
  decided_by: null,
  decided_at: null,
  decision_comment: null,
  valid_until: null,
  used_at: null,
};

const PAGE = (items: Approval[]) => ({ body: { total: items.length, count: items.length, items } });

function bodyOf(call: { init: RequestInit } | undefined): Record<string, unknown> {
  return JSON.parse(String(call?.init.body)) as Record<string, unknown>;
}

describe("approval center", () => {
  it("approves a request with the typed name and loads the list again", async () => {
    let loads = 0;
    const calls = mockApi({
      ...OFF,
      "GET /api/v1/approvals?limit=50&status=pending": () => (loads++ === 0 ? PAGE([PENDING]) : PAGE([])),
      "POST /api/v1/approvals/ap1/approve": { body: { ...PENDING, status: "approved" } },
    });
    const user = userEvent.setup();
    open("/approvals");
    expect(await screen.findByText("web-app")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Your name"), "alice");
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await user.click(screen.getByRole("button", { name: "Confirm approval" }));
    expect(await screen.findByText("No approvals match.")).toBeInTheDocument();
    expect(bodyOf(calls.find((call) => call.key === "POST /api/v1/approvals/ap1/approve"))).toEqual({ decided_by: "alice" });
  });

  it("needs a reason before a request can be rejected", async () => {
    mockApi({ ...OFF, "GET /api/v1/approvals?limit=50&status=pending": PAGE([PENDING]) });
    const user = userEvent.setup();
    open("/approvals");
    await screen.findByText("web-app");
    await user.type(screen.getByLabelText("Your name"), "alice");
    await user.click(screen.getByRole("button", { name: "Reject" }));
    const confirm = screen.getByRole("button", { name: "Confirm rejection" });
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText("Reason (required)"), "no");
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText("Reason (required)"), " not needed");
    expect(confirm).toBeEnabled();
  });

  it("executes only after the Deployment name is typed again", async () => {
    const approved: Approval = { ...PENDING, status: "approved", decided_by: "alice", valid_until: "2026-12-07T10:40:00Z" };
    const execution: Partial<Execution> = { id: "ex1", mode: "execute", status: "succeeded", message: "Restarted web-app" };
    const calls = mockApi({
      ...OFF,
      "GET /api/v1/approvals?limit=50&status=pending": PAGE([]),
      "GET /api/v1/approvals?limit=50&status=approved": PAGE([approved]),
      "POST /api/v1/approvals/ap1/execute": { body: execution },
    });
    const user = userEvent.setup();
    open("/approvals");
    await screen.findByText("No approvals match.");
    await user.selectOptions(screen.getByLabelText("Status"), "approved");
    await screen.findByText("web-app");
    await user.type(screen.getByLabelText("Your name"), "carol");
    await user.click(screen.getByRole("button", { name: "Execute" }));
    const go = screen.getByRole("button", { name: "Restart the Deployment" });
    expect(go).toBeDisabled();
    await user.type(screen.getByLabelText(/Type the Deployment name/), "web-app");
    expect(go).toBeEnabled();
    await user.click(go);
    expect(await screen.findByText("Done: Restarted web-app")).toBeInTheDocument();
    expect(bodyOf(calls.find((call) => call.key === "POST /api/v1/approvals/ap1/execute"))).toEqual({ executed_by: "carol", confirm_deployment: "web-app" });
  });

  it("shows no action buttons to a viewer", async () => {
    window.sessionStorage.setItem("opspilot.token", "tok");
    mockApi({
      "GET /api/v1/auth/status": { body: { enabled: true } },
      "GET /api/v1/auth/me": { body: VERA },
      "GET /api/v1/approvals?limit=50&status=pending": PAGE([PENDING]),
    });
    open("/approvals");
    expect(await screen.findByText("web-app")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Your name")).not.toBeInTheDocument();
  });

  it("lets an operator ask for a restart from the incident page", async () => {
    const incident: Incident = {
      id: "inc1", title: "demo-api keeps crashing", application_id: "demo-api", environment: "development", namespace: "demo",
      severity: "high", status: "open", created_at: "2026-12-07T10:00:00Z", updated_at: "2026-12-07T10:05:00Z",
    };
    const report: IncidentReport = {
      generated_at: "2026-12-07T10:10:00Z", outcome: "Still open.", root_cause: null, event_count: 0, timeline: [],
      incident: { ...incident, summary: "", signature_ids: [], findings: [], root_cause: null, resolution: null, resolved_at: null },
    };
    const calls = mockApi({
      ...OFF,
      "GET /api/v1/incidents/inc1/report": { body: report },
      "POST /api/v1/incidents/inc1/approvals": { status: 201, body: PENDING },
    });
    const user = userEvent.setup();
    open("/incidents/inc1");
    await screen.findByRole("heading", { name: "Ask for a restart" });
    await user.type(screen.getByLabelText("Your name"), "bob");
    await user.type(screen.getByLabelText("Deployment name"), "web-app");
    await user.type(screen.getByLabelText("Reason"), "Pods keep crashing");
    await user.click(screen.getByRole("button", { name: "Ask for approval" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Request sent");
    expect(bodyOf(calls.find((call) => call.key === "POST /api/v1/incidents/inc1/approvals"))).toEqual({
      deployment: "web-app", reason: "Pods keep crashing", requested_by: "bob",
    });
  });
});

describe("kubernetes and docker", () => {
  it("shows deployments, pods and events of a namespace", async () => {
    mockApi({
      ...OFF,
      ...NAMESPACES,
      "GET /api/v1/k8s/deployments?namespace=demo": {
        body: [{ name: "demo-api", namespace: "demo", application_id: "demo-api", desired_replicas: 1, ready_replicas: 0, updated_replicas: 1, available_replicas: 0, unavailable_replicas: 1, healthy: false }],
      },
      "GET /api/v1/k8s/pods?namespace=demo": {
        body: [{
          name: "demo-api-abc", namespace: "demo", application_id: "demo-api", phase: "Running", status_summary: "CrashLoopBackOff", ready: false, restart_count: 7,
          containers: [{ name: "app", ready: false, restart_count: 7, state: "waiting", reason: "CrashLoopBackOff", last_termination_reason: "OOMKilled" }],
        }],
      },
      "GET /api/v1/k8s/namespaces/demo/events?limit=30": {
        body: [{ type: "Warning", reason: "BackOff", message: "Back-off restarting", object_kind: "Pod", object_name: "demo-api-abc", count: 4, last_seen: "2026-12-07T10:00:00Z" }],
      },
    });
    open("/kubernetes");
    expect(await screen.findByText("demo-api-abc")).toBeInTheDocument();
    expect(screen.getByText(/last end: OOMKilled/)).toBeInTheDocument();
    expect(screen.getByText("unhealthy")).toBeInTheDocument();
    expect(await screen.findByText("BackOff x4")).toBeInTheDocument();
  });

  it("shows the resource use of a container", async () => {
    mockApi({
      ...OFF,
      "GET /api/v1/docker/containers?all=false": {
        body: [{ name: "web", short_id: "abc", image: "nginx", status: "running", health: "healthy", application_id: null, restart_count: 0, exit_code: null, oom_killed: false }],
      },
      "GET /api/v1/docker/containers/web/stats": { body: { name: "web", cpu_percent: 12.5, memory_usage_mb: 100, memory_limit_mb: 256, memory_percent: 39.1 } },
    });
    const user = userEvent.setup();
    open("/docker");
    expect(await screen.findByText("nginx")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Stats" }));
    expect(await screen.findByText(/CPU 12\.5%/)).toBeInTheDocument();
  });
});

describe("pipelines and deployments", () => {
  it("shows the runs of an application and the failed step of a run", async () => {
    const app: Application = {
      id: "demo-api", name: "Demo API", environment: "development", cluster_id: "kind-local", namespace: "demo",
      repository: "owner/repo", runtime: null, active: true, created_at: "x", updated_at: "x",
    };
    mockApi({
      ...OFF,
      "GET /api/v1/applications?active_only=true&limit=100": { body: { total: 1, items: [app] } },
      "GET /api/v1/cicd/applications/demo-api/runs?limit=20": {
        body: {
          application_id: "demo-api", repository: "owner/repo", total: 1, failed: 1, findings: [],
          runs: [{ run_id: 123, workflow_name: "CI", run_number: 5, status: "completed", conclusion: "failure", branch: "main", event: "push", commit_sha: "abcdef123456", actor: "bob", updated_at: "2026-12-07T10:00:00Z", url: null }],
        },
      },
      "GET /api/v1/cicd/applications/demo-api/runs/123/jobs": {
        body: { run_id: 123, findings: [], jobs: [{ job_id: 1, name: "build", status: "completed", conclusion: "failure", failed_steps: ["test"] }] },
      },
    });
    const user = userEvent.setup();
    open("/cicd");
    expect(await screen.findByText("Workflow runs of owner/repo (1 failed of 1)")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Jobs" }));
    expect(await screen.findByText(/failed step: test/)).toBeInTheDocument();
  });

  it("verifies a restart and shows the verdict", async () => {
    const execution: Execution = {
      id: "ex1", mode: "execute", status: "succeeded", code: null, message: "Restarted web-app", approval_id: "ap1", incident_id: "inc1",
      application_id: "demo-api", cluster_id: "kind-local", namespace: "demo", action_type: "rollout_restart", deployment: "web-app",
      executed_by: "carol", restarted_at: "2026-12-07T10:00:00Z", started_at: "2026-12-07T10:00:00Z", finished_at: "2026-12-07T10:00:01Z",
    };
    const calls = mockApi({
      ...OFF,
      ...NAMESPACES,
      "GET /api/v1/k8s/deployments?namespace=demo": { body: [] },
      "GET /api/v1/executions?limit=20": { body: { total: 1, count: 1, items: [execution] } },
      "GET /api/v1/verifications?limit=10": { body: { total: 0, count: 0, items: [] } },
      "POST /api/v1/executions/ex1/verify": {
        body: { id: "v1", execution_id: "ex1", incident_id: "inc1", application_id: "demo-api", deployment: "web-app", verified_by: "dave", verdict: "resolved", message: "Rollout complete.", incident_resolved: true, finished_at: "2026-12-07T10:02:00Z" },
      },
    });
    const user = userEvent.setup();
    open("/deployments");
    const verify = await screen.findByRole("button", { name: "Verify" });
    expect(verify).toBeDisabled();
    await user.type(screen.getByLabelText("Your name"), "dave");
    expect(verify).toBeEnabled();
    await user.click(verify);
    expect(await screen.findByRole("status")).toHaveTextContent("Verdict for web-app: resolved");
    expect(bodyOf(calls.find((call) => call.key === "POST /api/v1/executions/ex1/verify"))).toEqual({ verified_by: "dave", wait_seconds: 0 });
  });
});