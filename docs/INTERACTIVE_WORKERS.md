# Interactive reads and API workers

Workspace owners can set **Concurrent SQL and metric reads** under the workspace pencil. Leave it blank to inherit the server limit (two by default). Changing it affects new requests. Lowering the limit does not cancel work that is already running or change a ticket already in the queue.

The shared gate covers SQL run, count and more, metric query and value, and the capacity check. Calls made internally by jobs or agent tools that do not go through these HTTP routes have separate execution controls. A slot limits simultaneous requests. It does not partition one query or cap its warehouse cost.

## Start a pool

On a POSIX host, configure the application's existing PostgreSQL state store with `PRAMANYX_DB_URL`. Use the same registry, identity, encryption keys and read-only warehouse access across workers. Initialize or migrate the installation with a single API process first. Stop that process before binding its port. Keep scheduled work on an independent scheduler with access to the same stores.

```sh
python -m pramanyx.elastic --port 8000 --minimum 1 --maximum 4 --reads-per-worker 2 --idle 180
```

The default bind address is loopback. Use the existing authenticated gateway for network access. This optional entry point disables in-process schedulers on API workers. Do not use a shared SQLite state directory for a worker pool. For single-process local use, keep the normal launcher.

Workers share a listening socket. The supervisor samples admitted reads every 50 ms. After 250 ms at or above the per-worker threshold it can add one process, up to the configured maximum. It waits until all workers report ready before growing again. A workspace cap below the scale threshold can keep a single-workspace workload on one process. Choose thresholds according to the host and the connection budget of the warehouse and PostgreSQL. Each worker maintains its own pools and memory.

After the idle interval the supervisor retires one worker with no open requests. A worker that exits unexpectedly is replaced as needed to meet the minimum. Five repeated early failures stop the pool. Use a service manager and monitor the logs. The supervisor does not replay interrupted queries. Restarting processes does not recover in-memory sessions or turn a local DuckDB file into a distributed database.

## Inspect a workload

In Metrics, choose an approved scalar and open **Check concurrent reads**. Select 2, 6, 12 or 24 reads. Each read executes the real metric and can incur charges. The browser checks both plan identity and value. The p95 includes browser connection queuing and network time. The worker count reports distinct processes that answered. The API pool size reports the peak ready count observed by those processes. The workspace peak samples active reservations as each request is admitted.

A queue holds up to the larger of 32 waiting requests or eight times the workspace limit. A full queue or a wait exceeding 30 seconds returns HTTP 429 with retry guidance. Active leases expire after 45 seconds and renew every 15 seconds. An outage lasting longer than a lease can leave work running without a reservation. Set warehouse-side limits independently. The queue stores opaque ticket and lane IDs, ordinals, state and expiry. It stores no query text or results.

## Browser checks

Use an isolated retail demo on localhost port 3001 with the approved fixture and Northwind freight metrics. Set SHELL_PATH and RETAIL_FIXTURE to a Playwright Chromium executable and a disposable retail DuckDB copy. The replica check also needs an installed Docker postgres:16 image. It uses temporary data, loopback port 18186 and a separate browser profile.

```sh
python scripts/verify_capacity_ui.py --chromium "$SHELL_PATH" --shots /tmp/reads
python scripts/verify_replicas_ui.py "$RETAIL_FIXTURE" --chromium "$SHELL_PATH" --shots /tmp/pool
python scripts/verify_replicas_ui.py "$RETAIL_FIXTURE" --elastic --chromium "$SHELL_PATH" --shots /tmp/pool
```

The elastic check uses a threshold of one and an idle interval of 12 seconds. It stops the remaining disposable worker between bursts and verifies that another worker serves the same value through the UI. This exercises process recovery on one host. Cross-host failover, in-flight request loss and managed warehouse performance require separate validation.

## Workload isolation

Authenticated users can reserve up to half the workspace limit, rounded up. A single-operator installation uses the entire allocation. Inference assignments have a separate queue so waiting on a model does not consume an interactive SQL slot. The governed queries they issue still enter the shared SQL queue. Only assignment references cross the worker dispatch boundary. Replicas check ownership, revision and attempt number on claim.

The PostgreSQL store pool retains up to 16 sockets per process by default across all threads. Set `PRAMANYX_STORE_POOL_RETAINED` lower for small databases, accounting for every replica and the scheduler. This limits retained connections. Active overflow calls still need sockets. Keep separate headroom for transactions, source pools, maintenance and deploy overlap. Use a database-side connection limit and monitor connection pressure independently.

For a disposable change-log exercise, load `scripts/retail_cdc_fixture.sql` into a fresh demo DuckDB copy before startup. In Pipelines choose **Change log CDC** and **demo_sales_events** with event_id as the offset, sale_id as the key, operation and amount. Run in batches of two. The expected totals are 55, 22.50 and 62.50. The second delete has no effect. Pause the stream after checking that further polls leave two live keys.
