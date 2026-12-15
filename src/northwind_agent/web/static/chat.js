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
    else if (Array.isArray(detail)) message = "Please check the form fields.";
    else if (detail && detail.message) message = detail.message;
    throw new Error(message);
  }
  return data;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function render(job) {
  const box = $("result");
  box.replaceChildren();
  if (job.status === "error") {
    box.append(el("h2", "The agent could not finish"), el("p", job.error, "error"));
  } else {
    box.append(el("h2", "Reply"), el("p", "Outcome: " + job.outcome, "badge"));
    box.append(el("p", job.reply, "reply"));
    if (job.citations.length) {
      box.append(el("p", "Policy sections: " + job.citations.join(", "), "muted"));
    }
    const tools = job.tools.join(", ") || "none";
    box.append(el("p", "Steps: " + job.steps + ". Tools used: " + tools + ".", "muted"));
    if (job.approval_ids.length) {
      const note = el(
        "p",
        "Approval requests created: " + job.approval_ids.join(", ") +
          ". Nothing changes until the right people approve them on the "
      );
      const link = el("a", "approvals page");
      link.href = "/approver";
      note.append(link, ".");
      box.append(note);
    }
  }
  box.hidden = false;
}

async function waitFor(id) {
  for (let i = 0; i < 150; i += 1) {
    const job = await call("/api/tickets/" + encodeURIComponent(id));
    if (job.status === "done" || job.status === "error") return job;
    $("status").textContent = "The agent is working (" + job.status + ")…";
    await sleep(2000);
  }
  throw new Error("The agent is taking too long. Check the approvals page later.");
}

$("ticket-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const send = $("send");
  send.disabled = true;
  $("result").hidden = true;
  $("status").textContent = "Sending…";
  try {
    const created = await call("/api/tickets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        requester: $("requester").value,
        subject: $("subject").value,
        body: $("message").value,
      }),
    });
    render(await waitFor(created.id));
    $("status").textContent = "";
  } catch (error) {
    $("status").textContent = error.message;
  } finally {
    send.disabled = false;
  }
});

call("/api/info").then((info) => {
  $("notice").textContent = info.notice;
  $("footer").textContent =
    "Mode: " + info.mode + ". Prompt " + info.prompt_version + ". Model " + info.model + ".";
}).catch(() => {
  $("notice").textContent = "The service is not reachable.";
});
