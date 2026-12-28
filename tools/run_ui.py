"""Run the demo web UI on localhost (ADR-0039).

Live: free-tier quota is used only for requests that are not already recorded; paced and capped.
  PYTHONPATH=src uv run python tools/run_ui.py
Offline: replay only, no network and no keys; a ticket that was not recorded reports an error.
  PYTHONPATH=src uv run python tools/run_ui.py --offline
Open http://127.0.0.1:8000 for tickets and http://127.0.0.1:8000/approver for approvals.
There is no sign-in: the approver address stands in for a signed-in approver.
"""

import argparse
import os
import sys
import threading
import time
from pathlib import Path

import httpx2 as httpx
import uvicorn

from northwind_agent.agent.framework_agent import (
    BASES,
    FrameworkLimits,
    MessagePreparer,
    ResponseParser,
    build_client,
    run_agent_framework_sync,
)
from northwind_agent.agent.loop import AgentResult, Ticket
from northwind_agent.budget import load_config
from northwind_agent.desk.audit import AuditLog
from northwind_agent.desk.executor import Executor
from northwind_agent.desk.graph_client import InProcessGraph
from northwind_agent.desk.graph_writer import InProcessWriter
from northwind_agent.desk.proposals import ProposeDeskTools
from northwind_agent.desk.workflow import ApprovalWorkflow, GroupRoleResolver
from northwind_agent.evals.cassette import Mode
from northwind_agent.evals.quota import QuotaTracker, today_utc
from northwind_agent.keys import DEFAULT_PATH, check_env_file, load_env
from northwind_agent.mock_graph.store import load_store
from northwind_agent.mock_graph.writes import Ledger
from northwind_agent.policy.index import PolicyIndex, load_policies
from northwind_agent.providers import spike
from northwind_agent.providers.http_cassette import CassetteTransport
from northwind_agent.providers.timing import TimingTransport
from northwind_agent.web.app import create_app
from northwind_agent.web.auth import OidcAuth
from northwind_agent.web.dev_idp import create_idp
from northwind_agent.web.journal import Journal
from northwind_agent.web.service import AgentRunner, DeskService

ROOT = Path(__file__).resolve().parent.parent
CLOCK = "2026-12-01T09:00:00Z"
DEV_USERS = tuple(
    f"{name}@northwind.example"
    for name in (
        "emily.walsh",
        "sarah.whitfield",
        "jamie.collins",
        "olivia.grant",
        "tom.hargreaves",
    )
)
PACE = {"gemini": 5.0, "groq": 20.0}


def clock() -> str:
    return CLOCK


def main() -> int:
    parser = argparse.ArgumentParser(description="Demo web UI on localhost (ADR-0039)")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--provider", choices=["gemini", "groq"], default="gemini")
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--prompt-version", default="v2")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--fresh", action="store_true", help="discard saved tickets and approvals")
    parser.add_argument("--no-sign-in", action="store_true", help="typed identities, no login")
    args = parser.parse_args()

    secrets: list[str] = []
    api_key = "replay-only"
    config_name = ""
    tracker: QuotaTracker | None = None
    if not args.offline:
        report = check_env_file(DEFAULT_PATH, repo_root=ROOT)
        keys = load_env(DEFAULT_PATH)
        key_name = "GEMINI_API_KEY" if args.provider == "gemini" else "GROQ_API_KEY"
        if not report.ok or not keys.get(key_name):
            print("keys file problem; run tools/check_keys.py (or use --offline)")
            return 1
        api_key = keys[key_name]
        secrets = [value for value in keys.values() if value]
        limits = load_config(ROOT / "config" / "provider_limits.json")
        names = [m for (p, m) in limits.models if p == args.provider]
        resolved = spike.resolve_config_name(names, args.model)
        if resolved is None:
            print("model not in config/provider_limits.json; quota cannot be tracked")
            return 1
        config_name = resolved
        tracker = QuotaTracker(ROOT / ".quota" / "usage.json", limits)

    directory = ROOT / "runs" / "cassettes" / "ui" / args.model.replace("/", "_")
    last = {"t": -1e9}

    def guard(_: str) -> None:
        if tracker is None:
            return
        tracker.check_call(args.provider, config_name, today_utc())
        wait = PACE[args.provider] - (time.monotonic() - last["t"])
        if wait > 0:
            time.sleep(wait)
        last["t"] = time.monotonic()

    def on_live(_: str, tokens: int) -> None:
        if tracker is not None:
            tracker.record(args.provider, config_name, today_utc(), requests=1, tokens=tokens)

    def scrub(text: str) -> str:
        return spike.scrub(text, secrets)

    def run(tools: ProposeDeskTools, ticket: Ticket) -> AgentResult:
        if args.offline:
            transport = CassetteTransport(directory, Mode.REPLAY)
        else:
            transport = CassetteTransport(
                directory,
                Mode.RECORD,
                live=TimingTransport(httpx.AsyncHTTPTransport()),
                guard=guard,
                on_live=on_live,
            )

        def make_client(response_parser: ResponseParser, preparer: MessagePreparer) -> object:
            return build_client(
                base_url=BASES[args.provider],
                model=args.model,
                api_key=api_key,
                transport=transport,
                response_parser=response_parser,
                message_preparer=preparer,
            )

        return run_agent_framework_sync(
            make_client=make_client,
            tools=tools,
            ticket=ticket,
            now=CLOCK,
            provider=args.provider,
            limits=FrameworkLimits(prompt_version=args.prompt_version),
        )

    runner: AgentRunner = run
    store = load_store(ROOT)
    graph = InProcessGraph(store)
    policies = PolicyIndex(load_policies(ROOT / "policies"))
    audit_dir = ROOT / "runs" / "audit" / "ui"
    state = ROOT / "runs" / "state" / "ui.db"
    if args.fresh:
        for old in (state, audit_dir / "workflow.jsonl"):
            old.unlink(missing_ok=True)
    workflow_audit = AuditLog("workflow", clock, path=audit_dir / "workflow.jsonl", resume=True)
    workflow = ApprovalWorkflow(workflow_audit, GroupRoleResolver(store), clock)
    ledger = Ledger()
    writer = InProcessWriter(store, ledger, workflow.is_executing)
    executor = Executor(workflow=workflow, reader=graph, writer=writer, audit=workflow_audit)
    service = DeskService(
        graph=graph,
        policies=policies,
        run_agent=runner,
        workflow=workflow,
        executor=executor,
        changes=lambda: list(ledger.entries),
        clock=clock,
        audit_dir=audit_dir,
        scrub=scrub,
        journal=Journal(state),
    )
    with workflow_audit.replaying():
        print(f"restored {service.restore()} ticket(s)")
    info = {
        "mode": "offline (replay only)" if args.offline else "live (recorded to a cassette)",
        "prompt_version": args.prompt_version,
        "model": args.model,
    }
    auth = None
    if not args.no_sign_in:
        redirect = f"http://127.0.0.1:{args.port}/auth/callback"
        issuer = os.environ.get("OIDC_ISSUER", "")
        client_id = os.environ.get("OIDC_CLIENT_ID", "northwind-desk")
        if not issuer:
            issuer = f"http://127.0.0.1:{args.port + 1}"
            idp = create_idp(issuer, client_id, redirect, DEV_USERS)
            server = uvicorn.Server(
                uvicorn.Config(idp, host="127.0.0.1", port=args.port + 1, log_level="warning")
            )
            threading.Thread(target=server.run, daemon=True).start()
        auth = OidcAuth(issuer=issuer, client_id=client_id, redirect_uri=redirect)
    app = create_app(service, info, auth=auth)
    print(f"serving on http://127.0.0.1:{args.port} ({info['mode']}); Ctrl+C to stop")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
