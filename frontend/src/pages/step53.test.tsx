import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import { App } from "../App";
import { setAuthToken } from "../api/client";
import type { Finding, FindingPage, ReportList, SecuritySummary } from "../api/types";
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
const ALERTS = { "GET /api/v1/alerts?limit=20&offset=0": { body: { total: 0, count: 0, items: [] } } };
const AUDIT = { "GET /api/v1/audit?limit=50&offset=0": { body: { total: 0, count: 0, items: [] } } };
const ZERO = { critical: 0, high: 0, medium: 0, low: 0, unknown: 0 };

const SUMMARY: SecuritySummary = {
  generated_at: "2026-12-09T10:00:00Z",
  directory_exists: true,
  reports: 1,
  findings: 3,
  fixable: 1,
  by_severity: { ...ZERO, critical: 1, high: 1, medium: 1 },
  by_kind: { vulnerability: 2, secret: 1, misconfiguration: 0 },
  newest_scan: "2026-12-09T08:00:00Z",
  errors: 1,
};

const REPORTS: ReportList = {
  directory_exists: true,
  reports: [
    { name: "backend-image.json", artifact: "opspilot-backend:ci", artifact_type: "container_image", scanned_at: "2026-12-09T08:00:00Z", modified_at: "2026-12-09T08:01:00Z", size_bytes: 1200, findings: 3, fixable: 1, by_severity: SUMMARY.by_severity, by_kind: SUMMARY.by_kind, truncated: false },
  ],
  errors: [{ name: "broken.json", reason: "the file can not be read or is not valid JSON" }],
};

const VULN: Finding = {
  id: "f1", report: "backend-image.json", kind: "vulnerability", severity: "critical", rule_id: "CVE-2026-0001", title: "openssl: problem",
  target: "opspilot-backend:ci (debian 12.5)", package: "openssl", installed_version: "3.0.1", fixed_version: "3.0.2", fixable: true,
  line: null, message: null, resolution: null, url: "https://avd.aquasec.com/nvd/cve-2026-0001",
};
const SECRET: Finding = {
  id: "f2", report: "backend-image.json", kind: "secret", severity: "high", rule_id: "aws-access-key-id", title: "AWS Access Key ID",
  target: "backend/.env.sample", package: null, installed_version: null, fixed_version: null, fixable: false,
  line: 3, message: null, resolution: null, url: null,
};

const LIST = "GET /api/v1/security/findings?limit=25&offset=0";
const page = (items: Finding[], total = items.length): { body: FindingPage } => ({ body: { total, count: items.length, items } });

describe("scan findings", () => {
  it("shows the numbers, the reports, the skipped file and the findings", async () => {
    mockApi({
      ...OFF, ...ALERTS, ...AUDIT,
      "GET /api/v1/security/summary": { body: SUMMARY },
      "GET /api/v1/security/reports": { body: REPORTS },
      [LIST]: page([VULN, SECRET]),
    });
    open("/security");
    const link = await screen.findByRole("link", { name: "CVE-2026-0001" });
    expect(link).toHaveAttribute("href", "https://avd.aquasec.com/nvd/cve-2026-0001");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText(/fix: 3\.0\.2/)).toBeInTheDocument();
    expect(screen.getByText("backend/.env.sample:3")).toBeInTheDocument();
    expect(screen.getByText(/The value is not shown here/)).toBeInTheDocument();
    expect(screen.getByText("opspilot-backend:ci")).toBeInTheDocument();
    expect(screen.getByText(/broken\.json: the file can not be read/)).toBeInTheDocument();
    const withFix = screen.getByRole("heading", { name: "With a fix" }).closest(".card") as HTMLElement;
    expect(within(withFix).getByText("1")).toBeInTheDocument();
  });

  it("asks the API again with the chosen filters and starts at the first page", async () => {
    const calls = mockApi({
      ...OFF, ...ALERTS, ...AUDIT,
      "GET /api/v1/security/summary": { body: SUMMARY },
      "GET /api/v1/security/reports": { body: REPORTS },
      [LIST]: page([VULN, SECRET], 40),
      "GET /api/v1/security/findings?limit=25&offset=0&severity=critical": page([VULN]),
      "GET /api/v1/security/findings?limit=25&offset=0&severity=critical&fixable=true": page([VULN]),
      "GET /api/v1/security/findings?limit=25&offset=0&severity=critical&fixable=true&q=openssl": page([VULN]),
      "GET /api/v1/security/findings?limit=25&offset=25": page([SECRET], 40),
    });
    const user = userEvent.setup();
    open("/security");
    await screen.findByRole("link", { name: "CVE-2026-0001" });
    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("26-26 of 40");
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByRole("link", { name: "CVE-2026-0001" });
    const card = screen.getByRole("heading", { name: "Scan findings (Trivy)" }).closest(".card") as HTMLElement;
    await user.selectOptions(within(card).getByLabelText("Severity"), "critical");
    await user.click(within(card).getByLabelText(/Only with a fix/));
    await user.type(within(card).getByLabelText("Search"), "openssl");
    await waitFor(() => expect(calls.some((c) => c.key.endsWith("severity=critical&fixable=true&q=openssl"))).toBe(true));
  });

  it("does not send a search text that the API would refuse", async () => {
    const calls = mockApi({
      ...OFF, ...ALERTS, ...AUDIT,
      "GET /api/v1/security/summary": { body: SUMMARY },
      "GET /api/v1/security/reports": { body: REPORTS },
      [LIST]: page([VULN]),
    });
    const user = userEvent.setup();
    open("/security");
    await screen.findByRole("link", { name: "CVE-2026-0001" });
    await user.type(screen.getByLabelText("Search"), ";;");
    expect(calls.every((c) => !c.key.includes("q="))).toBe(true);
    await user.type(screen.getByLabelText("Search"), "x");
    await waitFor(() => expect(calls.some((c) => c.key.includes("q=%3B%3Bx"))).toBe(false));
  });

  it("explains what to do when there is no report yet", async () => {
    const calls = mockApi({
      ...OFF, ...ALERTS, ...AUDIT,
      "GET /api/v1/security/summary": { body: { ...SUMMARY, directory_exists: false, reports: 0, findings: 0, errors: 0, newest_scan: null } },
      "GET /api/v1/security/reports": { body: { directory_exists: false, reports: [], errors: [] } },
    });
    open("/security");
    expect(await screen.findByText(/report folder does not exist yet/)).toBeInTheDocument();
    expect(screen.getByText(/scripts\\scan-local\.ps1/)).toBeInTheDocument();
    expect(calls.some((c) => c.key.startsWith("GET /api/v1/security/findings"))).toBe(false);
  });

  it("shows an error with a retry button when the reports are not available", async () => {
    mockApi({
      ...OFF, ...ALERTS, ...AUDIT,
      "GET /api/v1/security/summary": { status: 503, body: { detail: "The security reports are not available" } },
      "GET /api/v1/security/reports": { status: 503, body: { detail: "The security reports are not available" } },
    });
    open("/security");
    expect(await screen.findAllByText(/security reports are not available/)).not.toHaveLength(0);
    expect(screen.getAllByRole("button", { name: "Try again" }).length).toBeGreaterThan(0);
  });

  it("does not ask a viewer for scan findings (the API needs the operator role)", async () => {
    window.sessionStorage.setItem("opspilot.token", "tok");
    const calls = mockApi({
      "GET /api/v1/auth/status": { body: { enabled: true } },
      "GET /api/v1/auth/me": { body: VERA },
      ...ALERTS,
    });
    open("/security");
    expect(await screen.findByText("No alerts match.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Scan findings (Trivy)" })).not.toBeInTheDocument();
    expect(calls.some((c) => c.key.includes("/api/v1/security/"))).toBe(false);
  });
});
