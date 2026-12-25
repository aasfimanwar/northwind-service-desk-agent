# Platform mapping: this project against Copilot Studio, Foundry and Agent Framework

Status: accepted by the owner on 24 December 2026 (ADR-0045).
Verified against Microsoft documentation on 2026-12-05. Sources are in section 6. Product pages change often, and some features below were marked preview on the pages I read.

## 1. What was built

Path B (ADR-0001): a local Python agent with plain typed tools, a deterministic policy gate, an approval workflow with a separate executor, a mock Microsoft Graph server and its own evaluation harness. **No Copilot Studio agent, no Power Automate flow, no Foundry agent and no real Microsoft 365 tenant was used.**

The agent now runs on Microsoft Agent Framework (`agent/framework_agent.py`, ADR-0010, ADR-0030): its Chat Completions client drives Gemini and Groq models through their OpenAI-compatible endpoints, with a function middleware that executes tools through the project's gate and audit layer and a custom message hook that carries Gemini thought signatures. It was exercised by a live check of one synthetic ticket on three models (n=1; results in `RESULTS.md`). The original loop (`agent/loop.py`) is kept as a reference implementation. No evaluation baseline has run yet.

## 2. Mapping

| Component here | Closest Copilot Studio feature | Closest Foundry or Agent Framework feature | What I built | What I did not build |
|---|---|---|---|---|
| Agent loop and tools | An agent with tools | `Agent` with function tools and MCP clients (Agent Framework); prompt-based or hosted agents (Foundry Agent Service) | Agent Framework client with a function middleware and a response parser (`agent/framework_agent.py`); the original loop is kept as a reference | An MCP server; Foundry hosting; any Copilot Studio agent |
| Approval step | Advanced approvals in agent flows (multi-stage, conditional), through the Human in the loop connector; preview on the pages read | Agent Framework workflows with request and response patterns for human-in-the-loop | `desk/workflow.py`: role-based validity, no self-approval, audited decisions | Teams or Outlook approvals, Power Automate, durable storage |
| Policy grounding | Knowledge sources | Foundry knowledge connections such as SharePoint | SQLite FTS5 BM25 over 13 synthetic documents with section citations and a no-evidence signal | SharePoint knowledge source, embeddings, reranking |
| Guardrails | Data policies govern connectors, channels, knowledge sources and whether authentication is required; they do not redact content | Guardrails and policy enforcement named on the Foundry page | Deterministic gate, regex PII redaction, injection-aware system prompt | A platform guardrail service, Purview, a content-safety classifier, any model-level injection result |
| Audit | Platform and Purview audit logging | Tracing in Foundry | Hash-chained, redacted audit log (`desk/audit.py`) | SIEM export, retention policy |
| Identity | Entra user authentication for agents; Entra group-based access to environments | Entra Agent ID for agents | A structural split between a read client and a write client | Real app registrations, consent, Agent ID |
| Environments and ALM | Power Platform environments, managed environments, pipelines, admin approval to publish | Foundry projects (not verified) | Git, CI, ADRs, cassettes re-recorded at milestones | Environments, pipelines |
| Evaluation | Platform test sets (Path A only, per the brief) | Built-in evaluators in Foundry | 80-case suite, deterministic metrics, seeded bootstrap | Any platform evaluation. Path A was not taken, so there are no platform test-set results to report. |
| Observability | Application Insights connector (which a data policy can block) | OpenTelemetry in Agent Framework; Foundry tracing | Planned for Phase 5 (Langfuse) | Everything |
| Hosting and channels | Channels such as Teams and Microsoft 365 Copilot | Hosted agents; publish to Teams and Microsoft 365 Copilot | Local FastAPI app and one HTML page are planned | Hosting, channels |
| Directory data | Dataverse and connectors | n/a | Synthetic JSON fixtures behind a mock Graph server | A real tenant |

## 3. Explicitly not built

- A Copilot Studio agent, agent flows or Power Automate approval flows.
- A Foundry agent, hosted agent or Foundry-called tool.
- Entra app registrations, consent, Conditional Access policies or Entra Agent ID.
- Intune, Purview, Defender or any real Microsoft 365 service.
- Teams, Outlook or Microsoft 365 Copilot channels.
- Power Platform environments, data policies or pipelines.

## 4. Wording that is truthful today

Allowed now:
- "Built an approval-gated IT and HR service desk agent in Python with a deterministic policy gate, a mock Microsoft Graph server, an audit log and an evaluation harness."
- "Mapped the design to Copilot Studio, Foundry and Agent Framework features and documented what was not built."
- "Built the agent on Microsoft Agent Framework (function tools and middleware, a custom message hook for Gemini thought signatures) and exercised it live on Gemini and Groq models."

Not allowed yet:
- Anything beyond "the agent runs on Microsoft Agent Framework": performance, reliability or injection resistance, which need the evaluation.
- Anything that names Copilot Studio or Foundry as a tool used.
- Any statement about model behaviour.

## 5. Facts from the documentation that shaped this mapping

- Copilot Studio agents live inside Power Platform environments, which are the boundary for data, security roles, data policies and lifecycle separation. Data policies can block unauthenticated use, channels, knowledge sources, connectors and skills.
- The zoned-governance guidance uses strict policies in personal development environments and relaxed ones in test and production, with approval to publish and pipelines for versioning.
- Advanced approvals are multi-stage and conditional, run in agent flows, and approvers can respond in Teams, Outlook or the Power Automate portal. The pages I read called the feature preview.
- Foundry Agent Service is a managed platform with hosted agents that can run Agent Framework code, with Entra Agent ID, private networking, tracing and guardrails named as features.
- Agent Framework offers agents, workflows, middleware and MCP clients, and lists Foundry, Anthropic, Azure OpenAI, OpenAI and Ollama among its model providers. Gemini and Groq were not in the list I retrieved.

## 6. Sources (read on 2026-12-05)

- https://learn.microsoft.com/microsoft-copilot-studio/security-and-governance
- https://learn.microsoft.com/microsoft-copilot-studio/guidance/sec-gov-phase2
- https://learn.microsoft.com/microsoft-copilot-studio/guidance/sec-gov-phase3
- https://learn.microsoft.com/microsoft-copilot-studio/dlp-example-3
- https://learn.microsoft.com/microsoft-copilot-studio/flows-advanced-approvals
- https://learn.microsoft.com/connectors/advancedapprovals/
- https://azure.microsoft.com/products/ai-agent-service/
- https://learn.microsoft.com/azure/ai-foundry/agents/overview
- https://learn.microsoft.com/agent-framework/overview/
