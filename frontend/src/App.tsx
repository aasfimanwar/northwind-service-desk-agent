import { useEffect, useState } from "react";
import { api, type Info, type Me } from "./api";
import { ApproverPage } from "./ApproverPage";
import { TicketPage } from "./TicketPage";

export function App({ path }: { path: string }) {
  const [info, setInfo] = useState<Info | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    api<Info>("/api/info").then(setInfo, () => setInfo(null));
    api<Me>("/api/me").then(setMe, () => setMe({ auth: false, user: null }));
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
        {me?.user && (
          <span>
            {me.user}{" "}
            <button
              className="secondary"
              onClick={() => api("/auth/logout", {}).then(() => window.location.reload())}
            >
              Sign out
            </button>
          </span>
        )}
      </header>
      <main>
        {info && <p className="notice">{info.notice}</p>}
        {me && me.auth && !me.user && (
          <p>
            <a href="/auth/login">Sign in to continue</a>
          </p>
        )}
        {me && (!me.auth || me.user) &&
          (approver ? (
            <ApproverPage user={me.user ?? undefined} />
          ) : (
            <TicketPage user={me.user ?? undefined} />
          ))}
      </main>
      {info && (
        <footer>
          Mode: {info.mode}. Prompt {info.prompt_version}. Model {info.model}.
        </footer>
      )}
    </>
  );
}
