# Free-tier limitations and the path to production

Status at 26 December 2026. "Observed" means it happened or was measured in this project. "Expected" means a known constraint or likely benefit that has not been tested here. Check current provider limits and prices before relying on any of it.

| Limitation | Evidence | Impact | With paid resources (expected) |
|---|---|---|---|
| Daily model request cap (500 requests used as the limit; about 4 per ticket) | Observed | Roughly 125 tickets a day; evaluation runs must be rationed | Higher limits; load testing; repeated evaluation runs |
| One run per case | Observed | Run-to-run variation is unknown | Repeat each case several times and report the spread |
| Small test split (24 cases) | Observed | Wide confidence intervals; two of three differences not established | Larger, independently reviewed case sets (also needs reviewer time, not only money) |
| Provider errors (HTTP 503) | Observed | A test run stopped at 18 of 24 cases and was resumed | A paid tier with a service agreement, retries with backoff, a fallback model |
| Latency not established | Observed | No latency claim; the rise between two runs is unexplained | Controlled live measurement with percentiles and alerting |
| Unpaid Gemini API content is used to improve Google products | Provider terms | No personal or confidential data may be sent | Paid service data terms and a data processing agreement |
| Paid service required to offer an app to users in the UK, EEA or Switzerland | Provider terms | The app must not be offered to users there | Paid service removes this restriction, subject to a data protection review |
| Secondary models have daily token limits | Observed | Groq models could not run the agent over the DEV set | Model comparison on the full case set; independent judge model |
| Judge is from the same model family as the agent; one verdict calibrated | Observed | Groundedness and citation figures are not headline results | Judge from another family; more human labels (needs time as well) |
| Trace allowance and retention (Langfuse Hobby) | Observed | Export is capped; data kept 30 days | Longer retention, live tracing, dashboards and alerts |
| Microsoft 365 E5 developer sandbox limited to qualifying accounts | Provider rules | Real tenant integration may be partial | Licensed test tenant: sign-in logs, device data, SharePoint |
| No hosted, always-on deployment | Design choice so far | No uptime, scaling or recovery evidence | Managed hosting, a managed database, backups, secrets vault |

## Not solved by paying

- Prompt injection cannot be ruled out. It is contained by limiting what the agent can do, and measured with an attack set.
- The cases are synthetic. Real-ticket performance needs real users, consent and a data review.
- Known agent behaviours (dropped end date, the una-11 miss, the adv-08 request) need engineering changes and new test cases.

## No tenant

No Microsoft 365 tenant was bought. The Graph adapter and Entra sign-in are unproven; a licensed test tenant and an integration run would be the first step.
