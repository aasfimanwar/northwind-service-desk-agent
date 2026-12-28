export type Info = { notice: string; mode: string; prompt_version: string; model: string };
export type Me = { auth: boolean; user: string | null };
export type Job = {
  id: string;
  status: "queued" | "running" | "done" | "error";
  outcome: string;
  reply: string;
  citations: string[];
  tools: string[];
  steps: number;
  approval_ids: string[];
  error: string;
};
export type ApprovalRequest = {
  request_id: string;
  action: string;
  status: string;
  requested_by: string;
  ticket: { id: string; subject: string; body: string } | null;
  arguments: Record<string, unknown>;
  approvers: string[];
  waiting_for: string[];
  approvals: { approver: string; decision: string; comment: string }[];
  notes: string[];
  policy_sections: string[];
  can_decide?: boolean;
  can_execute?: boolean;
};
export type Change = { seq: number; op: string; approval_request: string } & Record<string, unknown>;

function errorMessage(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return "Please check the form fields.";
  const message = (detail as { message?: string } | undefined)?.message;
  return message ?? "The request failed.";
}

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(
    path,
    body === undefined
      ? undefined
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(errorMessage((data as { detail?: unknown }).detail));
  return data as T;
}
