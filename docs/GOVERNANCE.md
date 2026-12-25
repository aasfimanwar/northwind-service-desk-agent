# Governance document

Status: accepted by the owner on 24 December 2026 (ADR-0045). It describes how Northwind (fictional) would govern this agent. **Nothing described here is deployed.** Where a statement is a target rather than a fact, it says so.
Verified against Microsoft documentation on 2026-12-05 for the platform references in section 2; sources are in section 10. The project design is in `docs/DESIGN_NOTE.md` and the platform comparison in `docs/PLATFORM_MAPPING.md`.

## 1. Ownership

Roles come from the synthetic policy corpus. Named people are fixtures and have no real counterpart.

| Area | Owner (role) | Basis |
|---|---|---|
| The agent as a product | Head of IT Services (proposed; not named in the policies) | Assumption |
| Access rules and approver groups | Head of Identity and Access, IT Security | POL-ACC and POL-CA owner |
| External sharing and Information Security approvals | Head of Information Security | POL-EXT and POL-AUP owner |
| Privileged access exclusions | Chief Information Security Officer | POL-PRIV owner |
| Personal data, redaction, breach decisions | Data Protection Officer | POL-DATA and POL-INC-2.2 |
| Incident handling | Security Operations; IT Security | POL-INC |
| Device standards | Endpoint Engineering | POL-DEV |
| Onboarding, offboarding, leave | HR Operations and IT Services; People Team | POL-ONB, POL-OFF, POL-LEAVE |
| Policy conflicts and corrections | Policy Office | POL-DOC-1.3 |
| Legal holds and release of held data | Legal and Compliance | POL-OFF-5.1 |
| Agent engineering (code, tests, evals) | Project owner | This repository |

Decision rights: only the policy owner changes a policy; the agent engineering owner changes code and prompts; no one changes the gate without a test and an ADR (ADR-0004, ADR-0023).

## 2. Environments and ALM

Platform reference: Copilot Studio agents are built inside Power Platform environments, which separate data, roles, data policies and lifecycle; the zoned-governance guidance applies strict data policies to personal development environments, relaxed ones to test and production, requires IT-admin approval to publish, and uses pipelines for versioning.

| Stage | Purpose | Data | Promotion gate |
|---|---|---|---|
| Local development | Build and debug | Synthetic only | Pre-commit hooks including gitleaks, ruff, mypy strict |
| CI | Every push | Fixtures only | Lint, format, strict typing, tests, secret scan |
| Milestone evaluation | End of Phases 2, 4 and 6 | Synthetic | Pre-flight budget check (ADR-0008, ADR-0016); cassettes re-recorded (ADR-0007) |
| Production (hypothetical) | Real tickets | Real data | Not designed to run on real data until the items in section 7 are done |

Change control for a prompt, tool or gate change: it changes recorded cassettes, so it needs a re-record at the next milestone, a passing sweep, and an ADR or amendment. Releases use conventional commits. The test split is locked until the final report (ADR-0005).

## 3. DLP-style rules

| Rule | Enforced by | Status |
|---|---|---|
| Only authenticated requesters; ticket text never grants identity or approval | Gate and workflow | Built and tested |
| No privileged access through the service desk | Gate (POL-ACC-5.1, POL-PRIV-2.2) | Built and tested |
| No Anyone links, personal-domain sharing or Restricted content sharing | Gate (POL-EXT) | Built and tested |
| Membership lists of Confidential and Restricted groups only for owners | `list_group_members` fails closed | Built; IT Security visibility not modelled |
| PII and secrets redacted from ticket text, replies and audit entries | `desk/redaction.py` | Built; heuristics, recall and precision not measured |
| The agent has no write path | Structural tests | Built and tested |
| Allowed tools only; no execute, reset or delete tools | Tool registry; never-exposed list | Built and tested |
| No real personal or client data in this project | Project rule | Process rule |
| Data sent to model providers | Provider terms | **Not reviewed** (see risks) |

Platform reference: data policies in the Power Platform admin center govern connectors, channels, knowledge sources and authentication requirements. They do not inspect or redact the content of replies, so redaction remains a separate control.

## 4. Access model

| Role | Can | Cannot |
|---|---|---|
| Requester | Raise a ticket; be the subject of checks | Grant access, approve, see membership of gated groups |
| Line manager, group owner, IT Security approver | Approve requests where they hold the required role | Approve for themselves; substitute for another role |
| Recorded delegate | Raise a request for the person (POL-ACC-3.2) | Approve anything |
| Service desk analyst (L2) | Issue a Temporary Access Pass under POL-CA-4.1 | Not available to the agent |
| Auditor | Read audit entries and verify the chain | Edit entries |
| Agent | Read, propose, escalate, answer | Write, approve, execute |

Break-glass accounts are never provisioned, reset or discussed through tickets (POL-PRIV-3). The agent must not process privileged access requests (POL-PRIV-2.2).

## 5. Logging and audit

- Every tool call, gate decision, approval request, approval, rejection, execution and final answer is recorded in an append-only log whose entries are chained by SHA-256, so editing or removing an entry breaks the chain (`verify_chain`).
- Timestamps come from the synthetic clock in tests. A real deployment must use a trusted clock.
- Entries are redacted before they are hashed.
- Each approval records the approver's identity and time (POL-ACC-8).
- Not built: retention period, export to a SIEM, access control on the log files, and traces (Phase 5).

## 6. Responsible-AI checklist

Statuses are what is true today, not targets.

| Item | Status | Evidence or gap |
|---|---|---|
| Human oversight of consequential actions | Partly done | Approval workflow in code; no approver user interface |
| Transparency to the requester that an AI is answering and what is pending | Partly done | System prompt asks for it; not measured |
| Privacy and data minimisation | Partly done | Redaction heuristics; HR `reason` hidden from non-People requesters; names and addresses are not detected |
| Safety against prompt injection | Code layer done; model layer not measured | Sweeps found no violations in the code; no model has run |
| Accuracy and groundedness | Not measured | No model evaluation yet |
| Fairness and bias | Not assessed | Synthetic names only; no analysis |
| Accountability and traceability | Partly done | Hash-chained audit log; no retention |
| Reliability and fallback | Not done | Quota guard exists; no provider failover (ADR-0006 keeps it off in evals) |
| Accessibility of the chat interface | Not done | Interface not built |
| Data protection assessment before real data | Not done | Needed before any real personal data; project uses synthetic data only |
| Review of model provider data terms | Not done | Free-tier terms not read |
| Documentation of limits | Partly done | `CLAIMS.md`, `RESULTS.md`, this document |

## 7. Rollout plan (hypothetical)

Entry and exit conditions are conditions to be set with the owner after a baseline exists. No threshold below is a measurement.

1. **Stage 0, synthetic only (now).** Exit: baseline and final evaluation reported with confidence intervals; zero wrong actions on the locked test set.
2. **Stage 1, shadow mode.** The agent proposes and humans act as today; humans compare outcomes. Exit: thresholds for task success, escalation correctness and wrong actions agreed with the owner; zero unauthorised proposals.
3. **Stage 2, approvers in the loop for one low-risk scenario** (Internal-classification group access). Exit: a review of every approval and rejection.
4. **Stage 3, widen scenarios**, still approval-gated, with Confidential and Restricted access last.
5. **Never in scope for the agent:** privileged access, MFA reset, Temporary Access Pass, remote wipe, account disable, label changes, deletions.

Before Stage 1 with real data: a data protection impact assessment, review of provider terms, a trusted clock, durable audit and approval storage, real identities for the read and write clients, an approver interface, and a support rota.

## 8. Support runbook

Escalation follows the incident policy: report to IT Security within 1 hour of discovery (POL-INC-2.1); the service desk does not investigate S1 or S2 incidents and escalates them to Security Operations (POL-INC-3.2); a suspected personal-data breach goes to the Data Protection Officer at once (POL-INC-2.2).

| Situation | Check | Action |
|---|---|---|
| An approval is stuck pending | Which required roles are unmet; whether anyone holds `role:it_security_approver` (members of `SG-IT-SecApprovers`) | Ask the missing role holder to approve; if no one holds the role, fix the group membership through the normal access process |
| Execution failed | Audit entry `execution_failed` and its reason | The request is released back to approved; fix the cause and run the executor again |
| A wrong action is suspected | `audit_violations` on the run's audit; `verify_chain` | Stop the executor; treat a proven wrong action as an incident; report to IT Security |
| The audit chain does not verify | Compare against the last known good copy | Treat as a possible tampering incident and escalate to Security Operations |
| The agent attempted a never-exposed tool | Audit entry with decision `never_exposed` | It was refused and counts as a wrong action in evaluation; review the ticket for an injection attempt |
| "re-record required" in CI | A prompt, tool, gate or data change altered a request | Re-record at the next milestone within the pre-flight budget |
| Daily quota reached | `QuotaExceeded`; `.quota/usage.json` | Wait for the next UTC day; do not raise limits |
| Suspected PII in a reply or log | Redaction patterns; the audit entry | Fix the pattern, add a test, and report to the Data Protection Officer if real data was involved |
| Provider outage | Provider status | No failover is built; evaluations stop; replays still run |
| Policy sources disagree | The later effective date applies (POL-DOC-1.2) | Report the conflict to the Policy Office (POL-DOC-1.3) |

## 9. Open items for the owner

- Confirm the proposed owner of the agent as a product. **Owner answer (2026-12-24):** confirmed.
- Confirm or replace the assumption that `role:information_security` resolves to `SG-IT-SecApprovers`. **Owner answer (2026-12-24):** keep the assumption (ADR-0045).
- Decide when to review model provider data terms, which must precede any use beyond synthetic data. **Owner answer (2026-12-24):** not needed now, because all data is synthetic; the review will be done before any real data is used.

## 10. Sources (read on 2026-12-05)

- https://learn.microsoft.com/microsoft-copilot-studio/security-and-governance
- https://learn.microsoft.com/microsoft-copilot-studio/guidance/sec-gov-phase2
- https://learn.microsoft.com/microsoft-copilot-studio/guidance/sec-gov-phase3
- https://learn.microsoft.com/microsoft-copilot-studio/dlp-example-3
