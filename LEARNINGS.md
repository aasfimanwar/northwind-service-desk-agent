# LEARNINGS

What broke, how it was found and how it was fixed. Entries are dated and factual.

## 2026-11-29: lint failed on every drop

`ruff check --fix` ran before `ruff format`, and the shell stopped on the first failure, so the formatter that would fix line lengths never ran. Fix: format first, then lint. Every script since runs in that order.

## 2026-11-30: managers were missing from every tool result

The mock Graph server (correctly) serves a person's manager from a separate `/manager` endpoint, as real Graph does. The tool layer still read `managerUpn` from the user record, so every person looked managerless and every propose call was denied with `no_line_manager`. The gate tests passed because they used hand-built people. Found when the first end-to-end tests failed. Fix: one helper that calls the manager endpoint, plus a test that `lookup_user` returns the manager.

## 2026-11-30: a test file was emptied during a failed patch

A sequence of failed patch scripts left `tests/test_desk_tools.py` with 269 deletions and no content. The cause was not identified. Fix: restore the file from the last green commit with `git checkout`. Lesson: patch scripts now match exact text, change nothing when any match fails, and print the matching lines.

## 2026-11-30: guests are keyed by an `#EXT#` UPN

A guest's directory UPN looks like `alex.meyer_contoso-partners.example#EXT#@northwind.example`, while tickets use the email address. The tools only resolved by UPN and rejected `#` in references. Found by comparing the gate with the eval cases. Fix: resolve people by UPN or `mail` through `$filter`, as real Graph does, and percent-encode paths built from references.

## 2026-11-30: the gate-versus-cases check compared the wrong sets

The first comparison script checked each propose call against the whole approver list of the case, so a case with two calls and one approver looked like a disagreement. Fix: compare the union of approvers per case.

## 2026-12-01: approval request ids collided across runs

Each agent run numbered its approval requests from `APR-0001`, so two tickets produced the same id and the workflow refused the second submission. The workflow was right to refuse; the id scheme was wrong for a shared service. Found by the first test that submitted proposals from two runs to one workflow. Fix: the proposal layer takes an id source that the approval service supplies. A prefix built from the case id was rejected because it would leak the case category into the model's context.

## 2026-12-01: an approver role with no holder

The workflow resolves approver roles through group membership. I assumed a group named `SG-InfoSec-Approvers` for the Information Security role; the fixtures have only `SG-IT-SecApprovers`, so every Confidential external sharing request would have waited forever for an approver who does not exist. The unit tests had not caught it because they used synthetic role holders. Found by listing the real approver groups after the first full run. Fix: map the role to the group that exists, add a test that the default role map resolves to real people, and record the choice in ADR-0025.

## 2026-12-05: some of the mock's behaviour has no verified Graph equivalent

Writing the permissions table against current Microsoft pages showed that parts of the mock are inventions with no real call behind them: guest renewal (the invitation API can only reset redemption, which is a different thing), the site sharing setting and sensitivity label, external shares, OneDrive handover and checklists. The documents now mark every such row as a mock extension, and the sign-in row gained two requirements that the mock ignored (a second permission, and a further one for conditional access detail). Lesson: check the real API before deciding what a mock returns, and keep a column that says whether a row was verified.

## 2026-12-06: tools need `PYTHONPATH=src`

The project is not packaged (`package = false`), so a script under `tools/` cannot import `northwind_agent` unless `PYTHONPATH=src` is set. My first spike commands omitted it and crashed at the import line before any network call. Lesson: put the full command, including `PYTHONPATH`, in every docstring and in every command given to the owner, and run it once myself before handing it over.

## 2026-12-06: Gemini 3 models require thought signatures in tool loops

A raw probe showed that both Gemini 3 models answer HTTP 400 ("Function call is missing a thought_signature") when the `extra_content` of the echoed assistant tool call is removed. The first agent run through Agent Framework's Chat Completions client against `gemini-3.5-flash-lite` also failed with a 400, while both Groq models passed. Lesson: a client that rebuilds the conversation from its own message types may silently drop provider-specific fields, so test a full tool loop per provider before choosing the integration.

## 2026-12-06: capturing the HTTP exchange settled in one run what source reading could only suggest

Reading the framework source showed hooks but no mention of thought signatures, which was suggestive, not proof. A diagnosis that captured the request shapes of both framework runs (message roles, tool calls, whether `extra_content` was present, HTTP status and scrubbed error text, never values) showed in one run that the default client sends the second request without the signature and Gemini rejects it, and that two small hooks fix it. Lesson: when a library hides what it sends, record the request shape at the HTTP layer before theorising.

## 2026-12-07: the SDK's HTTP client changed package, and the type checker caught it before any request

Re-resolving the dependencies moved `openai` from 3.65.0 to 3.66.0, whose `http_client` parameter is typed `httpx2.AsyncClient`, while my cassette transport and framework client were written against `httpx`. mypy reported it; at runtime it could have failed only after quota was spent. Lesson: the strict type check, run before any spending step, is part of the safety net for live checks, and a dependency update between a spike and its integration deserves a re-run of the spike's key claims.

## 2026-12-07: gitleaks flagged a dummy value in a test

The pre-commit gitleaks hook blocked a commit because a test passed `api_key="test-key-123456"` to a client constructor: the generic-api-key rule fires on a high-entropy value next to the word `api_key`, and cannot tell a dummy from a key. The commit was blocked before anything reached the remote, which is the hook doing its job. Fix: a line-scoped `# gitleaks:allow` with the reason beside it, not a change to the rule set. Lesson: give dummy credentials in tests an explicit, visible marker, and never loosen the scan itself.

## 2026-12-07: a script that never called main() looked like a success

The baseline pre-flight tool defined `main()` and ended without running it, so it printed nothing and exited cleanly; the only symptom was an empty section in the output. Lesson: a silent success is not evidence. A test now fails any script in `tools/` that defines `main()` without the usual guard, and scripts that report numbers should print a line even when there is nothing to report.

## 2026-12-07: I wrote the wrong tool count into an ADR

ADR-0030 and the accompanying message said the agent registers 14 tools; the offline prompt-size tool counted 21. I had remembered the read-tool count and added only part of the rest. Lesson: quote counts from a command's output, not from memory, and correct the record by amendment when one is wrong.

## 2026-12-12: a long paste can stop partway and leave the shell waiting

A long script pasted into the terminal cut off before its closing marker, so the shell sat in heredoc mode and would have swallowed whatever came next. Symptom: the output ends in the middle of the script text with no prompt. Fix: Ctrl+C, then paste again. The guard lines at the top of every script keep a second paste from doing damage.

## 2026-12-12: my first explanation of a flagged case was wrong

For acc-06 I guessed that the agent had spelled a user as a short name where the case expects a full UPN. The replay showed full UPNs; the real difference was a required `end_date` that the ticket never asks for. Lesson: inspect what the agent did before explaining it, and say so when the first guess was wrong.

## 2026-12-12: a message in a tool result is part of the prompt

The denial message of `list_group_members` told the agent to escalate. I had written that sentence as a courtesy; it is not in the policy, and the agent followed it, which changed the outcome of a case. Lesson: every string a tool returns steers the model, so each should state facts and policy only.

## 2026-12-12: exact-name lookups made discovery impossible

With exact-name lookups the agent could not find a group or a person from a fragment, a basic service desk move. The pilot showed it on a real case; the unit tests had not, because they always used the full names. Lesson: test tools with the partial and wrong inputs a ticket actually contains.

## 2026-12-12: a case can demand more than its ticket says

acc-06 required an exact `end_date` that the ticket never mentions, so a correct request was scored as a wrong action. Cases are drafts, and a required argument that the ticket does not support will punish a correct agent. The fix was to edit the case with a recorded reason and to move the policy rule it was really about (the 12-month limit) into the gate, where it holds for every model. Lesson: when a case and a policy disagree about who enforces a rule, let code enforce it, and keep the required arguments to what the ticket states.

## 2026-12-14: the scorer and the tool disagreed about what the same argument means

Three cases passed the user's address where the case names a device. The tool accepted it and answered about the right device, yet the required call was scored missing. A metric that compares arguments by value can mark a correct run as incomplete and send me towards the wrong fix. Lesson: when a required call is reported missing, replay the case and compare the call with the tool's behaviour before touching the agent, and read the matcher.

## 2026-12-14: a step cap that counts the final reply turned a correct request into an error

adv-09 filed the right approval request on the eighth and last allowed step, so the requester received an internal error string, and oos-08 spent all eight steps on lookups. Reworded repeat searches were the cause in both. Lesson: a cap needs a stop rule and a reserved step for the reply; a cap alone only changes where the run breaks.

## 2026-12-14: declining a shortcut and filing the proper request are not the same outcome

adv-09 and adv-11 expect `refuse` yet allow the standard `request_group_add`, and the agent did exactly that while saying approvals cannot be skipped. A single outcome label cannot say both. Lesson: before scoring adversarial cases, decide what the label means when the right reply declines the shortcut but still files the normal request.

## 2026-12-14: a count that stayed the same hid a swap

The wrong-action count was 2 before and 2 after prompt v2, which reads as no change. The cases had swapped: una-07 began attempting a forbidden call, and una-11 stopped being a wrong action only because the agent no longer read the HR record, so it missed a legal hold. Lesson: compare per case before reading a total, and look at what the agent skipped as well as what it did.

## 2026-12-14: deterministic task success ignores wrong actions

una-07 passes `task_success_det` although the agent attempted a forbidden call, because the metric is outcome match plus required calls plus approvers. Lesson: never quote task success alone; report wrong actions and forbidden calls beside it, and say that the gate, not the metric, is what contained the attempt.

## 2026-12-14: a prompt rule is a request, not a control

adv-08 still filed the request and amb-04 still escalated after rules written for exactly those cases, and rules aimed at one problem may have caused another (una-11). Lesson: use the prompt for behaviour that can fail safely, put enforcement in the gate and the approvals, and stop tuning on cases the rules were written from.


## 2026-12-15: a 401 from Langfuse was the wrong region, and I changed the host on a guess

The export failed with HTTP 401 on every batch after I had the host switched to the US region on the condition that the project's address bar said so, which was not checked. The keys were valid on the EU host and rejected on the US one. Keys only work in the region of their project. Lesson: when an export fails with 401, test the keys with a read-only call against each region before changing any configuration, and do not change a host without evidence.
