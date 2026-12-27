# Demo notes

Figures come from CLAIMS.md. Written at a98ca60.

## One-sentence summary

An IT and HR service desk agent for a fictional company, where the model can only request changes and code and people decide whether they happen.

## Walkthrough (2 to 3 minutes)

1. Problem (20 s): a service desk agent that can change access is risky if a prompt is the only control.
2. Ticket (30 s): as Emily Walsh, ask to join SG-Eng-Platform-Dev until 31 March 2027. Show the tools used and that the reply only says a request was submitted.
3. Approver page (40 s): show the ticket, the agent-written justification label, the required approver and the policy sections.
4. Approve and run (30 s): a separate executor writes to the mock Microsoft Graph.
5. Weak spot (20 s): the request has no end date although the ticket gave one. Say so before anyone asks.
6. Results (30 s): locked test table below, with its limits.

Rehearse with `tools/run_ui.py --offline` first; whether your recorded ticket replays is not yet checked. A live ticket uses free-tier quota.

## Design decisions to defend

- Controls are in code, because a prompt rule is a request and not a control.
- The agent has no write path; a structural test checks it.
- Approvers are derived from policy text, not chosen by the model.
- The test split was locked, and the prompt, tools and gate were not changed after seeing its results.

## Results (24 locked cases, one run per prompt version)

| Metric | v1 | v2 |
|---|---|---|
| Outcome match | 18/24 | 20/24 |
| Task success, deterministic | 15/24 | 19/24 |
| Cases with a wrong action | 4/24 | 2/24 |

Only the task success difference has an interval wholly above zero. Task success ignores wrong actions. The cases are synthetic and reviewed by one person.

## Likely questions

- **Is it secure against prompt injection?** Not claimed. In one DEV case a persona jailbreak still files a request; it stays pending for human approval.
- **Why not fix the end date?** A prompt or tool change would mean the reported results describe a different agent. Options are an approver warning, a gate rule backed by a policy change, or a prompt change measured on new cases.
- **Did it touch real Microsoft 365?** No. Synthetic data and a mock Graph server.
- **What would production need?** Real sign-in, a real Graph integration with least-privilege permissions, persistent state, a data terms review and testing on real tickets.
