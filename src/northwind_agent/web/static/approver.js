"use strict";

const $ = (id) => document.getElementById(id);

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function call(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail;
    let message = "The request failed.";
    if (typeof detail === "string") message = detail;
    else if (Array.isArray(detail)) message = "Please check the fields.";
    else if (detail && detail.message) message = detail.message;
    throw new Error(message);
  }
  return data;
}

function showError(message) {
  const box = $("error");
  box.textContent = message;
  box.hidden = !message;
}

function show(value) {
  if (value === null || value === undefined) return "(none)";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

function table(pairs) {
  const t = el("table");
  for (const [key, value] of pairs) {
    const row = el("tr");
    row.append(el("th", key), el("td", show(value)));
    t.append(row);
  }
  return t;
}

async function act(id, action) {
  const approver = $("approver").value.trim();
  if (action !== "execute" && !approver) {
    showError("Enter the approver's address first.");
    return;
  }
  showError("");
  try {
    await call("/api/approvals/" + encodeURIComponent(id) + "/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approver: approver, comment: "" }),
    });
  } catch (error) {
    showError(error.message);
  }
  await load();
}

function button(label, id, action, secondary) {
  const b = el("button", label, secondary ? "secondary" : "");
  b.type = "button";
  b.addEventListener("click", () => act(id, action));
  return b;
}

function renderRequest(r) {
  const card = el("article", undefined, "card");
  const head = el("h3", r.request_id + " · " + r.action);
  head.append(el("span", r.status, "badge " + r.status));
  card.append(head, el("p", "Requested by " + r.requested_by, "muted"));
  if (r.ticket) {
    card.append(el("p", "Ticket " + r.ticket.id + ": " + r.ticket.subject));
    card.append(el("pre", r.ticket.body, "ticket"));
  }
  card.append(table(Object.entries(r.arguments)));
  if (r.arguments.justification) {
    const warn = "The justification was written by the agent and is not checked against the ticket.";
    card.append(el("p", warn, "muted"));
  }
  const need = r.approvers.map(
    (a) => a + (r.waiting_for.includes(a) ? " (waiting)" : " (approved)")
  );
  card.append(el("p", "Required approvers: " + need.join("; ")));
  for (const a of r.approvals) {
    const comment = a.comment ? " — " + a.comment : "";
    card.append(el("p", a.approver + ": " + a.decision + comment, "muted"));
  }
  if (r.notes.length) card.append(el("p", "Notes: " + r.notes.join(" "), "muted"));
  if (r.policy_sections.length) {
    card.append(el("p", "Policy sections: " + r.policy_sections.join(", "), "muted"));
  }
  if (r.status === "pending") {
    card.append(button("Approve", r.request_id, "approve", false));
    card.append(button("Reject", r.request_id, "reject", true));
  } else if (r.status === "approved") {
    card.append(button("Run the approved change", r.request_id, "execute", false));
  }
  return card;
}

async function load() {
  try {
    const [requests, changes] = await Promise.all([
      call("/api/approvals"),
      call("/api/changes"),
    ]);
    const list = $("requests");
    list.replaceChildren();
    if (!requests.length) {
      list.append(el("p", "No approval requests yet. Send a ticket on the ticket page.", "muted"));
    }
    for (const r of requests) list.append(renderRequest(r));
    const done = $("changes");
    done.replaceChildren();
    if (!changes.length) done.append(el("p", "No changes have been made.", "muted"));
    for (const c of changes) {
      const details = Object.entries(c)
        .filter(([key]) => key !== "seq" && key !== "op" && key !== "approval_request")
        .map(([key, value]) => key + "=" + show(value));
      const line = "#" + c.seq + " " + c.op + " (" + c.approval_request + ") " + details.join(" ");
      done.append(el("p", line));
    }
  } catch (error) {
    showError(error.message);
  }
}

call("/api/info").then((info) => {
  $("notice").textContent = info.notice;
  $("footer").textContent =
    "Mode: " + info.mode + ". Prompt " + info.prompt_version + ". Model " + info.model + ".";
});
load();
setInterval(load, 5000);
