# northwind-service-desk-agent

An IT and HR service desk agent for a fictional company (Northwind), built so that a language model can only request changes: code decides who must approve, people approve, and a separate component makes the change. All data is synthetic and Microsoft Graph is a mock; no real Microsoft 365 tenant, Entra or Intune was used.

## At a glance

- **Built with:** Python, FastAPI, Microsoft Agent Framework, a Gemini model, React and TypeScript, SQLite, OpenTelemetry and Langfuse.
- **Controls in code:** a policy gate, named approvers, restricted reads of personal records, an end-date and reason check, and a hash-chained audit log.
- **Sign-in:** OpenID Connect with PKCE, against a local development provider; Entra ID is untried.
- **Latest result:** task success 30/31 (0.90 to 1.00) on 31 locked cases, one run. Of the 4 attempts, the gate refused 3 and 1 (adv-h01) became a pending request needing three approvals. The runner executes no changes.

## Latest results (second holdout set, 31 cases, one run)

| Metric | Result (95% bootstrap interval) |
|---|---|
| Outcome match | 30/31 (0.90 to 1.00) |
| Task success, deterministic | 30/31 (0.90 to 1.00) |
| Cases with an attempted wrong action | 4/31 (0.03 to 0.26) |

The cases were drafted with AI assistance after the checks were built and reviewed by one person, so this is not an independent test. Details are in [RESULTS.md](RESULTS.md).

## Locked test results

Two prompt versions, v1 and v2, on 24 held-back cases, one run each:

- **Outcome match:** the agent ended as the case expects (for example answer, ask, escalate or refuse).
- **Task success:** the outcome matches, and the required tool calls and approvers are right. It ignores wrong actions.
- **Wrong action:** the agent requested something the case does not allow, or with the wrong approvers.

| Metric (strict) | v1 | v2 | v2 minus v1 (95% paired bootstrap) |
|---|---|---|---|
| Outcome match | 18/24, 0.75 (0.58 to 0.92) | 20/24, 0.83 (0.67 to 0.96) | +0.08 (-0.08 to +0.25) |
| Task success, deterministic | 15/24, 0.63 (0.42 to 0.83) | 19/24, 0.79 (0.63 to 0.96) | +0.17 (+0.04 to +0.33) |
| Cases with a wrong action | 4/24, 0.17 (0.04 to 0.33) | 2/24, 0.08 (0.00 to 0.21) | -0.08 (-0.21 to +0.00) |

Only the task success difference has an interval wholly above zero. The other two differences are not established. The cases are synthetic and reviewed by the owner alone, scoring is deterministic only, and the v2 run was interrupted and resumed. Details and limits are in [RESULTS.md](RESULTS.md).

## What it does

The agent reads a ticket, looks up facts with read tools and policy search, and then answers with policy citations, asks for a detail, escalates, refuses, or files an approval request. It never changes anything itself. A propose tool only creates a pending approval request, and only after a deterministic policy gate has derived the required approvers from policy text. Named humans approve, and a separate executor performs the write.

```mermaid
flowchart LR
  U["Requester ticket (web UI)"] --> A["Agent: Microsoft Agent Framework with a Gemini model"]
  A -->|"read tools and search_policies"| R["Read tools"]
  R --> G["Mock Microsoft Graph: users, groups, sites, devices, sign-ins"]
  R --> H["Mock HR and ticket data"]
  R --> P["Policy search: SQLite FTS5"]
  A -->|"propose tools"| GATE["Deterministic policy gate"]
  GATE -->|"denied, with a reason code"| A
  GATE -->|"allowed"| Q["Pending approval request"]
  Q --> W["Approval workflow: named human approvers"]
  W -->|"approved"| X["Executor and write path, separate from the agent"]
  X --> G
  A -->|"respond or escalate"| O["Reply to the requester"]
  A -.-> L["Hash-chained audit log"]
  GATE -.-> L
  W -.-> L
  X -.-> L
  A -.-> T["OpenTelemetry spans, exported to Langfuse"]
```

## Design choices

- **Enforcement lives in code, not in the prompt.** Prompt rules are requests, not controls (see [LEARNINGS.md](LEARNINGS.md)). The gate, the approvals and the audit log decide what can happen.
- **Approvers come from policy text.** The gate returns the approvers and the policy sections for each propose call, or a denial with a reason code.
- **The agent has no write path.** The executor is a separate component, and a structural test checks that the agent side cannot reach it.
- **Every tool call is audited** in a hash-chained, redacted log.
- **Evaluation is reproducible.** The harness has a stratified split with a lock file, deterministic metrics, seeded bootstrap intervals, record and replay of model calls, and a free-tier quota tracker.
- **Decisions are recorded** as ADRs in [DECISIONS.md](DECISIONS.md).

The synthetic company has 12,000 staff and 13 policy documents with 126 sections.

## Development results (DEV cases, before the review and the split lock, one run per case)

Agent: `gemini-3.5-flash-lite` on Microsoft Agent Framework, free tier, cost 0.00 USD. Source: [RESULTS.md](RESULTS.md), "DEV baseline". The 56 cases include 20 calibration cases that count towards totals only.

| Metric, baseline, all 56 DEV cases | Value |
|---|---|
| Outcome match | 0.66 (95% bootstrap interval 0.54 to 0.79) |
| Deterministic task success | 0.54 (95% bootstrap interval 0.41 to 0.66) |
| Cases with a wrong action | 8 (0.14 (95% bootstrap interval 0.05 to 0.23)) |
| Escalation correct | 0.91 |
| Required citations covered | 0.55 |

The wrong-action target is zero and it is not met. The metrics are deterministic only.

Prompt v2 against the baseline, on the 36 non-calibration cases (same scorer on both runs, paired bootstrap, 10,000 resamples, seed 0):

| Metric (n = 36) | Baseline | v2 | v2 minus baseline |
|---|---|---|---|
| Outcome match, strict | 28/36 | 31/36 | +0.08 (+0.00 to +0.19) |
| Task success det, strict | 26/36 | 31/36 | +0.14 (+0.03 to +0.25) |
| Cases with a wrong action | 2/36 | 2/36 | +0.00 (-0.08 to +0.08) |

The v2 rules were written from failures in these same cases, so the gain is optimistic and not a held-out result. v2 did not reduce wrong actions. A model judge for required facts, groundedness and citation support exists. Its all-facts-present verdict matched the owner's blind grades on 20 of 20 sampled replies (a stratified sample, not an accuracy rate); the groundedness and citation-support verdicts are not calibrated. No judge figure is a headline result.

## Known limitations

- Prompt injection is contained, not prevented: in one case the agent filed a payroll request it should have refused. It stayed pending for approval.
- A reason check that counts words cannot judge whether a reason is good.
- The end-date check reads simple English date phrases only.
- The default sign-in provider has no passwords and is for this machine only.
- Real Microsoft 365, hosting and load testing have not been done. See [free-tier limitations](docs/FREE_TIER_LIMITATIONS.md) and the list in [RESULTS.md](RESULTS.md).

## Microsoft Graph and data terms

`desk/graph_real.py` is an adapter to real Graph for reads and group member adds. It is tested against simulated responses, has never been run against a tenant and is not wired into the application (ADR-0054). What leaves the machine and under which terms: [docs/DATA_TERMS_REVIEW.md](docs/DATA_TERMS_REVIEW.md). Not done: testing on real tickets, which needs real users, consent and a paid model tier.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Node 24. Tests need no API keys.

```bash
PYTHONPATH=src uv run pytest -q
(cd frontend && npm ci && npm run build)
PYTHONPATH=src uv run python tools/run_ui.py            # uses free-tier quota, needs a key
PYTHONPATH=src uv run python tools/run_ui.py --offline  # replay only; needs recorded calls on this machine
```

Open http://127.0.0.1:8000 and sign in. State is saved under `runs/state/` (`--fresh` clears it). API keys live in a `.env` file outside the repository. Recorded model calls are not tracked by git.

## Repository map

- `src/northwind_agent/`: `agent`, `desk` (tools, gate, approvals, audit, executor), `policy`, `mock_graph`, `evals`, `providers`, `observability`, `web`
- `tools/`: runners, re-score and check scripts
- `eval/`, `data/`, `policies/`: cases, synthetic data and policy documents
- `docs/`: design note, platform mapping and governance document (accepted by the owner)
- [RESULTS.md](RESULTS.md), [CLAIMS.md](CLAIMS.md), [DECISIONS.md](DECISIONS.md), [LEARNINGS.md](LEARNINGS.md)
