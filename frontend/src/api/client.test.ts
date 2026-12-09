import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFetch, onUnauthorized, setAuthToken } from "./client";
import { mockApi } from "../test/mockApi";

afterEach(() => {
  setAuthToken(null);
  onUnauthorized(null);
});

describe("apiFetch", () => {
  it("sends the token as a Bearer header and the body as JSON", async () => {
    const calls = mockApi({ "POST /api/v1/x": { body: { ok: true } } });
    setAuthToken("tok123");
    const result = await apiFetch<{ ok: boolean }>("/api/v1/x", { method: "POST", body: { a: 1 } });
    expect(result).toEqual({ ok: true });
    const headers = calls[0].init.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer tok123");
    expect(headers["Content-Type"]).toBe("application/json");
    expect(calls[0].init.body).toBe('{"a":1}');
  });

  it("sends no Authorization header without a token", async () => {
    const calls = mockApi({ "GET /api/v1/x": { body: {} } });
    await apiFetch("/api/v1/x");
    expect((calls[0].init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it("turns an error answer into an ApiError with the message of the server and Retry-After", async () => {
    mockApi({ "GET /api/v1/x": { status: 429, body: { detail: "Too many failed logins." }, headers: { "Retry-After": "120" } } });
    await expect(apiFetch("/api/v1/x")).rejects.toMatchObject({ status: 429, message: "Too many failed logins.", retryAfterSeconds: 120 });
  });

  it("does not show the details of a validation error list", async () => {
    mockApi({ "GET /api/v1/x": { status: 422, body: { detail: [{ loc: ["body", "secret"], msg: "bad" }] } } });
    await expect(apiFetch("/api/v1/x")).rejects.toMatchObject({ status: 422, message: "The request was not valid" });
  });

  it("reports an unreachable server as status 0", async () => {
    mockApi({ "GET /api/v1/x": "network-error" });
    const error = await apiFetch("/api/v1/x").catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0 });
  });

  it("returns undefined for 204", async () => {
    mockApi({ "POST /api/v1/x": { status: 204 } });
    await expect(apiFetch("/api/v1/x", { method: "POST" })).resolves.toBeUndefined();
  });

  it("tells the app when a logged-in call gets 401, but not for the login call itself", async () => {
    mockApi({ "GET /api/v1/x": { status: 401, body: { detail: "Login required" } }, "POST /api/v1/auth/login": { status: 401, body: { detail: "Invalid" } } });
    const handler = vi.fn();
    onUnauthorized(handler);
    setAuthToken("tok");
    await apiFetch("/api/v1/x").catch(() => undefined);
    expect(handler).toHaveBeenCalledTimes(1);
    await apiFetch("/api/v1/auth/login", { method: "POST", body: {}, isLogin: true }).catch(() => undefined);
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("does not call the handler for 401 without a token", async () => {
    mockApi({ "GET /api/v1/x": { status: 401, body: {} } });
    const handler = vi.fn();
    onUnauthorized(handler);
    await apiFetch("/api/v1/x").catch(() => undefined);
    expect(handler).not.toHaveBeenCalled();
  });
});