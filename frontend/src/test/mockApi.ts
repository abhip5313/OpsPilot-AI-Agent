import { vi } from "vitest";

import type { Overview, User } from "../api/types";

export const API = "http://127.0.0.1:8000";

export const VERA: User = {
  id: "u1",
  username: "vera",
  role: "viewer",
  disabled: false,
  created_at: "2026-12-07T00:00:00Z",
  last_login_at: null,
};

export const OVERVIEW: Overview = {
  generated_at: "2026-12-07T10:00:00Z",
  version: "abc",
  health: "degraded",
  incidents: { open: 2, investigating: 1, resolved: 4, active: 3, active_by_severity: { critical: 0, high: 2, medium: 1, low: 0 } },
  alerts: { new: 5, new_by_severity: { critical: 0, high: 5, medium: 0, low: 0 } },
  approvals: { pending: 1 },
  registry: { applications_total: 3, applications_active: 2, clusters: 1 },
  recent_incidents: [],
};

export type Reply = { status?: number; body?: unknown; headers?: Record<string, string> } | "network-error";
export type Handlers = Record<string, Reply | ((init: RequestInit) => Reply)>;

/** Replaces fetch. Keys look like "GET /api/v1/auth/status". Returns the list of calls that were made. */
export function mockApi(handlers: Handlers) {
  const calls: { key: string; init: RequestInit }[] = [];
  const fake = vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = String(url).replace(API, "");
    const key = `${init.method ?? "GET"} ${path}`;
    calls.push({ key, init });
    const entry = handlers[key];
    if (entry === undefined) throw new Error(`Unexpected call: ${key}`);
    const reply = typeof entry === "function" ? entry(init) : entry;
    if (reply === "network-error") throw new TypeError("Failed to fetch");
    const status = reply.status ?? 200;
    return new Response(status === 204 ? null : JSON.stringify(reply.body ?? {}), {
      status,
      headers: { "Content-Type": "application/json", ...reply.headers },
    });
  });
  vi.stubGlobal("fetch", fake);
  return calls;
}