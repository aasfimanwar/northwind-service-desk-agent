import { useState, type FormEvent } from "react";
import { api, type Job } from "./api";

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** The end date goes into the ticket text, where the server checks the request against it. */
export function ticketBody(message: string, reason: string, until: string): string {
  const lines = [message.trim()];
  if (reason.trim()) lines.push(`Reason: ${reason.trim()}`);
  if (until) lines.push(`I need access until ${until}.`);
  return lines.join("\n");
}

export function TicketPage({ user }: { user?: string }) {
  const [form, setForm] = useState({ requester: "", subject: "", message: "", reason: "", until: "" });
  const [job, setJob] = useState<Job | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const bind = (key: keyof typeof form) => ({
    id: key,
    value: form[key],
    onChange: (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value }),
  });

  async function send(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setJob(null);
    setStatus("Sending…");
    try {
      let current = await api<Job>("/api/tickets", {
        requester: user ?? form.requester,
        subject: form.subject,
        body: ticketBody(form.message, form.reason, form.until),
      });
      for (let i = 0; i < 150 && current.status !== "done" && current.status !== "error"; i += 1) {
        setStatus("The agent is working…");
        await wait(2000);
        current = await api<Job>(`/api/tickets/${encodeURIComponent(current.id)}`);
      }
      const finished = current.status === "done" || current.status === "error";
      setJob(finished ? current : null);
      setStatus(finished ? "" : "The agent is taking too long. Check the approvals page later.");
    } catch (error) {
      setStatus((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1>New ticket</h1>
      <form className="card" onSubmit={send}>
        {!user && (
          <>
            <label htmlFor="requester">Your work address</label>
            <input type="email" required {...bind("requester")} />
          </>
        )}
        <label htmlFor="subject">Subject</label>
        <input required maxLength={200} {...bind("subject")} />
        <label htmlFor="message">Message</label>
        <textarea required rows={6} maxLength={3600} {...bind("message")} />
        <label htmlFor="reason">Reason you need this</label>
        <input required minLength={10} maxLength={300} {...bind("reason")} />
        <label htmlFor="until">Access needed until (optional)</label>
        <input type="date" {...bind("until")} />
        <button disabled={busy}>Send ticket</button>
      </form>
      <p role="status">{status}</p>
      {job && <Result job={job} />}
    </>
  );
}

function Result({ job }: { job: Job }) {
  if (job.status === "error") {
    return <p className="error" role="alert">The agent could not finish: {job.error}</p>;
  }
  return (
    <section className="card">
      <h2>Reply</h2>
      <span className="badge">{job.outcome}</span>
      <p className="pre">{job.reply}</p>
      {job.citations.length > 0 && <p className="muted">Policy sections: {job.citations.join(", ")}</p>}
      <p className="muted">
        Steps: {job.steps}. Tools used: {job.tools.join(", ") || "none"}.
      </p>
      {job.approval_ids.length > 0 && (
        <p>
          Approval requests created: {job.approval_ids.join(", ")}. Nothing changes until the right
          people approve them on the <a href="/approver">approvals page</a>.
        </p>
      )}
    </section>
  );
}
