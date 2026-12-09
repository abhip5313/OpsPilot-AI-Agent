import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router";

import { useAuth } from "./AuthContext";

/** Shows its children only to a logged-in user (or always, when the API runs with login switched off). */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { phase, authRequired, user, retry } = useAuth();
  const location = useLocation();

  if (phase === "loading") return <p className="center-note">Connecting to OpsPilot...</p>;
  if (phase === "unreachable") {
    return (
      <div className="center-note">
        <p>The OpsPilot server cannot be reached. Is the API running?</p>
        <button type="button" onClick={retry}>
          Try again
        </button>
      </div>
    );
  }
  if (authRequired && user === null) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <>{children}</>;
}