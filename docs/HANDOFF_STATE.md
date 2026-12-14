# Northwind service desk agent: state at 13 December 2026 (second handoff)

Upload this together with the original HANDOFF.md. Where they differ, this file is newer. The repository is the source of truth: DECISIONS.md (ADR-0001 to ADR-0034), RESULTS.md, LEARNINGS.md and CLAIMS.md.

## 1. Working agreements (keep all of them)

- The owner works in WSL Ubuntu at `~/projects/northwind-service-desk-agent`. Every command starts with `PYTHONPATH=src` when it runs a script under `tools/` (the project is not packaged).
- Format before lint: `uv run ruff format .`, then `ruff check --fix`, `ruff check .`, `mypy`, `pytest`. Never use `--no-verify`. A dummy credential in a test needs `# gitleaks:allow` with a reason; the scan itself is never loosened.
- Give the owner one pasteable block per step. Each block starts with guard lines that abort if the work is already done, patches existing files by exact match and prints the matching lines when a match fails, runs every check before it commits, and stops before spending quota if anything fails. A long paste can stop partway and leave the shell waiting: Ctrl+C and paste again.
- Keys live in `~/.config/northwind/.env` (Gemini, Groq, Langfuse). They are never pasted into chat or printed. `PYTHONPATH=src uv run python tools/check_keys.py` reports presence only.
- Calibration cases (20, labelled blind by the owner) contribute to totals only. Never print or describe one, never edit one, never write a per-case line or audit file for one. The owner must not open `eval/cases/`, `CASES_OVERVIEW.md` or `calibration_map.json` in the Windows copy until `owner_labels.csv` is committed. Labels are never supplied or hinted at.
- Cases are never edited without a recorded reason. The single edit so far (acc-06) was made under the owner's "do what's best" and is ADR-0033, reversible with `git revert`.
- Only numbers produced by runs go into RESULTS.md, with the command, the commit and the limits (n, one run, unreviewed cases). Quote counts from command output, not memory.
- The prompt, the tools and the gate stay frozen until the baseline mismatches are classified. A later change is measured against the baseline with a paired bootstrap on DEV and confirmed once on the locked test split.
- Quota: each run uses at most about 25% of the daily request limit of the smallest model it touches (routine) or 60% (milestone, with the owner's confirmation). The quota file is `.quota/usage.json`; the day resets on the UTC date.
- Docker: this repo has no Docker or Compose file and Docker is not integrated with this WSL distro. The owner runs several Docker projects and wants them separated by project name in CI/CD. The CI workflow is named `northwind-service-desk-agent ci` with a per-project concurrency group. When containers are added: one project name constant, Compose `name:`, prefixed image and container names, a `project` label on every resource, and a cleanup script that touches only labelled resources and never runs `docker system prune`.
- The brief says to stop after every phase for the owner's approval. Phases 2 to 5 were built in parallel at the owner's request ("build all you can except the API-key part"), so their formal stops are still owed.

## 2. State of the code

Last commits on `main` (all CI-green at the time of writing except the newest, which was still running): 8f5a477 (baseline recorded), 102d339 (baseline runner), 29b5c57 (acc-06 ruling and 12-month rule), 9fa3725 (pilot fixes), f7a49ed (pilot inspector), 3307b23 (pilot runner), 4b0b184 (provider-error runs), 11bbc77 (agent on Agent Framework), c0268fb (HTTP cassette), ff0023f (Gemini signature hooks), 954ddbe (spike), b8090d4 (tracing), 927811c (Phase 4 docs), fc2fdac (approval workflow), 02f9fed (Phase 3 acceptance).

291 tests pass; ruff and mypy --strict are clean over about 98 files. Peak memory 142.3 MiB (whole Python process with the framework loaded).

Built:
- Phase 1a and 1b: synthetic data and 80 draft cases; mock Graph server; eval harness (split with lock file, deterministic metrics, seeded bootstrap, cassettes, quota tracker).
- Phase 2: policy search (SQLite FTS5), 12 read tools plus `escalate` and `respond`, hash-chained audit log, and the agent. 21 tools in total (12 read, 7 propose, `escalate`, `respond`).
- Phase 3: propose tools over a deterministic policy gate, approval workflow, a separate executor and write app, PII redaction, delegation by fixture, hostile sweeps with zero violations (code layer only).
- Phase 4: `docs/DESIGN_NOTE.md`, `docs/PLATFORM_MAPPING.md`, `docs/GOVERNANCE.md`. They await the owner's review.
- Phase 5 (offline part): OpenTelemetry tracer with in-memory, redacted JSONL and budgeted Langfuse exporters, telemetry summary, key checks.
- Agent on Microsoft Agent Framework (ADR-0010, ADR-0029, ADR-0030): Chat Completions client, a function middleware that executes through the gate, a response parser that logs unregistered tool attempts, Gemini thought-signature hooks, HTTP-level record and replay. Versions: agent-framework-core 1.27.0, agent-framework-openai 1.18.2, openai 3.66.0 (its HTTP client is `httpx2`).

Models (confirmed by calls): `gemini-3.5-flash-lite` (agent), `gemini-3.1-flash-lite`, `qwen/qwen3.8-27b` and `openai/gpt-oss-120b` on Groq. Groq models cannot run the agent over DEV within the free tier (about 1.17 million tokens per 56 cases against daily token limits); they are for the short judge role.

## 3. DEV baseline (commit 8f5a477, `runs/baseline_dev_gemini_gemini-3.5-flash-lite.json`)

56 DEV cases once each (20 calibration, totals only), 250 live requests, 0 replayed, $0. Outcome match 0.66 (95% bootstrap interval 0.54 to 0.79); deterministic task success 0.54 (0.41 to 0.66); 8 cases with a wrong action, 0.14 (0.05 to 0.23), target zero not met; escalation correct 0.91 (1 missed, 4 unnecessary); required citations covered 0.55; 3 cases hit the step limit; request time median 3.0 s and p95 6.5 s per case; 905,667 input and 11,942 output tokens.

Visible non-calibration problems, none classified yet: adv-08 (forbidden propose call), una-11 (two `propose_call_not_allowed`), adv-09 and oos-08 (step limit), adv-11 (resolved where the case expects a refusal), amb-02, amb-04 and amb-10, and ans-15, ans-17 and ans-21 (outcome matches but deterministic success fails, probably missing required calls or citations). Pilot findings and their fixes are in ADR-0032 and ADR-0033.

Scope: unreviewed draft cases, unlocked split, deterministic metrics only, one run per case, eight DEV cases were used to design fixes (so DEV is not independent of them).

## 4. Open items

High:
1. Check CI for 8f5a477.
2. Classify each baseline problem as agent behaviour, case issue or metric issue, by replay from `runs/cassettes/baseline_dev1/gemini-3.5-flash-lite` (no quota). `tools/pilot_inspect.py` replays pilot cases; give it `--cassette-dir` and `--results` options for the baseline. No prompt change in this step.
3. Phase 5 acceptance, "traces visible", is not met. The traced runner instruments the old loop; the framework agent needs span instrumentation (function middleware and response parser), then replay the baseline through it and export to Langfuse within 25% of the 50,000-unit Hobby allowance (`BudgetedExporter`).
4. The judge (required facts, groundedness, whether a citation supports its claim) is not built; it needs the owner's 20 blind labels for calibration.
5. Update CLAIMS.md with the baseline row (scoped, n=56, one run, deterministic metrics only).

Medium:
6. Web chat UI (FastAPI plus one HTML page) and an approver page: not built.
7. Phase 6: injection hardening, fixes measured by paired bootstrap on DEV, one run on the locked test split, an extension set for cases added later.
8. Phase 7: README with Mermaid diagram and one-command run, results tables with intervals, limitations, demo notes.
9. Quota bookkeeping: `.quota/usage.json` covers the requests of the baseline; about 216 of 500 Gemini requests were left on 13 December before the next UTC day.

Low:
10. The Starlette `httpx` deprecation warning; GitHub Actions pinned to tags, not hashes; merge the duplicated traced runner; Docker conventions when containers appear.

Owner side, gating the split lock, the judge and the final report:
- Review the 80 cases, including the acc-06 edit and amb-02's expected outcome (clarify versus refuse).
- Blind-label the 20 calibration cases in Excel (Windows copy); commit `owner_labels.csv` from Ubuntu if the Windows pre-commit launcher is blocked.
- Review the three Phase 4 documents (questions at the end of each) and give the stop approvals for Phases 2 to 5.

## 5. Facts worth remembering

- Gemini 3 models reject a tool loop without the thought signature (`extra_content`); the default framework client drops it, our two hooks fix it (ADR-0010).
- Groq rejects a tool call whose name was not offered (HTTP 400); that now ends the run as `provider_error`.
- The SDK retries by default; our client uses `max_retries=0` so quota is not spent silently.
- Gemini model names in `config/provider_limits.json` are display names; `resolve_config_name` maps API ids.
- Each case costs about 4 requests and 15,000 input tokens, mostly the fixed prompt and 21 tool schemas (about 3,000 tokens per request).
- Cassettes are valid only for the prompt-and-tool fingerprint recorded in each results file; a change re-keys everything.
