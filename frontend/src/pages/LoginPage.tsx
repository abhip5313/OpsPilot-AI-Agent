import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Wrong user name or password.";
    if (error.status === 429) {
      const minutes = Math.ceil((error.retryAfterSeconds ?? 60) / 60);
      return `Too many failed logins. Try again in about ${minutes} minute${minutes === 1 ? "" : "s"}.`;
    }
    if (error.status === 0) return "The OpsPilot server cannot be reached.";
    return error.message;
  }
  return "Login failed. Please try again.";
}

export function LoginPage() {
  const { phase, authRequired, user, notice, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const from = (location.state as { from?: string } | null)?.from ?? "/overview";

  if (phase === "loading") return <p className="center-note">Connecting to OpsPilot...</p>;
  if (phase === "unreachable") return <p className="center-note">The OpsPilot server cannot be reached. Is the API running?</p>;
  if (!authRequired || user) return <Navigate to={from} replace />;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username.trim(), password);
      navigate(from, { replace: true });
    } catch (caught) {
      setError(errorText(caught));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <form className="card login" onSubmit={submit}>
        <h1>OpsPilot AI</h1>
        <p className="muted">Log in to the DevOps dashboard</p>
        {notice && <p role="status" className="notice">{notice}</p>}
        <label>
          User name
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
        </label>
        {error && <p role="alert" className="error">{error}</p>}
        <button type="submit" disabled={busy || !username || !password}>
          {busy ? "Logging in..." : "Log in"}
        </button>
      </form>
    </div>
  );
}