import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import { App } from "./App";
import { setAuthToken } from "./api/client";
import { AuthProvider } from "./auth/AuthContext";
import { NAV_ITEMS } from "./layout/nav";
import { OVERVIEW, VERA, mockApi } from "./test/mockApi";

afterEach(() => setAuthToken(null));

function open(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

const STATUS_ON = { "GET /api/v1/auth/status": { body: { enabled: true } } };
const STATUS_OFF = { "GET /api/v1/auth/status": { body: { enabled: false } } };
const OVERVIEW_OK = { "GET /api/v1/dashboard/overview": { body: OVERVIEW } };

describe("login off (local mode)", () => {
  it("opens the overview without a login and says so", async () => {
    mockApi({ ...STATUS_OFF, ...OVERVIEW_OK });
    open();
    expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
    expect(await screen.findByText("degraded")).toBeInTheDocument();
    expect(screen.getByText(/Login is off/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Log out" })).not.toBeInTheDocument();
  });

  it("has a link for every page of the plan", async () => {
    mockApi({ ...STATUS_OFF, ...OVERVIEW_OK });
    open();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    for (const item of NAV_ITEMS) expect(nav).toHaveTextContent(item.label);
    expect(NAV_ITEMS).toHaveLength(14);
  });

  it("shows a not-found page for an unknown address", async () => {
    mockApi({ ...STATUS_OFF });
    open("/nothing-here");
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });
});

describe("login on", () => {
  it("sends a visitor without a token to the login page", async () => {
    mockApi(STATUS_ON);
    open("/incidents");
    expect(await screen.findByRole("button", { name: "Log in" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Main" })).not.toBeInTheDocument();
  });

  it("logs in, goes back to the page that was asked for, and logs out", async () => {
    mockApi({
      ...STATUS_ON,
      "POST /api/v1/auth/login": { body: { access_token: "tok", expires_at: "2026-12-07T11:00:00Z", user: VERA } },
    });
    const user = userEvent.setup();
    open("/nothing");
    await user.type(await screen.findByLabelText("User name"), "vera");
    await user.type(screen.getByLabelText("Password"), "a-long-password-1");
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
    expect(screen.getByText("vera")).toBeInTheDocument();
    expect(window.sessionStorage.getItem("opspilot.token")).toBe("tok");

    await user.click(screen.getByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("button", { name: "Log in" })).toBeInTheDocument();
    expect(window.sessionStorage.getItem("opspilot.token")).toBeNull();
  });

  it("shows the same message for a wrong password and clears the password field", async () => {
    mockApi({ ...STATUS_ON, "POST /api/v1/auth/login": { status: 401, body: { detail: "Invalid user name or password" } } });
    const user = userEvent.setup();
    open("/login");
    await user.type(await screen.findByLabelText("User name"), "vera");
    await user.type(screen.getByLabelText("Password"), "wrong-password-1");
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong user name or password.");
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("tells how long to wait after too many failed logins", async () => {
    mockApi({ ...STATUS_ON, "POST /api/v1/auth/login": { status: 429, body: { detail: "x" }, headers: { "Retry-After": "290" } } });
    const user = userEvent.setup();
    open("/login");
    await user.type(await screen.findByLabelText("User name"), "vera");
    await user.type(screen.getByLabelText("Password"), "wrong-password-1");
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again in about 5 minutes");
  });

  it("keeps a valid saved session and loads the page with the token", async () => {
    window.sessionStorage.setItem("opspilot.token", "saved");
    const calls = mockApi({ ...STATUS_ON, "GET /api/v1/auth/me": { body: VERA }, ...OVERVIEW_OK });
    open("/overview");
    expect(await screen.findByText("degraded")).toBeInTheDocument();
    const overviewCall = calls.find((call) => call.key === "GET /api/v1/dashboard/overview");
    expect((overviewCall?.init.headers as Record<string, string>).Authorization).toBe("Bearer saved");
  });

  it("drops a saved session that the server no longer accepts", async () => {
    window.sessionStorage.setItem("opspilot.token", "old");
    mockApi({ ...STATUS_ON, "GET /api/v1/auth/me": { status: 401, body: { detail: "Login required" } } });
    open("/overview");
    expect(await screen.findByRole("button", { name: "Log in" })).toBeInTheDocument();
    expect(window.sessionStorage.getItem("opspilot.token")).toBeNull();
  });

  it("ends the session when a call answers 401 (for example the user was disabled)", async () => {
    window.sessionStorage.setItem("opspilot.token", "saved");
    mockApi({
      ...STATUS_ON,
      "GET /api/v1/auth/me": { body: VERA },
      "GET /api/v1/dashboard/overview": { status: 401, body: { detail: "Login required" } },
    });
    open("/overview");
    expect(await screen.findByRole("status")).toHaveTextContent("Your session has ended");
    expect(window.sessionStorage.getItem("opspilot.token")).toBeNull();
  });
});

describe("server problems", () => {
  it("says so when the API cannot be reached and tries again on request", async () => {
    mockApi({ "GET /api/v1/auth/status": "network-error" });
    const user = userEvent.setup();
    open("/overview");
    expect(await screen.findByText(/cannot be reached/)).toBeInTheDocument();
    mockApi({ ...STATUS_OFF, ...OVERVIEW_OK });
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Overview" })).toBeInTheDocument());
  });

  it("shows an error on the overview when the data cannot be loaded", async () => {
    mockApi({ ...STATUS_OFF, "GET /api/v1/dashboard/overview": { status: 503, body: { detail: "The dashboard data is not available" } } });
    open("/overview");
    expect(await screen.findByRole("alert")).toHaveTextContent("The dashboard data is not available");
  });
});