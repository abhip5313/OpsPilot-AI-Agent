import { useState } from "react";
import { Link } from "react-router";

import { apiFetch } from "../api/client";
import type { Approval } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useAction } from "../hooks/useAction";
import { canOperate } from "../lib/format";
import { ActorField, useActor } from "./Actor";

/** On the incident page: ask for a rollout restart of one Deployment. Nothing is changed until another person approves. */
export function RequestApproval({ incidentId, status }: { incidentId: string; status: string }) {
  const { authRequired, user } = useAuth();
  const actor = useActor();
  const [deployment, setDeployment] = useState("");
  const [reason, setReason] = useState("");
  const [sent, setSent] = useState<Approval | null>(null);
  const action = useAction();

  if (status === "resolved" || !canOperate(authRequired, user?.role)) return null;

  const ready = actor.valid && /^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$/.test(deployment) && reason.trim().length >= 3;

  async function submit() {
    const approval = await action.run(() =>
      apiFetch<Approval>(`/api/v1/incidents/${encodeURIComponent(incidentId)}/approvals`, {
        method: "POST",
        body: { deployment, reason: reason.trim(), requested_by: actor.name },
      }),
    );
    if (approval) {
      setSent(approval);
      setDeployment("");
      setReason("");
    }
  }

  return (
    <div className="card block">
      <h2>Ask for a restart</h2>
      <p className="muted small">Asks for a rollout restart of one Deployment. Another person has to approve it before anything is changed.</p>
      <ActorField actor={actor} />
      <label>
        Deployment name
        <input value={deployment} onChange={(e) => setDeployment(e.target.value)} autoComplete="off" />
      </label>
      <label>
        Reason
        <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
      </label>
      <button type="button" disabled={!ready || action.busy} onClick={() => void submit()}>
        Ask for approval
      </button>
      {action.error && (
        <p role="alert" className="error">
          {action.error}
        </p>
      )}
      {sent && (
        <p role="status" className="notice">
          Request sent. It waits in the <Link to="/approvals">Approval Center</Link>.
        </p>
      )}
    </div>
  );
}