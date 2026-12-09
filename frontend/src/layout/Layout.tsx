import { NavLink, Outlet } from "react-router";

import { API_URL } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { NAV_ITEMS } from "./nav";

export function Layout() {
  const { authRequired, user, logout } = useAuth();
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">OpsPilot AI</div>
        <nav aria-label="Main">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.path} to={item.path} className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}>
              {item.label}
            </NavLink>
          ))}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <span className="muted">API: {API_URL}</span>
          <span className="spacer" />
          {authRequired && user ? (
            <>
              <span>
                {user.username} <span className="badge">{user.role}</span>
              </span>
              <button type="button" onClick={logout}>
                Log out
              </button>
            </>
          ) : (
            <span className="badge warn">Login is off (local mode)</span>
          )}
        </header>
        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}