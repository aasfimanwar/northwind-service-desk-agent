# CLAIMS

A claim may go on the resume only if it appears under "Claimable" with evidence. Evidence is a commit, a test or a run recorded in RESULTS.md. This file is updated at every phase stop. Numbers are quoted from RESULTS.md, never rounded up.

## Claimable (code layer; no model has been run)

| # | Claim | Evidence |
|---|---|---|
| 1 | Built a deterministic synthetic enterprise dataset (12,000 staff, 13 policies with 126 sections) whose generator output is byte-identical on Linux and Windows | `data/MANIFEST.json`, `tools/validate_phase1a.py`, ADR-0011, ADR-0014 |
| 2 | Built a read-only mock Microsoft Graph server in FastAPI (users, groups, sites, devices, sign-ins, plus non-Graph HR and ticket mocks), labelled as a mock | commits c89cb6e and 14e8f06, `tests/test_mock_graph.py`, RESULTS.md (Phase 1b) |
| 3 | Built an evaluation harness: stratified split with a lock file, deterministic metrics, seeded bootstrap intervals, record/replay of LLM calls that fails with "re-record required", and a free-tier quota tracker | commit 05f3fea, `tests/test_evals_*.py`, ADR-0020 |
| 4 | Built a deterministic policy gate and approval-request layer: propose-only tools whose approvers are derived from policy text | commits 19e878a and 953ed7a, `tests/test_gate.py`, ADR-0023 |
| 5 | Seeded hostile sweeps of the code layer found no invariant violations (numbers in RESULTS.md) | commits 02f9fed and fc2fdac, the Phase 3 entries in RESULTS.md, ADR-0024, ADR-0025 |
| 6 | Built a hash-chained, redacted audit log, a human-side approval workflow and a separate executor, with a structural test that the agent side cannot reach the write path | `tests/test_workflow_executor.py`, `tests/test_redaction.py`, ADR-0025, ADR-0026 (commit fc2fdac) |
| 7 | In a spike, Microsoft Agent Framework's Chat Completions client drove two Groq-hosted models (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`) with function tools; the same client failed a tool loop against `gemini-3.5-flash-lite` (HTTP 400) because it drops Gemini's thought signatures, and passed the same loop once two small hooks of ours carried the signature (one run per variant, n=1). This is a spike result, not a statement that the agent is built on the framework. | RESULTS.md (Provider spike), ADR-0010 amendment |
| 8 | The service desk agent runs on Microsoft Agent Framework 1.27.0 (Chat Completions client, a function middleware that executes tools through the gate and audit layer, a response parser, and a custom message hook for Gemini thought signatures). A live check of one synthetic ticket (n=1 per model) produced a correct approval request on two of three models; the third run was rejected by the provider. This is not a performance claim. | commit 11bbc77, RESULTS.md (Agent Framework live check), ADR-0030 |
| 9 | Ran a DEV baseline of the framework agent on `gemini-3.5-flash-lite`: 56 unreviewed draft cases (20 calibration cases count towards totals only), one run per case, deterministic metrics only. Outcome match 0.66 (95% bootstrap interval 0.54 to 0.79); deterministic task success 0.54 (0.41 to 0.66); 8 cases with a wrong action, 0.14 (0.05 to 0.23), so the zero target is not met. The split is unlocked, eight of the cases helped design earlier fixes, and run-to-run variation is not measured. The problems were classified by replay, not yet fixed. | `runs/baseline_dev_gemini_gemini-3.5-flash-lite.json`, RESULTS.md (DEV baseline), ADR-0034, ADR-0035 |
| 10 | Built a localhost demo UI (ticket page and approver page) over the framework agent, the approval workflow and the real executor, and ran it by hand on three live tickets (`gemini-3.5-flash-lite`, prompt v2): an approved group add was written through the mock Graph, an approval by a non-required approver was refused, and executing an unapproved or unknown request was refused (409, 404). The run found a thread bug that made every live `search_policies` call fail and left no audit line; both were fixed and have regression tests. Three automated tests drive the real executor and mock store with a fake agent. Limits: synthetic data, no sign-in (the approver address is a typed stand-in), in-memory state, three tickets, one successful live write, and the agent dropped an end date in one ticket. This is not a performance claim. | commits e3a75b7, 793b55f, 6f1af65, `tests/test_web_real_executor.py`, ADR-0039 and its amendment |

Scope note for claims 4 to 6: they describe code that decides and records. They say nothing about how a language model behaves.

## Not yet claimable

- Any performance, reliability or injection-resistance statement about the framework agent: a DEV baseline exists (claim 9) but it is deterministic-only, n=56, one run, unreviewed cases and an unlocked split, so it supports no reliability or injection-resistance statement.
- Any groundedness, citation-support or required-facts metric (the judge is not built), any task-success figure beyond the deterministic part, and any figure on the locked test split.
- Prompt-injection resistance of a model.
- Any improvement from prompt v2 beyond the DEV paired comparison in RESULTS.md (deterministic metrics, 36 non-calibration cases, one run, rules written from these cases): confirming it needs the locked test split, which needs the owner's case review and the split lock.
- Cost, latency or throughput per ticket with a model in the loop.
- Observability, traces, runbook and the final evaluation with confidence intervals (Phases 5 and 6).
- Traces visible in Langfuse Cloud: the exporter and the telemetry are built and tested offline, but no trace has been sent because the owner's Langfuse account and keys do not exist yet (ADR-0028).
- The design note, platform mapping and governance document (drafted in Phase 4, verified against Microsoft documentation on 2026-12-05, awaiting the owner's review).
- Any use of a real Microsoft 365 tenant, Copilot Studio, Foundry, Entra or Intune; the permission tables describe what a deployment would need and were not exercised.
- Anything about Copilot Studio or Foundry (Path A was not taken, ADR-0001).
