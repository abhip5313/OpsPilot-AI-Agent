import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { setAuthToken } from "../api/client";
import type { ApplicationHealthPage, Incident, IncidentAnalysis, IncidentReport } from "../api/types";
import { AuthProvider } from "../auth/AuthContext";
import { API, OVERVIEW, VERA, mockApi } from "../test/mockApi";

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

const INCIDENT: Incident = {
  id: "inc1",
  title: "demo-api keeps crashing",
  application_id: "demo-api",
  environment: "development",
  namespace: "demo",
  severity: "high",
  status: "open",
  created_at: "2026-12-07T10:00:00Z",
  updated_at: "2026-12-07T10:05:00Z",
};

const ANALYSIS: IncidentAnalysis = {
  id: "an1",
  incident_id: "inc1",
  created_at: "2026-12-07T10:06:00Z",
  trigger: "auto",
  status: "problem_found",
  root_cause_id: "oom_killed",
  confidence: "high",
  summary: "The container ran out of memory.",
  error: null,
  diagnosis: {
    causes: [
      { id: "oom_killed", title: "Out of memory", severity: "high", confidence: "high", score: 0.9, symptom: false, explanation: "Memory limit too low.", evidence: ["pod: OOMKilled"], guides: [] },
    ],
    remediation: [{ order: 1, kind: "change", text: "Restart the deployment", command_hint: null, requires_approval: true }],
    warnings: [],
  },
};

describe("overview", () => {
  it("replaces the numbers when the live stream sends a new overview", async () => {
    const changed = { ...OVERVIEW, incidents: { ...OVERVIEW.incidents, active: 42 } };
    const encoder = new TextEncoder();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const path = String(url).replace(API, "");
        if (path === "/api/v1/auth/status") return new Response(JSON.stringify({ enabled: false }), { status: 200 });
        if (path === "/api/v1/dashboard/overview") return new Response(JSON.stringify(OVERVIEW), { status: 200 });
        if (path === "/api/v1/dashboard/stream") {
          const body = new ReadableStream({
            start(controller) {
              controller.enqueue(encoder.encode(`event: overview\ndata: ${JSON.stringify(changed)}\n\n`));
            },
          });
          return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
        }
        throw new Error(`Unexpected call: ${path}`);
      }),
    );
    open("/overview");
    expect(await screen.findByText("42")).toBeInTheDocument();
    expect(screen.getByText("Live updates: on")).toBeInTheDocument();
  });

  it("still shows the numbers when the live stream is not available", async () => {
    mockApi({ ...OFF, "GET /api/v1/dashboard/overview": { body: { ...OVERVIEW, recent_incidents: [INCIDENT] } } });
    open("/overview");
    expect(await screen.findByText("demo-api keeps crashing")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/Live updates: off/)).toBeInTheDocument());
  });
});

describe("applications", () => {
  const PAGE: ApplicationHealthPage = {
    generated_at: "2026-12-07T10:00:00Z",
    total: 1,
    truncated: false,
    items: [
      { id: "demo-api", name: "Demo API", environment: "development", cluster_id: "kind-local", namespace: "demo", active: true, state: "critical", active_incidents: 2, highest_severity: "critical", latest_incident: INCIDENT },
    ],
  };

  it("lists applications and asks for one environment when the filter changes", async () => {
    const calls = mockApi({
      ...OFF,
      "GET /api/v1/dashboard/applications": { body: PAGE },
      "GET /api/v1/dashboard/applications?environment=production": { body: { ...PAGE, total: 0, items: [] } },
    });
    const user = userEvent.setup();
    open("/applications");
    expect(await screen.findByRole("link", { name: "Demo API" })).toHaveAttribute("href", "/applications/demo-api");
    expect(screen.getByText("critical", { selector: ".badge.critical" })).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Environment"), "production");
    expect(await screen.findByText(/No applications are registered in production/)).toBeInTheDocument();
    expect(calls.some((call) => call.key === "GET /api/v1/dashboard/applications?environment=production")).toBe(true);
  });

  it("shows one application and its incidents", async () => {
    mockApi({
      ...OFF,
      "GET /api/v1/applications/demo-api": {
        body: { id: "demo-api", name: "Demo API", environment: "development", cluster_id: "kind-local", namespace: "demo", repository: null, runtime: null, active: true, created_at: "x", updated_at: "x" },
      },
      "GET /api/v1/incidents?application_id=demo-api&limit=20": { body: { total: 1, count: 1, items: [INCIDENT] } },
    });
    open("/applications/demo-api");
    expect(await screen.findByRole("heading", { name: "Demo API" })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "demo-api keeps crashing" })).toBeInTheDocument();
  });
});

describe("incidents", () => {
  it("filters by status, goes back to the first page and shows the paging text", async () => {
    const calls = mockApi({
      ...OFF,
      "GET /api/v1/incidents?limit=20&offset=0": { body: { total: 1, count: 1, items: [INCIDENT] } },
      "GET /api/v1/incidents?limit=20&offset=0&status=resolved": { body: { total: 0, count: 0, items: [] } },
    });
    const user = userEvent.setup();
    open("/incidents");
    expect(await screen.findByRole("link", { name: "demo-api keeps crashing" })).toBeInTheDocument();
    expect(screen.getByText("1-1 of 1")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Status"), "resolved");
    expect(await screen.findByText("No incidents match.")).toBeInTheDocument();
    expect(calls.some((call) => call.key.endsWith("status=resolved"))).toBe(true);
  });

  it("shows an incident with its outcome and timeline", async () => {
    const report: IncidentReport = {
      generated_at: "2026-12-07T10:10:00Z",
      outcome: "Still open.",
      root_cause: null,
      event_count: 1,
      timeline: [{ at: "2026-12-07T10:00:00Z", kind: "event", text: "Pod was OOMKilled" }],
      incident: { ...INCIDENT, summary: "s", signature_ids: [], findings: ["logs: out of memory"], root_cause: null, resolution: null, resolved_at: null },
    };
    mockApi({ ...OFF, "GET /api/v1/incidents/inc1/report": { body: report } });
    open("/incidents/inc1");
    expect(await screen.findByRole("heading", { name: "demo-api keeps crashing" })).toBeInTheDocument();
    expect(screen.getByText("Still open.")).toBeInTheDocument();
    expect(screen.getByText("Pod was OOMKilled")).toBeInTheDocument();
    expect(screen.getByText("logs: out of memory")).toBeInTheDocument();
  });

  it("says so when an incident does not exist", async () => {
    mockApi({ ...OFF, "GET /api/v1/incidents/nope/report": { status: 404, body: { detail: "Incident not found" } } });
    open("/incidents/nope");
    expect(await screen.findByRole("alert")).toHaveTextContent("Incident not found");
  });
});

describe("root cause analysis", () => {
  const INCIDENT_DETAIL = { ...INCIDENT, summary: "", signature_ids: [], findings: [], root_cause: null, resolution: null, resolved_at: null };

  it("shows causes with evidence and a plan that needs approval", async () => {
    mockApi({
      ...OFF,
      "GET /api/v1/incidents/inc1": { body: INCIDENT_DETAIL },
      "GET /api/v1/incidents/inc1/analyses?limit=1": { body: [ANALYSIS] },
    });
    open("/rca/inc1");
    expect(await screen.findByText("The container ran out of memory.")).toBeInTheDocument();
    expect(screen.getByText("pod: OOMKilled")).toBeInTheDocument();
    expect(screen.getByText("root cause")).toBeInTheDocument();
    expect(screen.getByText("needs approval")).toBeInTheDocument();
  });

  it("runs a new analysis by hand and shows its result", async () => {
    mockApi({
      ...OFF,
      "GET /api/v1/incidents/inc1": { body: INCIDENT_DETAIL },
      "GET /api/v1/incidents/inc1/analyses?limit=1": { body: [] },
      "POST /api/v1/incidents/inc1/analyze": { body: { ...ANALYSIS, trigger: "manual", summary: "Fresh result." } },
    });
    const user = userEvent.setup();
    open("/rca/inc1");
    expect(await screen.findByText("No analysis has been made for this incident yet.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Run the analysis now" }));
    expect(await screen.findByText("Fresh result.")).toBeInTheDocument();
  });

  it("hides the run button from a viewer", async () => {
    window.sessionStorage.setItem("opspilot.token", "tok");
    mockApi({
      "GET /api/v1/auth/status": { body: { enabled: true } },
      "GET /api/v1/auth/me": { body: VERA },
      "GET /api/v1/incidents/inc1": { body: INCIDENT_DETAIL },
      "GET /api/v1/incidents/inc1/analyses?limit=1": { body: [ANALYSIS] },
    });
    open("/rca/inc1");
    expect(await screen.findByText("The container ran out of memory.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run the analysis now" })).not.toBeInTheDocument();
  });

  it("lists incidents to pick from", async () => {
    mockApi({ ...OFF, "GET /api/v1/incidents?limit=50": { body: { total: 1, count: 1, items: [INCIDENT] } } });
    open("/rca");
    const link = await screen.findByRole("link", { name: "demo-api keeps crashing" });
    expect(link).toHaveAttribute("href", "/rca/inc1");
    expect(within(link.closest("tr")!).getByText("high")).toBeInTheDocument();
  });
});