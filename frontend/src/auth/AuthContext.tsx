import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { ApiError, apiFetch, onUnauthorized, setAuthToken } from "../api/client";
import type { AuthStatus, TokenResponse, User } from "../api/types";

// sessionStorage: the login ends when the tab is closed, and other tabs never see the token.
// (localStorage would keep it for ever. Either one can be read by a script that runs inside the page: keep the page free of third-party scripts.)
const STORAGE_KEY = "opspilot.token";

type Phase = "loading" | "ready" | "unreachable";

interface AuthState {
  phase: Phase;
  authRequired: boolean;
  user: User | null;
  notice: string | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  retry: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<Phase>("loading");
  const [authRequired, setAuthRequired] = useState(true);
  const [user, setUser] = useState<User | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const clearSession = useCallback(() => {
    setAuthToken(null);
    window.sessionStorage.removeItem(STORAGE_KEY);
    setUser(null);
  }, []);

  useEffect(() => {
    onUnauthorized(() => {
      clearSession();
      setNotice("Your session has ended. Please log in again.");
    });
    return () => onUnauthorized(null);
  }, [clearSession]);

  useEffect(() => {
    let cancelled = false;
    async function start() {
      setPhase("loading");
      try {
        const status = await apiFetch<AuthStatus>("/api/v1/auth/status");
        if (cancelled) return;
        setAuthRequired(status.enabled);
        const saved = window.sessionStorage.getItem(STORAGE_KEY);
        if (status.enabled && saved) {
          setAuthToken(saved);
          try {
            const me = await apiFetch<User>("/api/v1/auth/me");
            if (!cancelled) setUser(me);
          } catch (error) {
            if (error instanceof ApiError && error.status === 0) throw error;
            if (!cancelled) clearSession();
          }
        }
        if (!cancelled) setPhase("ready");
      } catch {
        if (!cancelled) setPhase("unreachable");
      }
    }
    void start();
    return () => {
      cancelled = true;
    };
  }, [attempt, clearSession]);

  const login = useCallback(async (username: string, password: string) => {
    const result = await apiFetch<TokenResponse>("/api/v1/auth/login", {
      method: "POST",
      body: { username, password },
      isLogin: true,
    });
    setAuthToken(result.access_token);
    window.sessionStorage.setItem(STORAGE_KEY, result.access_token);
    setNotice(null);
    setUser(result.user);
  }, []);

  const logout = useCallback(() => {
    clearSession();
    setNotice(null);
  }, [clearSession]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  const value = useMemo<AuthState>(
    () => ({ phase, authRequired, user, notice, login, logout, retry }),
    [phase, authRequired, user, notice, login, logout, retry],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext);
  if (value === null) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}