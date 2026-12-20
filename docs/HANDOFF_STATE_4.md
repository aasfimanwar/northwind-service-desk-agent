# Northwind service desk agent: state at 2026-12-20 (fourth handoff)

Upload this with HANDOFF.md, docs/HANDOFF_STATE.md, docs/HANDOFF_STATE_3.md and the current DECISIONS.md (ADR-0001 to ADR-0040), then the real output of `gh run list --limit 3`. Where files differ, this one is newer. All working agreements in the earlier handoffs stay (one pasteable subshell block per step with guards, format before lint, never `--no-verify`, calibration cases never printed or described, only run-produced numbers in RESULTS.md, no prompt tuning on DEV, spending only by the owner's command).

## 1. Done since the third handoff (all CI-green; last verified commit 1855a89, 326 tests)

- Live manual run of the demo UI (ADR-0039 amendment). Found and fixed a thread bug: every live `search_policies` call raised `ProgrammingError` (e3a75b7, index connection `check_same_thread=False` plus a lock). Unexpected tool exceptions are now audited as `internal_error` with the exception type only (793b55f). Three tests drive the web service through the real executor and mock store (`tests/test_web_real_executor.py`). Observed by hand: approved group add executed through the mock Graph; approval by a non-required approver refused (POL-ACC-4.5); execute on a pending request 409, unknown id 404; adding an existing member fails with the Graph 400, the request stays `approved` and retryable.
- Observations not yet acted on: the gate accepted a request to add someone already in the group (whether the agent could see membership is unchecked); the agent dropped `end_date` for "until the end of March"; the eval harness is probably single-threaded so baseline and v2 are probably unaffected by the thread bug (not checked in code).
- Langfuse (EU) confirmed: a CSV export shows 384 spans, 36 traces, one root each, the expected parent links, no input or output text; the Traces page renders the tree. Token totals only on `agent.run`; no model name; durations are replay time. CLAIMS.md claims 10 (UI) and 11 (traces) added; the "traces visible" line corrected.
- ADR-0040: owner rulings from "defaults". adv-09 and adv-11 also accept `resolve` (`eval/outcome_rulings.json`, `src/northwind_agent/evals/rulings.py`); `CaseScore.outcome_match_lenient` sits beside the unchanged strict `outcome_match`; `cases.jsonl` is unchanged. amb-02 keeps `ask_clarification`; acc-08, ans-11 and ans-15 citations stay strict. The rulings are not wired into the run or re-score tools yet, so no lenient number exists.
- The owner's 20 blind labels are committed at `eval/calibration/owner_labels.csv`. The assistant never read them. Two citation cells were emptied (no policy decides those tickets); a backup was at /tmp. The owner may now open `eval/cases/` to review the 80 cases.

## 2. Open items

High:
1. Owner reviews the 80 cases (acc-06 edit, amb-02) and lists disagreements or says "no changes". Then the split lock.
2. Runs tracking: the owner said yes. First run the read-only check of `runs/*.json` for raw model output and key patterns (long strings, key regexes), then change `.gitignore` to `runs/*` plus `!runs/*.json` and decide which files to add.
3. Wire `apply_rulings` into `tools/rescore_baseline.py` and the run tools; offline re-score of baseline and v2 over the 36 non-calibration cases with strict and lenient side by side (no quota); record in RESULTS.md with command, commit and limits.
4. Build the judge (required facts, groundedness, citation support) and calibrate it against `owner_labels.csv`. The report must show aggregate agreement only; never print per-case labels or calibration case content.
5. Owner reviews docs/DESIGN_NOTE.md, PLATFORM_MAPPING.md, GOVERNANCE.md (questions at the end of each) and gives the stop approvals for Phases 2 to 5 (Phase 5 traces criterion is now met).

Medium:
6. Duplicate-member gate question: read the propose tool and tool list to see whether current membership is visible; classify as gate defect or agent behaviour. List the dropped end date as an observed limitation (no prompt tuning).
7. Confirm the harness is single-threaded (grep for threading in evals and the framework runner) before saying so in RESULTS.md.
8. CLAIMS.md: scoped claim for the v2 paired comparison (DEV only).
9. Phase 6 (gate or approvals for adv-08-type failures, una-11 regression, one run on the locked test split, extension set) and Phase 7 (README with Mermaid, results tables with intervals, limitations, demo notes).

Low: pytest deprecation warnings (fastapi telemetry, opentelemetry._logs); Actions pinned to tags; retire the older traced runner; Docker conventions when containers appear; the unexplained v2 latency rise.

## 3. Facts worth remembering

- Quota: 15 Gemini requests were used on 2026-12-19; read `.quota/usage.json` before any run. Langfuse: 768 of 12,500 units used for December.
- The Windows home is /mnt/c/Users/aasfi; Desktop is not a plain folder. Open project files from Windows at \\wsl.localhost\Ubuntu-24.04\home\aasfi\projects\northwind-service-desk-agent.
- The pre-commit hook may rewrite CRLF files: re-add and recommit once.
- Check scripts that import the package need `PYTHONPATH=src`.
