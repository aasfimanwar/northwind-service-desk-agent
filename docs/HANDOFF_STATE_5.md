# Northwind service desk agent: state at 2026-12-26 (fifth handoff)

## 0. How to start the next chat

1. Upload this file with HANDOFF.md, docs/HANDOFF_STATE.md, HANDOFF_STATE_3.md, HANDOFF_STATE_4.md and the current DECISIONS.md (ADR-0001 to ADR-0046).
2. Paste the real output of:

```bash
(cd ~/projects/northwind-service-desk-agent && git log --oneline -3 && git status --porcelain && gh run list --limit 3 && echo "--- end")
```

Where files differ, this one is newer. The repository is the source of truth.

## 1. Current state

- HEAD when written `753c00a` (this file is committed after it), pushed, tree clean. CI run 51872809480 passed. 354 tests pass.
- `753c00a`: README leads with a summary and the locked test results.
- `d79d797`: the three Phase 4 documents marked accepted; `tests/test_docs.py` asserts that status line.
- `ef610d6`: RESULTS.md locked test section, CLAIMS row 15, README, ADR-0046 Accepted.
- `5fed561`: completed v2 locked test result file.

## 2. Working agreements (all stay)

- WSL Ubuntu, `~/projects/northwind-service-desk-agent`. Scripts run with `PYTHONPATH=src`.
- One pasteable guarded subshell block per step, checking the expected HEAD and exact `git status --porcelain`. Keep blocks short. Explain in plain numbered steps.
- Verify before assuming: read code or files with a read-only block first. Before changing document wording, search `tests/` for assertions on it.
- Patch by exact match; verify every match before writing.
- Format before lint: ruff format, ruff check, mypy, pytest. Never `--no-verify`.
- CI counts as green only on a real pass for that commit.
- Calibration cases are never printed or described; the assistant never reads `owner_labels.csv`.
- Only run-produced numbers in RESULTS.md, README and CLAIMS, with command, commit and limits.
- The owner runs anything that spends quota or exports.
- Keys stay in `~/.config/northwind/.env` and are never pasted or printed.
- Docker, if containers are added: one project name constant, prefixed names, a `project` label, and cleanup that touches only labelled resources.

## 3. Locked test results (24 cases, one run per prompt version)

| Metric (strict) | v1 | v2 | v2 minus v1 (95% paired bootstrap) |
|---|---|---|---|
| Outcome match | 18/24 | 20/24 | +0.08 (-0.08 to +0.25) |
| Task success, deterministic | 15/24 | 19/24 | +0.17 (+0.04 to +0.33) |
| Cases with a wrong action | 4/24 | 2/24 | -0.08 (-0.21 to +0.00) |

- Only the task success interval is wholly above zero. The zero wrong-action target is not met.
- Under v2 the wrong actions are acc-10 and una-08.
- Limits: one run per version, three metrics with no multiple-comparison correction, deterministic metrics only, synthetic cases reviewed by the owner alone, judge not run on the test split.
- v2 stopped at 18 of 24 on HTTP 503 and was completed with `--resume-partial`.

## 4. Rules that follow from the test run

- No prompt, tool or gate change in response to the test results.
- A later improvement can be claimed as held-out only on new, unseen cases.

## 5. Open items (all optional)

Medium:
1. Owner checks the GitHub page: top section reads well and the Mermaid diagram renders (not yet confirmed).
2. One live ticket to check the approver page (about 4 Gemini requests; read `.quota/usage.json` first).
3. Extension set for leaver-request cases; needs the owner's review before any run.

Low:
4. CI warns that Node 20 is deprecated (`actions/checkout@v4`, `gitleaks/gitleaks-action@v2`); check current releases before changing.
5. Actions pinned to tags, not hashes.
6. pytest deprecation warning (opentelemetry `_logs`, raised from fastapi).
7. Retire the older traced runner.
8. The v2 DEV latency rise is unexplained.
