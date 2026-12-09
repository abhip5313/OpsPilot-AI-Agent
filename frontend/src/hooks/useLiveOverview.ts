import { useEffect, useState } from "react";

import { ApiError, apiFetch, openStream } from "../api/client";
import { readSse } from "../api/sse";
import type { Overview } from "../api/types";

export type LiveState = "connecting" | "live" | "offline";

const RECONNECT_MS = 1_000; // the server ends a stream after a while on purpose: reconnect at once
const RETRY_MS = 5_000; // after a failure wait a little

/** The overview numbers: loaded once, then kept fresh by the live stream (it reconnects by itself). */
export function useLiveOverview() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState<LiveState>("connecting");

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function loadOnce() {
      try {
        const first = await apiFetch<Overview>("/api/v1/dashboard/overview", { signal });
        if (!signal.aborted) {
          setOverview(first);
          setError(null);
        }
      } catch (caught) {
        if (!signal.aborted) setError(caught instanceof ApiError ? caught.message : "The overview could not be loaded");
      }
    }

    async function follow() {
      let delay = RETRY_MS;
      try {
        const response = await openStream("/api/v1/dashboard/stream", signal);
        setLive("live");
        for await (const message of readSse(response)) {
          if (message.event === "overview") {
            try {
              setOverview(JSON.parse(message.data) as Overview);
              setError(null);
            } catch {
              // a damaged message: wait for the next one
            }
          } else if (message.event === "bye") {
            delay = RECONNECT_MS;
            break;
          }
        }
        delay = RECONNECT_MS;
      } catch (caught) {
        if (signal.aborted) return;
        if (caught instanceof ApiError && caught.status === 401) return; // the session ended: the login page takes over
      }
      if (signal.aborted) return;
      setLive(delay === RECONNECT_MS ? "connecting" : "offline");
      timer = setTimeout(() => void follow(), delay);
    }

    void loadOnce().then(() => {
      if (!signal.aborted) void follow();
    });
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, []);

  return { overview, error, live };
}