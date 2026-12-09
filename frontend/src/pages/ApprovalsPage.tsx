import { useState } from "react";
import { Link } from "react-router";

import { apiFetch } from "../api/client";
import type { Approval, ApprovalPage, Execution } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ActorField, useActor, type Actor } from "../components/Actor";
import { StatusBadge } from "../components/Badges";
import { Feedback } from "../components/Feedback";
import { useAction } from "../hooks/useAction";
import { useApi } from "../hooks/useApi";
import { canApprove, formatTime } from "../lib/format";

type Mode = "approve" | "reject" | "dry-run" | "execute";

function ApprovalActions({ approval, actor, onChanged }: { approval: Approval; actor: Actor; onChanged: () => void }) {
  const [mode, setMode] = useState<Mode | null>(null);
  const [comment, setComment] = useState("");
  const [confirm, setConfirm] = useState("");
  const [result, setResult] = useState<string | null>(null);
  const action = useAction();

  async function submit() {
    if (mode === null) return;
    const path = `/api/v1/approvals/${approval.id}/${mode}`;
    let body: Record<string, string>;
    if (mode === "approve") body = comment.trim() ? { decided_by: actor.name, comment: comment.trim() } : { decided_by: actor.name };
    else if (mode === "reject") body = { decided_by: actor.name, comment: comment.trim() };
    else body = { executed_by: actor.name, confirm_deployment: confirm.trim() };

    const done = await action.run(() => apiFetch<Approval | Execution>(path, { method: "POST", body }));
    if (done === null) return;
    if (mode === "dry-run") setResult(`Dry run ok: ${(done as Execution).message}`);
    else if (mode === "execute") setResult(`Done: ${(done as Execution).message}`);
    else setResult(null);
    setMode(null);
    setComment("");
    setConfirm("");
    onChanged();
  }

  const needsComment = mode === "reject";
  const needsConfirm = mode === "dry-run" || mode === "execute";
  const ready =
    actor.valid && (!needsComment || comment.trim().length >= 3) && (!needsConfirm || confirm.trim() === approval.deployment);

  const pending = approval.status === "pending";
  const approved = approval.status === "approved";

  return (
    <div>
      {result && <p className="notice small">{result}</p>}
      {mode === null && (pending || approved) && (
        <div className="actions">
          {pending && (
            <>
              <button type="button" onClick={() => setMode("approve")}>
                Approve
              </button>
              <button type="button" className="secondary" onClick={() => setMode("reject")}>
                Reject
              </button>
            </>
          )}
          {approved && (
            <>
              <button type="button" className="secondary" onClick={() => setMode("dry-run")}>
                Dry run
              </button>
              <button type="button" onClick={() => setMode("execute")}>
                Execute
              </button>
            </>
          )}
        </div>
      )}
      {mode !== null && (
        <div className="panel">
          {(mode === "approve" || mode === "reject") && (
            <label>
              {mode === "reject" ? "Reason (required)" : "Comment (optional)"}
              <input value={comment} onChange={(e) => setComment(e.target.value)} maxLength={500} />
            </label>
          )}
          {needsConfirm && (
            <label>
              Type the Deployment name ({approval.deployment}) to confirm
              <input value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
            </label>
          )}
          {!actor.valid && <p className="muted small">Enter your name first (2 to 60 characters).</p>}
          <div className="actions">
            <button type="button" disabled={!ready || action.busy} onClick={() => void submit()}>
              {mode === "approve" && "Confirm approval"}
              {mode === "reject" && "Confirm rejection"}
              {mode === "dry-run" && "Run the dry run"}
              {mode === "execute" && "Restart the Deployment"}
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setMode(null);
                action.clear();
              }}
            >
              Cancel
            </button>
          </div>
          {action.error && (
            <p role="alert" className="error">
              {action.error}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

export function ApprovalsPage() {
  const { authRequired, user } = useAuth();
  const actor = useActor();
  const [status, setStatus] = useState("pending");
  const { data, error, loading, reload } = useApi<ApprovalPage>(`/api/v1/approvals?limit=50${status ? `&status=${status}` : ""}`);
  const mayDecide = canApprove(authRequired, user?.role);

  return (
    <section>
      <div className="page-head">
        <h1>Approval Center</h1>
        <label className="inline">
          Status
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="pending">pending</option>
            <option value="approved">approved</option>
            <option value="rejected">rejected</option>
            <option value="expired">expired</option>
            <option value="used">used</option>
            <option value="">All</option>
          </select>
        </label>
        {mayDecide && <ActorField actor={actor} />}
      </div>
      <p className="muted small">
        Approving changes nothing by itself. An approved request can be spent once by the executor (a rollout restart of one Deployment). Results: <Link to="/deployments">Deployments</Link>.
      </p>
      <Feedback loading={loading && !data} error={error} onRetry={reload} />
      {data && (
        <div className="card block">
          {data.items.length === 0 ? (
            <p className="muted">No approvals match.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Request</th>
                  <th>Why</th>
                  <th>Status</th>
                  <th>Times</th>
                  <th>{mayDecide ? "Action" : ""}</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((approval) => (
                  <tr key={approval.id}>
                    <td>
                      Restart <strong>{approval.deployment}</strong>
                      <br />
                      <span className="muted small">
                        {approval.application_id} ({approval.environment}), {approval.cluster_id}/{approval.namespace}
                        <br />
                        <Link to={`/incidents/${approval.incident_id}`}>incident</Link>, asked by {approval.requested_by}
                      </span>
                    </td>
                    <td>
                      {approval.reason}
                      {approval.decision_comment && <p className="muted small">Decision: {approval.decision_comment}</p>}
                    </td>
                    <td>
                      <StatusBadge value={approval.status} />
                      {approval.decided_by && <p className="muted small">by {approval.decided_by}</p>}
                    </td>
                    <td className="small">
                      asked {formatTime(approval.created_at)}
                      <br />
                      {approval.status === "pending" && <>decide before {formatTime(approval.expires_at)}</>}
                      {approval.status === "approved" && <>valid until {formatTime(approval.valid_until)}</>}
                      {approval.status === "used" && <>used {formatTime(approval.used_at)}</>}
                    </td>
                    <td>{mayDecide && <ApprovalActions approval={approval} actor={actor} onChanged={reload} />}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </section>
  );
}