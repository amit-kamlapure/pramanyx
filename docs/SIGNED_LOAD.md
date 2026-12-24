# Signed local load and recovery drill

From the repository root with the project virtual environment installed, run

```sh
PRAMANYX_HOME=$(mktemp -d) .venv/bin/python -IB scripts/benchmark_signed_load.py
PRAMANYX_HOME=$(mktemp -d) PRAMANYX_SKIP_DOTENV=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -B -m pytest -q --noconftest -p no:cacheprovider tests/stress/test_signed_load.py
```

The first command prints a JSON report and exits nonzero on a failed check. The second checks launcher isolation, timing and recovery assertions. The launcher copies Python sources into a temporary directory and runs a fresh process with an empty data directory, private home, no inherited store settings, dotenv disabled and Python socket connections blocked. It accepts no target URL. The child process has the requested duration plus 68 seconds for imports, worker cleanup and other overhead.

The two organizations reuse user emails, connection labels and an approved metric name. The fixtures seed two SQLite rows per organization, connections, roles and approved definitions through product stores. Only OIDC key lookup is substituted with a fresh local public key. The API verifies signed tokens, issues cookies, resolves roles and creates a dashboard note per organization. Eleven independent cookie sessions include eight load clients, two editors and an owner.

Each load client repeats three approved reads, one filtered card list and one personal worker board, staggered by client. The default is 32 seconds, with 40 ms between requests. Append `--seconds 120` for a two-minute soak or `--seconds 300` for five minutes. The accepted range is 32–300 whole seconds. The request cap scales with duration so traffic can continue throughout the soak. Timings are nearest-rank milliseconds. Admission is the reported wait within a read. Throughput counts only these three background operations. The two job receipts are separate observations. Setup and worker polling are outside the timing distributions.

After each editor saves one sample, the owner drains one worker and revokes the other editor's role. The surviving worker must reject further execution for the revoked editor and resume the drained job after lease expiry. The check requires the original checkpoint, two reads, three reservations and a different worker on attempt two. It also checks direct cross-organization denials, continued access for the same email in the other organization, restored access, stale-cookie rejection after logout, unfiltered dashboard visibility and audit row counts per organization and connection.

The API runs in process with the real policy registrations and two manually started queue consumers. Full startup, general schedulers, browser redirects, external identity services, network latency, process crashes, shared PostgreSQL and long-duration capacity remain outside this check. No scheduler, route or generated client changes are required.

## PR 83 verification

The 120-second run passed with 8,077 background requests (4,036/min), 4,844 approved reads and zero unexpected HTTP results. Approved read p50/p95/p99 were 91.15/142.52/181.23 ms. Both organizations saw only their own card. Six foreign card reads, updates and deletes returned 404. The audit counts were 2,418/2,418 and 2,433/2,433. Recovery took 16.322 seconds with 600 overlapping reads. The revoked job retained only its first sample.

A separate concurrent first-open test exposed a second startup race when enabling SQLite WAL. The final lock covers SQLite connection setup through the migration commit and is released before ordinary reads and writes. This is process-local synchronization for the single-process SQLite deployment.

With that additional fix the 32-second rerun passed. It handled 1,952 background requests (3,647/min) with approved read p95 of 168.11 ms, zero foreign cards, all 1,178 audit rows and recovery in 17.359 seconds. Ten separate fresh SQLite files also retained all twelve simultaneous first writes each.

Card schema version 2 adds an organization column. The existing migration runner backs up populated SQLite stores. Older cards inherit the registered source owner's organization. Unattributable rows remain available locally with identity off and are withheld in signed mode. New cards on shared sources are organization-specific. Shared layouts and chart display settings also use organization-specific keys, so older ambiguous settings can require reconfiguration after sign-in.

## Before the fixes

Working tree based on `be3eb6a2`. The drill exited 1. Over 32.097 seconds it completed 2,060 background requests (3,851/min). All returned HTTP 200 and approved values matched. Nearest-rank times in milliseconds follow.

| Operation | Count | p50 | p95 | p99 |
| --- | ---: | ---: | ---: | ---: |
| Approved read | 1,235 | 97.34 | 161.64 | 216.82 |
| Admission within read | 1,235 | 12 | 51 | 96 |
| Filtered card list | 413 | 21.51 | 44.84 | 58.23 |
| Personal board | 412 | 84.01 | 142.21 | 182.83 |

The two submissions took 82.96 and 106.66 ms. Recovery took 16.55 seconds from drain request to observed success, overlapping 339 and 332 background reads. Four foreign read/board checks and eight revoked requests returned 403. The revoked job stopped at one saved sample. The signed-out cookie returned 401.

Two failures reproduced on consecutive runs.

* Each unfiltered card list returned the other organization's note alongside its own.
* The audit log recorded 620 of 621 expected reads per organization. Concurrent initial migrations logged duplicate columns `trace_id` and `sql_written`. The previous run missed one of 1,336 rows.

## Three-minute repeat after the fixes

Run the first command above with `--seconds 180`. On the local development machine
the two organizations completed 13,238 background requests over 180.036 seconds.
No foreign cards appeared. The audit recorded all 3,956 and 3,993 expected entries.
Revoked reads and board access returned 403, while the other organization continued
to work. Recovery took 17.384 seconds with 653 reads completing during recovery.

| Operation | Count | p50 (ms) | p95 (ms) | p99 (ms) |
| --- | ---: | ---: | ---: | ---: |
| Approved read | 7,942 | 78.09 | 131.99 | 178.32 |
| Admission within read | 7,942 | 10 | 41 | 72 |
| Filtered card list | 2,648 | 18.69 | 38.73 | 48.15 |
| Personal board | 2,648 | 71.07 | 123.90 | 147.42 |

Treat these numbers as one local sample. The drill does not measure model latency,
network overhead, a hosted identity provider or enterprise capacity.
