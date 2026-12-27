import { useEffect, useState } from "react";
import { api, type Info } from "./api";
import { ApproverPage } from "./ApproverPage";
import { TicketPage } from "./TicketPage";

export function App({ path }: { path: string }) {
  const [info, setInfo] = useState<Info | null>(null);
  useEffect(() => {
    api<Info>("/api/info").then(setInfo, () => setInfo(null));
  }, []);
  const approver = path === "/approver";
  return (
    <>
      <header>
        <strong>Northwind service desk</strong>
        <nav aria-label="Main">
          <a href="/" aria-current={approver ? undefined : "page"}>New ticket</a>
          <a href="/approver" aria-current={approver ? "page" : undefined}>Approvals</a>
        </nav>
      </header>
      <main>
        {info && <p className="notice">{info.notice}</p>}
        {approver ? <ApproverPage /> : <TicketPage />}
      </main>
      {info && (
        <footer>
          Mode: {info.mode}. Prompt {info.prompt_version}. Model {info.model}.
        </footer>
      )}
    </>
  );
}
