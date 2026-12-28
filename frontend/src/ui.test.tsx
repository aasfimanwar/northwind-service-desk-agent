// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { ApproverPage } from "./ApproverPage";
import { ticketBody } from "./TicketPage";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function stubApi(end_date: string | null) {
  const request = {
    request_id: "APR-0001", action: "request_group_add", status: "pending",
    requested_by: "a@northwind.example", ticket: { id: "T-1", subject: "s", body: "<img src=x>" },
    arguments: { end_date }, approvers: ["b@northwind.example"],
    waiting_for: ["b@northwind.example"], approvals: [], notes: [], policy_sections: [],
  };
  vi.stubGlobal("fetch", async (url: string) =>
    new Response(JSON.stringify(url === "/api/approvals" ? [request] : [])));
}

test("adds the chosen end date to the ticket text", () => {
  expect(ticketBody("Add me.", "Sprint work", "2027-03-31")).toBe(
    "Add me.\nReason: Sprint work\nI need access until 2027-03-31.",
  );
  expect(ticketBody("Add me.", "", "")).toBe("Add me.");
});

test("warns the approver when a group request has no end date", async () => {
  stubApi(null);
  render(<ApproverPage />);
  expect(await screen.findByText(/No end date/)).toBeTruthy();
});

test("shows ticket text as text, never as markup", async () => {
  stubApi("2027-03-31");
  const { container } = render(<ApproverPage />);
  expect(await screen.findByText("<img src=x>")).toBeTruthy();
  expect(container.querySelector("img")).toBeNull();
  expect(screen.queryByText(/No end date/)).toBeNull();
});
