// The only place that talks to the API: base address, login token, errors and the "logged out" signal.

export const API_URL: string = (import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
const TIMEOUT_MS = 15_000;

export class ApiError extends Error {
  readonly status: number; // 0 = the server could not be reached
  readonly retryAfterSeconds: number | null;

  constructor(status: number, message: string, retryAfterSeconds: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

let token: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function setAuthToken(value: string | null): void {
  token = value;
}

/** Called when the API says 401 for a call that carried a token (the session ended). Pass null to remove it. */
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  /** The login call itself: a 401 there means "wrong password", not "session ended". */
  isLogin?: boolean;
  /** Longer than the default 15 seconds (the language model can be slow). */
  timeoutMs?: number;
}

function messageFrom(detail: unknown, status: number): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (status === 422) return "The request was not valid";
  return `The server answered with an error (${status})`;
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? TIMEOUT_MS);
  options.signal?.addEventListener("abort", () => controller.abort(), { once: true });

  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;

  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
  } catch {
    throw new ApiError(0, "The OpsPilot server cannot be reached");
  } finally {
    clearTimeout(timer);
  }

  if (!response.ok) {
    let detail: unknown;
    try {
      detail = ((await response.json()) as { detail?: unknown }).detail;
    } catch {
      detail = undefined;
    }
    const retry = Number(response.headers.get("Retry-After"));
    if (response.status === 401 && token && !options.isLogin) unauthorizedHandler?.();
    throw new ApiError(response.status, messageFrom(detail, response.status), Number.isFinite(retry) && retry > 0 ? retry : null);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
/** Opens a Server-Sent Events call (no time limit). Only the token goes in the header, never in the address. */
export async function openStream(path: string, signal: AbortSignal): Promise<Response> {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (token) headers.Authorization = `Bearer ${token}`;
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, { headers, signal });
  } catch {
    throw new ApiError(0, "The OpsPilot server cannot be reached");
  }
  if (!response.ok) {
    if (response.status === 401 && token) unauthorizedHandler?.();
    const retry = Number(response.headers.get("Retry-After"));
    throw new ApiError(response.status, `The live connection was refused (${response.status})`, Number.isFinite(retry) && retry > 0 ? retry : null);
  }
  return response;
}