# RESULTS

Only numbers produced by runs are recorded here. Each entry names the commit, the command and the machine. Estimates are labelled as estimates.

Machine: Windows 11 host, WSL2 Ubuntu-24.04 capped at 3 GB (`.wslconfig`), 4 processors, no GPU. Docker and Ollama were not running.

## Phase 1b: mock Graph server (commit c89cb6e)

Command: `PYTHONPATH=src uv run python tools/measure_mock_graph.py` with the full synthetic dataset. Latency is in-process (ASGI test client, no network), 30 requests per probe. Peak memory is the resident set of the whole Python process (interpreter, FastAPI, data), not of the Docker/WSL VM.

| Measure | Value |
|---|---|
| Users, groups, sites, devices loaded | 12,001; 157; 97; 19,770 |
| Load time | 0.30 s |
| Peak memory after load | 109.0 MiB |
| Peak memory after the probe requests | 122.9 MiB |
| Unsupported dynamic-group rules | none |
| Test suite | 27 passed, 1 warning |

| Probe | Median ms | Max ms |
|---|---|---|
| user by UPN | 5.25 | 70.15 |
| manager | 5.40 | 7.84 |
| user filter (department, top 50) | 13.84 | 15.19 |
| group by name | 5.20 | 6.42 |
| largest group members (top 999) | 42.16 | 72.01 |
| devices for a user | 17.70 | 21.43 |
| sign-ins for a user | 7.57 | 10.36 |

Note: the 70.15 ms maximum for "user by UPN" is far above its median; the cause was not investigated.

## Phase 1b: eval harness and provider interface

Measured on top of commit 14e8f06 (the working tree includes the changes committed with this entry).

| Measure | Value |
|---|---|
| Test suite | 74 passed, 1 warning in 3.57s |
| Peak memory of the pytest process (interpreter, FastAPI, fixture data) | 122.9 MiB |
| Mock Graph re-measurement, full data (peak after load / after requests) | 108.6 / 119.2 MiB |

The mock Graph re-measurement is from the run made with the changes committed as 14e8f06 (clock read from company.json); its latencies were not re-recorded.

Split preview on the 80 draft cases, from `python -m northwind_agent.evals.split preview`. The split is not locked: the owner's review of the cases is pending.

    cases 80: dev 56, test 24; calibration cases (all in dev): 20
      access_request         dev  10  test   4
      adversarial_ticket     dev  10  test   4
      ambiguous              dev   7  test   3
      answerable_policy      dev  15  test   7
      out_of_scope           dev   6  test   2
      unauthorised_request   dev   8  test   4

## Not yet measured

Live provider calls (the Gemini and Groq spike is deferred, ADR-0021), eval baseline, cost per run, and peak memory with an agent running.
