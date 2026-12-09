import { useState, type FormEvent } from "react";

import { API_URL, apiFetch } from "../api/client";
import type { HealthInfo, Readiness, User } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Feedback } from "../components/Feedback";
import { useAction } from "../hooks/useAction";
import { useApi } from "../hooks/useApi";
import { formatTime } from "../lib/format";

const MIN_PASSWORD = 12;
const ROLES = ["viewer", "operator", "approver", "admin"];

function SystemSection() {
  const health = useApi<HealthInfo>("/health");
  const ready = useApi<Readiness>("/health/ready");
  return (
    <div className="card block">
      <h2>System</h2>
      <dl className="facts">
        <dt>API address</dt>
        <dd>{API_URL}</dd>
        <dt>Server</dt>
        <dd>
          {health.error ? <span className="error">{health.error}</span> : health.data ? `${health.data.status}, ${health.data.app}, ${health.data.environment}` : "..."}
        </dd>
        <dt>Ready</dt>
        <dd>
          {ready.error ? (
            <span className="error">Not ready: {ready.error}</span>
          ) : ready.data ? (
            <span className={`badge ${ready.data.ready ? "healthy" : "critical"}`}>{ready.data.ready ? "ready" : "not ready"}</span>
          ) : (
            "..."
          )}
        </dd>
        {ready.data && (
          <>
            <dt>Language model</dt>
            <dd>{ready.data.llm_provider}</dd>
            <dt>Event queue</dt>
            <dd>
              {ready.data.event_backend}
              {ready.data.redis_ok === false ? " (Redis not reachable)" : ""}
            </dd>
            {ready.data.ollama && (
              <>
                <dt>Ollama</dt>
                <dd>
                  {ready.data.ollama.reachable ? "reachable" : "not reachable"}, model {ready.data.ollama.model_available ? "installed" : "missing"}
                </dd>
              </>
            )}
          </>
        )}
      </dl>
      <p className="muted small">Settings live in backend\.env. Change them there and restart the server.</p>
    </div>
  );
}

function PasswordSection() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [done, setDone] = useState(false);
  const action = useAction();
  const ready = current.length > 0 && next.length >= MIN_PASSWORD;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setDone(false);
    const result = await action.run(() => apiFetch<void>("/api/v1/auth/password", { method: "POST", body: { current_password: current, new_password: next } }));
    if (result !== null) {
      setDone(true);
      setCurrent("");
      setNext("");
    }
  }

  return (
    <form className="card block" onSubmit={(e) => void submit(e)}>
      <h2>Change your password</h2>
      <label>
        Current password
        <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" />
      </label>
      <label>
        New password
        <input type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" />
      </label>
      <p className="muted small">At least {MIN_PASSWORD} characters, not too simple, and not containing your user name.</p>
      <button type="submit" disabled={!ready || action.busy}>
        Change password
      </button>
      {action.error && (
        <p role="alert" className="error">
          {action.error}
        </p>
      )}
      {done && (
        <p role="status" className="notice">
          Password changed.
        </p>
      )}
    </form>
  );
}

function UsersSection() {
  const users = useApi<User[]>("/api/v1/users");
  const action = useAction();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("viewer");

  async function change(name: string, body: Record<string, unknown>) {
    const result = await action.run(() => apiFetch<User>(`/api/v1/users/${encodeURIComponent(name)}`, { method: "PATCH", body }));
    if (result) users.reload();
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    const result = await action.run(() => apiFetch<User>("/api/v1/users", { method: "POST", body: { username, password, role } }));
    if (result) {
      setUsername("");
      setPassword("");
      setRole("viewer");
      users.reload();
    }
  }

  const canCreate = /^[a-z0-9][a-z0-9._-]{1,39}$/.test(username) && password.length >= MIN_PASSWORD;

  return (
    <div className="card block">
      <h2>Users</h2>
      <Feedback loading={users.loading && !users.data} error={users.error} onRetry={users.reload} />
      {action.error && (
        <p role="alert" className="error">
          {action.error}
        </p>
      )}
      {users.data && (
        <table>
          <thead>
            <tr>
              <th>User</th>
              <th>Role</th>
              <th>Last login</th>
              <th>State</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {users.data.map((item) => (
              <tr key={item.id}>
                <td>{item.username}</td>
                <td>
                  <select aria-label={`Role of ${item.username}`} value={item.role} disabled={action.busy} onChange={(e) => void change(item.username, { role: e.target.value })}>
                    {ROLES.map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                  </select>
                </td>
                <td className="small">{formatTime(item.last_login_at)}</td>
                <td>{item.disabled ? "disabled" : "active"}</td>
                <td>
                  <button type="button" className="secondary" disabled={action.busy} onClick={() => void change(item.username, { disabled: !item.disabled })}>
                    {item.disabled ? "Enable" : "Disable"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form onSubmit={(e) => void create(e)} className="panel">
        <h2>New user</h2>
        <label>
          User name (lowercase letters, digits, . _ -)
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" />
        </label>
        <label>
          Password ({MIN_PASSWORD}+ characters)
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
        </label>
        <label>
          Role
          <select value={role} onChange={(e) => setRole(e.target.value)}>
            {ROLES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" disabled={!canCreate || action.busy}>
          Create user
        </button>
      </form>
    </div>
  );
}

export function SettingsPage() {
  const { authRequired, user } = useAuth();
  return (
    <section>
      <h1>Settings</h1>
      <SystemSection />
      {authRequired && user && (
        <div className="card block">
          <h2>You</h2>
          <p>
            {user.username} <span className="badge">{user.role}</span>
          </p>
        </div>
      )}
      {authRequired && user && <PasswordSection />}
      {authRequired && user?.role === "admin" && <UsersSection />}
      {!authRequired && <p className="notice small">Login is off (local mode): there are no users to manage. Switch it on with AUTH_ENABLED=true in backend\.env.</p>}
    </section>
  );
}