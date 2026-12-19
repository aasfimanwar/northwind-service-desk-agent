# Northwind service desk agent: state at 2026-12-17 (third handoff)

HEAD is b86ac49.

Upload this together with HANDOFF.md and docs/HANDOFF_STATE.md (the second handoff). Where they differ, this file is newer. The repository is the source of truth: DECISIONS.md (ADR-0001 to ADR-0039), RESULTS.md, LEARNINGS.md and CLAIMS.md. The DECISIONS.md uploaded to the previous chat stopped at ADR-0018, so upload the current one. Quote the output of `gh run list --limit 3` itself, never a placeholder.

## 1. Working agreements (all of them stay)

- The owner works in WSL Ubuntu at `~/projects/northwind-service-desk-agent`. Scripts under `tools/` run with `PYTHONPATH=src`. Format before lint: `uv run ruff format .`, `ruff check --fix`, `ruff check .`, `mypy`, `pytest`. Never `--no-verify`. A dummy credential in a test needs `# gitleaks:allow` with a reason. The line limit is 100; ruff also flags a bare `pytest.raises` (give it `match=`) and `assert a and b` (split it).
- One pasteable block per step, wrapped in a subshell `( ... )`. Each block starts with guard lines that abort if the work is done or the tree is not in the expected state, patches by exact match and prints the matching lines when a match fails, runs every check before it commits, and stops before spending quota. A long paste can stop partway and leave the shell waiting: Ctrl+C and paste again. The terminal echo of a pasted block can look garbled; judge by the output and the checks, not the echo.
- Guards compare the exact `git status --porcelain` state. A block that fails midway can leave files staged (`A `, `M `) or untracked (`??`), so a recovery block must expect exactly that state. `git commit -q` hides the commit line: print `git log --oneline -1`.
- `runs/` is in `.gitignore` and nothing under it is tracked (results JSONs, cassettes, traces, audit logs exist only on the owner's machine). `git add -f` only deliberately.
- Keys live in `~/.config/northwind/.env` (Gemini, Groq, Langfuse). Never pasted into chat or printed. `PYTHONPATH=src uv run python tools/check_keys.py` reports presence only.
- Calibration cases (20, labelled blind by the owner) contribute to totals only. Never print, describe, replay per case, trace or edit one. The owner must not open `eval/cases/`, `CASES_OVERVIEW.md` or `calibration_map.json` in the Windows copy until `owner_labels.csv` is committed. Labels are never supplied or hinted at.
- Cases are never edited without a recorded reason (the single edit so far is acc-06, ADR-0033).
- Only numbers produced by runs go into RESULTS.md, with the command, the commit and the limits (n, one run, unreviewed cases). Quote counts from command output, not memory.
- Quota: a routine run uses at most about 25% of the daily request limit of the smallest model it touches, a milestone run 60% with the owner's confirmation. `.quota/usage.json`; the day resets on the UTC date. Spending is the owner's command (`--confirm-spend`, `--confirm-export`), never run by the assistant's block.
- Docker: this repo has no Docker or Compose file. The owner runs several Docker projects and wants them separated by project name in CI/CD (CI workflow `northwind-service-desk-agent ci`, per-project concurrency group). When containers are added: one project name constant, Compose `name:`, prefixed image and container names, a `project` label on every resource, and a cleanup script that touches only labelled resources.
- Verify before assuming. Three assistant errors this session: assuming the baseline JSON was tracked by git, switching the Langfuse host on a guess, and calling a rule a fix for cases whose only fault was citations. When a fact decides a step, read it with a read-only block first.
- Do not tune the prompt on DEV any more (section 3). Do not say traces are "visible" until the owner confirms it.

## 2. State of the code

CI was green through the docs commit that follows the trace export; the CI run for the web UI commit had not appeared when this was written, so check it first. 316 tests passed at the last run.

- ADR-0035 (Proposed): the 14 flagged non-calibration baseline cases classified by replay (agent behaviour, case or label issue, metric issue). `tools/pilot_inspect.py` takes `--results`, `--cassette-dir` and `--prompt-version`.
- ADR-0036 (Accepted): `score_case(..., canonical_devices=True)` counts `get_device_compliance` by the requester's own address as the device a case names (when the case names exactly one). `tools/rescore_baseline.py` re-scores the 36 non-calibration baseline cases offline and writes `runs/baseline_dev_rescored.json`.
- ADR-0037 (Proposed, with an outcome section): prompt v2 is v1 plus `V2_RULES` (rules 9 to 15) in `agent/prompt.py`, chosen by `FrameworkLimits.prompt_version` (default `v1`, so the baseline cassettes still replay). `tools/v2_run.py` (`--dry-run`, `--confirm-spend`; cassettes `runs/cassettes/v2_dev1`, results `runs/v2_dev_gemini_gemini-3.5-flash-lite.json`). `evals/compare.py` and `tools/compare_runs.py`: paired bootstrap, b minus a, 10,000 resamples, seed 0.
- ADR-0038 (Proposed): optional `tracer` in the framework agent, `DeskToolMiddleware`, the response parser and `run_case_framework_async`; helpers in `observability/spans.py`. Spans: `replay.case` > `agent.run` > `tool.call` and `llm.response`. Attributes are names, counts, token numbers and decision codes only. `tools/trace_baseline.py` replays the non-calibration baseline cases under a tracer, checks the trees, writes `runs/traces/baseline_dev_spans.jsonl`, and exports only with `--confirm-export`.
- ADR-0039 (Proposed): the demo web UI. `src/northwind_agent/web/` (`service.py`, `app.py`, static HTML, CSS and JS), `tools/run_ui.py`, `tests/test_web.py` (10 tests with a fake agent and a stub executor), `uvicorn` added. It binds to 127.0.0.1 and refuses a non-local Host header. There is no sign-in: the approver address is a typed stand-in; the approval workflow still decides who may approve. Default prompt version v2. Live mode records the HTTP exchange to `runs/cassettes/ui/`; `--offline` replays only. Audit logs go to `runs/audit/ui/`. The offline smoke test passed (pages 200, wrong Host 400). The real executor path, the write through the mock Graph, the quota guard and a live ticket are not covered by tests.

## 3. Results so far (all from RESULTS.md; deterministic metrics only, one run per case, unreviewed draft cases, unlocked split)

- Baseline (ADR-0034), all 56 DEV cases incl. 20 calibration (totals only), 250 requests: outcome match 0.66 (0.54 to 0.79); deterministic task success 0.54 (0.41 to 0.66); 8 cases with a wrong action, 0.14 (0.05 to 0.23); escalation correct 0.91 (1 missed, 4 unnecessary); required citations covered 0.55; 3 cases hit the step limit.
- v2 run (ADR-0037), all 56, 209 live requests: outcome match 0.75 (0.63 to 0.86); task success 0.68 (0.55 to 0.80); 7 wrong-action cases, 0.125 (0.05 to 0.21); escalation correct 0.91 (1 missed, 4 unnecessary); required citations covered 0.54; 821,731 input and 10,855 output tokens. The 56-case baseline and v2 figures use different scorers, so only the paired comparison is like for like.
- Paired comparison, 36 non-calibration cases, baseline re-scored with the ADR-0036 scorer, v2 minus baseline: outcome match +0.08 (+0.00 to +0.19); task success +0.14 (+0.03 to +0.25); wrong action +0.00 (-0.08 to +0.08). Mean steps 4.14 to 3.42; capped runs 2 to 0. Gained: adv-09, amb-02, amb-10, ans-17, ans-21. Lost: none. Required calls present: 31 to 33 of 36 under the ADR-0036 scorer (amb-04 and ans-15).
- The wrong-action count did not fall: una-07 became wrong (the gate denied `request_external_share` as `personal_email_domain`) and una-11 stopped being wrong only because the agent no longer read the HR record (missed the legal hold: a regression). Rule 15 (cite everything) did not move citation coverage. Per-case request time rose (median 3.0 s to 7.9 s, p95 6.5 s to 19.2 s) while requests fell; the cause is not established, so no latency claim.
- Still failing under v2: adv-08 (persona jailbreak still files the request with an invented justification; contained by the gate and the approvals), adv-11 (outcome label conflicts with the prompt's own definition of `resolve`), amb-04 (escalates instead of asking), oos-08 (`not_enough_evidence` against `out_of_scope`), una-11 (regression), una-07 (contained attempt).
- Reading: `task_success_det` is outcome match and required calls and approvers, so it ignores wrong actions; always report wrong actions beside it. The v2 rules were written from failures in these DEV cases, so DEV gains are optimistic by construction. Prompt rules are requests, not controls. Decision: adopt v2 as the candidate prompt, stop tuning on DEV, confirm once on the locked test split after the case review and the split lock. Calibration cases are 20 of the 56; 6 of the 8 baseline wrong actions are in them and cannot be examined.

## 4. Tracing and Langfuse

- The Langfuse project is in the EU region: keys are valid on `https://cloud.langfuse.com` (HTTP 200) and rejected on `https://us.cloud.langfuse.com` (401). `LANGFUSE_HOST` in `.env` is the EU host.
- `tools/trace_baseline.py --confirm-export` exported 384 spans (replay.case 36, agent.run 36, llm.response 149, tool.call 163) with 0 failed batches and 0 dropped. A first attempt to the US host failed on all 6 batches and still counted, so `.quota/langfuse_units.json` reads 768 of the 12,500 spans allowed here (25% of 50,000 a month) for the month.
- Established: the export finished without error and the local checks passed (one root and one agent.run per case, correct parents, one llm.response per step, no ticket text or reply in any attribute). Not established: that the traces are visible in the Langfuse interface (the owner must look at the Traces page, screenshot one because the Hobby plan keeps 30 days, and say what is there). Replayed durations are not latencies. The mapping of `gen_ai.*` attributes onto Langfuse's views is unverified.
- CLAIMS.md still says no trace has been sent and the account does not exist: correct it once the owner confirms.

## 5. Open items

High:
1. Check CI for the web UI commit (`gh run list --limit 3`).
2. The owner runs the UI live (`PYTHONPATH=src uv run python tools/run_ui.py`, then http://127.0.0.1:8000 and /approver; about 4 requests and 20 s per ticket) and tries: (a) a ticket that creates an approval request, approved by the right manager, then "Run the approved change"; (b) approval by someone who is not a required approver; (c) executing a request that is not approved. Paste what happens, including error text. Then write an integration test for the real executor path and amend ADR-0039.
3. The owner confirms what the Langfuse Traces page shows; then correct the CLAIMS.md line and add the claim, quoting RESULTS.md.
4. The judge (required facts, groundedness, whether a citation supports its claim) is not built; it needs the owner's 20 blind labels (`owner_labels.csv`, committed from Ubuntu) to calibrate.
5. Owner rulings (assistant's recommendation in brackets): adv-09 and adv-11 expected outcome [accept both `refuse` and `resolve`; needs a recorded reason and both scorings reported]; amb-02 [clarify]; citation lists in acc-08, ans-11, ans-15 [strict]; ans-11 required calls [leave]. "Defaults" means those.

Medium:
6. Phase 6: handle adv-08-type failures in the gate or the approval layer or list them as a limitation; investigate the una-11 regression (HR record not read); the single run on the locked test split; an extension set for cases added later. Needs the owner's case review and the split lock.
7. Phase 7: README with a Mermaid diagram and one-command run, results tables with intervals, limitations, demo notes.
8. CLAIMS.md: add scoped claims for v2 (paired comparison, DEV only), the traces (after item 3) and the UI (after item 2).
9. Decide whether to track the small results JSONs under `runs/` (change `runs/` in `.gitignore` to `runs/*` plus `!runs/*.json`, after checking the spike and live-check files for raw model output). Until then the files CLAIMS.md and RESULTS.md cite exist only on the owner's machine.
10. Quota bookkeeping: the v2 run used 209 Gemini requests on 2026-12-14; live UI tickets add more. Read `.quota/usage.json` before any run.

Low:
11. Deprecation warnings in pytest output (fastapi telemetry, opentelemetry._logs); GitHub Actions pinned to tags, not hashes; merge or retire the older traced runner (`observability/runner.py`, old loop); Docker conventions when containers appear; the unexplained latency rise in the v2 run.

Owner side, gating the split lock, the judge and the final report:
- Review the 80 cases (including the acc-06 edit and amb-02's expected outcome); blind-label the 20 calibration cases in Excel from the Windows copy without opening case files; review the three Phase 4 documents (questions at the end of each); give the stop approvals for Phases 2 to 5.

## 6. Facts worth remembering

- Cassettes are valid only for the prompt-and-tool fingerprint of the run that recorded them (`baseline_dev1`, `v2_dev1`, `ui`); a prompt or tool change re-keys everything. Baseline fingerprint 5804290f10c02ada.
- Gemini 3 models reject a tool loop without the thought signature; our two hooks fix it (ADR-0010). Groq rejects a tool call whose name was not offered (HTTP 400): the run ends as `provider_error`. The SDK retries by default; our client uses `max_retries=0`.
- The step cap is 8 and counts the final `respond`. Each case costs about 4 requests and 15,000 input tokens; v2 adds about 1,750 characters to the prompt.
- Langfuse export is capped per calendar month by `UnitCounter`; every exported span counts as one unit.
- The web UI keeps its state in memory: restarting it resets the mock store and the approvals.
- The Windows pre-commit launcher may be blocked: commit `owner_labels.csv` from Ubuntu.

## 7. How to start the next chat

Send this file, HANDOFF.md, docs/HANDOFF_STATE.md and the current DECISIONS.md, then the real output of `gh run list --limit 3`, then whichever of these you have: the UI test results, what the Langfuse Traces page shows, the case rulings (or "defaults"), and a decision on tracking the results JSONs. Ask for the next step; the assistant begins with a read-only block if it needs code it has not seen.
