import { useCallback, useEffect, useState } from "react";
import { api, type ApprovalRequest, type Change } from "./api";

const show = (value: unknown) =>
  value === null || value === undefined
    ? "(none)"
    : typeof value === "object" ? JSON.stringify(value) : String(value);

export function ApproverPage({ user }: { user?: string }) {
  const [typed, setApprover] = useState("");
  const approver = user ?? typed;
  const [requests, setRequests] = useState<ApprovalRequest[]>([]);
  const [changes, setChanges] = useState<Change[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [r, c] = await Promise.all([
        api<ApprovalRequest[]>("/api/approvals"),
        api<Change[]>("/api/changes"),
      ]);
      setRequests(r);
      setChanges(c);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [load]);

  async function act(id: string, action: "approve" | "reject" | "execute") {
    if (action !== "execute" && !approver.trim()) {
      setError("Enter the approver's address first.");
      return;
    }
    setError("");
    try {
      await api(`/api/approvals/${encodeURIComponent(id)}/${action}`, {
        approver: approver.trim(),
        comment: "",
      });
    } catch (e) {
      setError((e as Error).message);
    }
    await load();
  }

  return (
    <>
      <h1>Approvals</h1>
      {!user && (
        <>
          <label htmlFor="approver">Approver address</label>
          <input id="approver" type="email" value={typed} onChange={(e) => setApprover(e.target.value)} />
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {requests.length === 0 && <p className="muted">No approval requests yet.</p>}
      {requests.map((r) => (
        <article className="card" key={r.request_id} aria-label={r.request_id}>
          <h2>
            {r.request_id} · {r.action} <span className={`badge ${r.status}`}>{r.status}</span>
          </h2>
          <p className="muted">Requested by {r.requested_by}</p>
          {r.ticket && (
            <>
              <p>Ticket {r.ticket.id}: {r.ticket.subject}</p>
              <pre>{r.ticket.body}</pre>
            </>
          )}
          <table>
            <tbody>
              {Object.entries(r.arguments).map(([key, value]) => (
                <tr key={key}><th scope="row">{key}</th><td>{show(value)}</td></tr>
              ))}
            </tbody>
          </table>
          {r.action === "request_group_add" && !r.arguments.end_date && (
            <p className="warn">No end date: this access would not expire. Check the ticket.</p>
          )}
          {Boolean(r.arguments.justification) && (
            <p className="muted">
              The justification was written by the agent and is not checked against the ticket.
            </p>
          )}
          <p>
            Required approvers:{" "}
            {r.approvers
              .map((a) => `${a} (${r.waiting_for.includes(a) ? "waiting" : "approved"})`)
              .join("; ")}
          </p>
          {r.approvals.map((a) => (
            <p className="muted" key={a.approver}>
              {a.approver}: {a.decision} {a.comment}
            </p>
          ))}
          {r.notes.length > 0 && <p className="muted">Notes: {r.notes.join(" ")}</p>}
          <p className="muted">Policy sections: {r.policy_sections.join(", ")}</p>
          {r.status === "pending" && r.can_decide !== false && (
            <>
              <button onClick={() => act(r.request_id, "approve")}>Approve</button>
              <button className="secondary" onClick={() => act(r.request_id, "reject")}>Reject</button>
            </>
          )}
          {r.status === "approved" && r.can_execute !== false && (
            <button onClick={() => act(r.request_id, "execute")}>Run the approved change</button>
          )}
        </article>
      ))}
      <h2>Changes made</h2>
      {changes.length === 0 && <p className="muted">No changes have been made.</p>}
      <ul>
        {changes.map(({ seq, op, approval_request, ...details }) => (
          <li key={seq}>
            {op} ({approval_request}){" "}
            {Object.entries(details).map(([k, v]) => `${k}=${show(v)}`).join(" ")}
          </li>
        ))}
      </ul>
    </>
  );
}
