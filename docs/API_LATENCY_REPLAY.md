# API delay investigation · 26 December 2026

## What stalled

A slow Inbox read blocked unrelated routes. The local ledger held 60,472 artifacts. When Inbox looked for findings from many investigations, SQLite chose the metric receipt index using only the organization. Each absent prefix could scan the tenant’s history. A single batch of 64 checks held the ledger lock for around 4.5 seconds, and successive batches queued up. Synchronous job state and heartbeat operations on the event loop needed that same lock. One sampled gap between event loop heartbeats reached 154 seconds under repeated requests. That gap measures event loop starvation, not the execution time of one SQL statement.

[Ledger migration 15](../pramanyx/kernel/ledger.py) indexes current artifacts by organization, natural key and kind. The observed plan switched from `artifacts_metric (org_id=?)` to `artifacts_current_key (org_id=? AND natural_key>? AND natural_key<?)`. The same two read-only batches of 64 synthetic misses took 4,478 and 4,453 ms before the change, 0.71 and 0.18 ms after it. The range, tenant, version and kind conditions stayed the same.

A second issue slowed Inbox independently. SQLite sorted the entire connection's audit rows for its latest 500 checks. [Audit migration 7](../pramanyx/security/audit.py) adds a chronological index per connection and a partial index for blocked queries. Among four local connections the slowest latest-check read fell from about 1,422 ms to 1.41 ms, and the slowest blocked check from 171 ms to 0.05 ms. The application backed up each database before migrating. The indexes preserve all historical rows.

[Page collection](../pramanyx/record/needs_you_pages.py) now overlaps three independent [Inbox reads](../pramanyx/waiting_pages/install.py) on cache misses. The pool has three workers and propagates the request context. The page still applies source failure handling, scope checks and display order. The price catalogue, document health and catalog metadata can still make the first count slower than later counts.

## Local replay

Run 16 rounds of six concurrent GET requests, four seconds between completed rounds, 15-second timeout per request. Use one workspace, the same connection, and the same machine. Each round reads workspaces, current profile, mission channels, private channels with activity, Inbox count and active jobs. Read response bodies. Count errors and timeouts, include timeouts in the reported elapsed times, and use the nearest rank for p95.

| Local test | Timeouts | Median | p95 | Max |
|---|---:|---:|---:|---:|
| Before | 71/96 | 15,002 ms | 15,002 ms | 15,007 ms |
| Ledger index only | 0/96 | 32 ms | 72 ms | 4,874 ms |
| Both indexes, including first audit migration | 0/96 | 32 ms | 504 ms | 6,356 ms |
| Final clean restart, parallel Inbox reads | 0/96 | 33 ms | 400 ms | 2,057 ms |

The last replay included opening Collab and the saved analyst DM in the browser. These are small, live local samples with different background activity. The first two used temporary stack sampling, removed before the final tests. The 15-second timeout caps the before measurement. A separate restart with both indexes already present and sequential page reads measured 3,552 ms for the first count. The final replay's first count was 2,057 ms, and the median count was 75.5 ms. The five other routes had medians of 17.5–38 ms and maxima below 240 ms. The remaining cost is concentrated in the badge.

The sampled endpoints returned HTTP 200 after the fix. During this test the separate LuxExperience PostgreSQL schema endpoint returned 503. Its local server on port 5555 did not answer the normal connection test. A successful inbox response does not establish that all underlying catalogs were reachable. The replay did not run business SQL or send messages.

## Regression coverage

- [Ledger upgrade and reopen](../tests/unit/test_ledger_migrations_portable.py) exercises sparse misses across two batches, other tenants, superseded records and kinds. A SQLite instruction limit catches a repeated scan without a machine-dependent time threshold.
- [Audit ordering](../tests/unit/test_audit_recent_ordering.py) checks same-second ties, a rare blocked verdict and tenant filtering under an instruction budget.
- [Inbox sources](../tests/unit/test_needs_you_pages_install.py) check overlap with a barrier, context propagation, failure reporting, cache reuse and connection filtering.

The combined targeted run passed 159 tests. Additional migration checks ran separately. The checks covered SQLite. No live PostgreSQL backend migration or production-load test was run.
