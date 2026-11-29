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

## Not yet measured

Eval baseline, provider spike, cost per run, and phase-level peak memory with an agent running.
