import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { setAuthToken } from "../api/client";
import type { Alert, User } from "../api/types";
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
const ON = { "GET /api/v1/auth/status": { body: { enabled: true } } };
const NAMESPACES = { "GET /api/v1/k8s/namespaces": { body: [{ name: "demo", status: "Active" }] } };
const ADMIN: User = { ...VERA, id: "u0", username: "root", role: "admin" };

function bodyOf(call: { init: RequestInit } | undefined): Record<string, unknown> {
  return JSON.parse(String(call?.init.body)) as Record<string, unknown>;
}

const LOG_URL = "GET /api/v1/logs/search?namespace=demo&since_minutes=15&limit=100";

describe("logs explorer", () => {
  it("shows log lines and searches again with a text filter", async () => {
    const calls = mockApi({
      ...OFF,
      ...NAMESPACES,
      "GET /api/v1/logs/applications": { body: ["demo-api"] },
      [LOG_URL]: { body: { query: "{namespace=demo}", count: 1, entries: [{ timestamp: "2026-12-07T10:00:00Z", namespace: "demo", pod: "p1", container: "app", application: "demo-api", line: "started fine" }] } },
      [`${LOG_URL}&contains=OOM`]: { body: { query: "q", count: 1, entries: [{ timestamp: "2026-12-07T10:01:00Z", namespace: "demo", pod: "p1", container: "app", application: "demo-api", line: "OOM happened" }] } },
    });
    const user = userEvent.setup();
    open("/logs");
    expect(await screen.findByText("started fine")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Text"), "OOM");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("OOM happened")).toBeInTheDocument();
    expect(calls.some((call) => call.key === `${LOG_URL}&contains=OOM`)).toBe(true);
  });

  it("shows Kubernetes events on the events tab", async () => {
    mockApi({
      ...OFF,
      ...NAMESPACES,
      "GET /api/v1/logs/applications": { body: [] },
      [LOG_URL]: { body: { query: "q", count: 0, entries: [] } },
      "GET /api/v1/logs/events?namespace=demo&since_minutes=15&limit=100": {
        body: { query: "q", count: 1, warning_count: 1, entries: [{ timestamp: "2026-12-07T10:00:00Z", object_name: "demo-api-abc", kind: "Pod", reason: "BackOff", event_type: "Warning", count: 3, message: "Back-off restarting" }] },
      },
    });
    const user = userEvent.setup();
    open("/logs");
    await screen.findByText("No log lines match.");
    await user.click(screen.getByRole("button", { name: "Events" }));
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Back-off restarting")).toBeInTheDocument();
    expect(screen.getByText("BackOff x3")).toBeInTheDocument();
  });
});

describe("metrics", () => {
  it("shows containers, findings and Prometheus targets", async () => {
    mockApi({
      ...OFF,
      ...NAMESPACES,
      "GET /api/v1/metrics/snapshot?namespace=demo": {
        body: {
          namespace: "demo", taken_at: "2026-12-07T10:00:00Z", deployments: [{ name: "demo-api", desired_replicas: 1, available_replicas: 0, healthy: false }], warnings: [],
          findings: ["demo-api-abc/app was OOMKilled"],
          containers: [{ pod: "demo-api-abc", container: "app", restarts: 7, waiting_reason: "CrashLoopBackOff", last_terminated_reason: "OOMKilled", memory_mib: 120, memory_limit_mib: 128, cpu_cores: 0.01, oom_killed: true, crash_looping: true }],
        },
      },
      "GET /api/v1/metrics/targets": { body: [{ job: "kubelet", health: "down", last_error: "timeout", scrape_url: "http://x/metrics" }] },
    });
    open("/metrics");
    expect(await screen.findByText("demo-api-abc/app")).toBeInTheDocument();
    expect(screen.getByText("demo-api-abc/app was OOMKilled")).toBeInTheDocument();
    expect(await screen.findByText("down")).toBeInTheDocument();
  });
});

describe("ai chat", () => {
  it("sends a message and continues the same conversation", async () => {
    const calls = mockApi({
      ...OFF,
      "POST /api/v1/chat": { body: { thread_id: "t1", reply: "Hi there", tools_used: ["get_pod_status"] } },
    });
    const user = userEvent.setup();
    open("/chat");
    await user.type(await screen.findByLabelText("Message"), "hello");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Hi there")).toBeInTheDocument();
    expect(screen.getByText("get_pod_status")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Message"), "and now?");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getAllByText("Hi there")).toHaveLength(2));
    const posts = calls.filter((call) => call.key === "POST /api/v1/chat");
    expect(bodyOf(posts[0])).toEqual({ message: "hello" });
    expect(bodyOf(posts[1])).toEqual({ message: "and now?", thread_id: "t1" });
  });

  it("shows the error of the server when the model fails", async () => {
    mockApi({ ...OFF, "POST /api/v1/chat": { status: 502, body: { detail: "The language model failed" } } });
    const user = userEvent.setup();
    open("/chat");
    await user.type(await screen.findByLabelText("Message"), "hello");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The language model failed");
  });

  it("does not offer the chat to a viewer", async () => {
    window.sessionStorage.setItem("opspilot.token", "tok");
    mockApi({ ...ON, "GET /api/v1/auth/me": { body: VERA } });
    open("/chat");
    expect(await screen.findByText(/needs the operator role/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Message")).not.toBeInTheDocument();
  });
});

const EMPTY_SCANS = {
  summary: { generated_at: "2026-12-09T10:00:00Z", directory_exists: false, reports: 0, findings: 0, fixable: 0, by_severity: { critical: 0, high: 0, medium: 0, low: 0, unknown: 0 }, by_kind: { vulnerability: 0, secret: 0, misconfiguration: 0 }, newest_scan: null, errors: 0 },
  reports: { directory_exists: false, reports: [], errors: [] },
};

describe("security", () => {
  const ALERT: Alert = {
    id: "al1", created_at: "2026-12-07T10:00:00Z", incident_id: "inc1", application_id: "demo-api", environment: "development",
    severity: "high", kind: "incident_opened", title: "demo-api is crash looping", message: "Opened", status: "new", acknowledged_at: null,
  };

  it("lists alerts, acknowledges one and shows the audit trail", async () => {
    let loads = 0;
    const calls = mockApi({
      ...OFF,
      "GET /api/v1/alerts?limit=20&offset=0": () => ({ body: { total: 1, count: 1, items: [loads++ === 0 ? ALERT : { ...ALERT, status: "acknowledged" }] } }),
      "GET /api/v1/security/summary": { body: EMPTY_SCANS.summary },
      "GET /api/v1/security/reports": { body: EMPTY_SCANS.reports },
      "POST /api/v1/alerts/al1/acknowledge": { body: { ...ALERT, status: "acknowledged" } },
      "GET /api/v1/audit?limit=50&offset=0": {
        body: { total: 1, count: 1, items: [{ id: 1, created_at: "2026-12-07T10:00:00Z", event: "approval_requested", incident_id: "inc1", application_id: "demo-api", actor: "bob", details: { deployment: "web-app" } }] },
      },
    });
    const user = userEvent.setup();
    open("/security");
    expect(await screen.findByText("demo-api is crash looping")).toBeInTheDocument();
    expect(await screen.findByText("approval_requested")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Acknowledge" }));
    await screen.findByText("acknowledged", { selector: ".badge" });
    expect(calls.some((call) => call.key === "POST /api/v1/alerts/al1/acknowledge")).toBe(true);
  });

  it("hides the audit trail from a viewer", async () => {
    window.sessionStorage.setItem("opspilot.token", "tok");
    mockApi({
      ...ON,
      "GET /api/v1/auth/me": { body: VERA },
      "GET /api/v1/alerts?limit=20&offset=0": { body: { total: 0, count: 0, items: [] } },
    });
    open("/security");
    expect(await screen.findByText("No alerts match.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Audit trail" })).not.toBeInTheDocument();
  });
});

describe("settings", () => {
  const HEALTH = {
    "GET /health": { body: { status: "ok", app: "OpsPilot AI", environment: "development" } },
    "GET /health/ready": { body: { ready: true, llm_provider: "ollama", event_backend: "memory", redis_ok: null, ollama: null } },
  };

  it("shows the state of the server and says that login is off", async () => {
    mockApi({ ...OFF, ...HEALTH });
    open("/settings");
    expect(await screen.findByText("ollama")).toBeInTheDocument();
    expect(screen.getByText("ready")).toBeInTheDocument();
    expect(screen.getByText(/there are no users to manage/)).toBeInTheDocument();
  });

  it("changes the own password only when the new one is long enough", async () => {
    window.sessionStorage.setItem("opspilot.token", "tok");
    const calls = mockApi({ ...ON, ...HEALTH, "GET /api/v1/auth/me": { body: VERA }, "POST /api/v1/auth/password": { status: 204 } });
    const user = userEvent.setup();
    open("/settings");
    await user.type(await screen.findByLabelText("Current password"), "old-password-1");
    await user.type(screen.getByLabelText("New password"), "short");
    const change = screen.getByRole("button", { name: "Change password" });
    expect(change).toBeDisabled();
    await user.type(screen.getByLabelText("New password"), "-and-much-longer");
    expect(change).toBeEnabled();
    await user.click(change);
    expect(await screen.findByRole("status")).toHaveTextContent("Password changed.");
    expect(bodyOf(calls.find((call) => call.key === "POST /api/v1/auth/password"))).toEqual({ current_password: "old-password-1", new_password: "short-and-much-longer" });
    expect(calls.some((call) => call.key === "GET /api/v1/users")).toBe(false);
  });

  it("lets an administrator disable a user", async () => {
    window.sessionStorage.setItem("opspilot.token", "tok");
    const calls = mockApi({
      ...ON,
      ...HEALTH,
      "GET /api/v1/auth/me": { body: ADMIN },
      "GET /api/v1/users": { body: [ADMIN, VERA] },
      "PATCH /api/v1/users/vera": { body: { ...VERA, disabled: true } },
    });
    const user = userEvent.setup();
    open("/settings");
    const row = (await screen.findByText("vera")).closest("tr")!;
    await user.click(within(row).getByRole("button", { name: "Disable" }));
    await screen.findAllByText("active");
    expect(bodyOf(calls.find((call) => call.key === "PATCH /api/v1/users/vera"))).toEqual({ disabled: true });
  });
});