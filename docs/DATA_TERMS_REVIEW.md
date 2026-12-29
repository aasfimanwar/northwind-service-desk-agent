# Data terms review

Reviewed 29 December 2026 for this project's use. It is an engineering record, not legal advice; read the current terms before relying on it.

## What leaves the machine

| Recipient | Data sent | When |
|---|---|---|
| Google Gemini API (unpaid) | System prompt, tool definitions, ticket text and tool results (synthetic) | Live runs and live UI tickets |
| Groq | Synthetic test prompts | Early spike and live checks |
| Langfuse Cloud (EU) | Span names, counts, decision codes and token totals; no ticket text or replies | Explicit export only |
| GitHub | Source, documents, small result files | Every push |

## Findings

- Under the Gemini API Additional Terms (https://ai.google.dev/gemini-api/terms), content sent to unpaid services can be used to improve Google's products and may be read by human reviewers. Personal or confidential data must not be sent.
- The same terms require paid services when an application is made available to users in the UK, the EEA or Switzerland.
- Ticket text and tool results reach the model in full. Redaction applies to the audit log, not to the model request.
- Groq's and GitHub's current terms were not reviewed here.

## Rules this project follows

1. Synthetic data only.
2. No access for outside users while the model is on the unpaid tier.
3. Keys stay outside the repository; secrets are scanned in CI.

## Needed before real data

A paid tier with a data processing agreement; a lawful basis and a data protection impact assessment; redaction before the model call where possible; retention periods for the journal, audit log and recordings; review of every recipient above.
