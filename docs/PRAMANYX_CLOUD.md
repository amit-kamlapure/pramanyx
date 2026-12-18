# Pramanyx Cloud pilot

Pramanyx Cloud runs one organization per installation. The local UI also exposes the administration tools for an isolated rehearsal. Its header reports the actual identity, ledger and archive configuration. Opening Cloud locally creates no AWS resources.

## Deployment boundary

Start with [AWS installation](AWS_INSTALL.md) and [hosted identity](CLOUD_AUTH.md). Use a separate database, volume, organization claim, vault key, hostname and archive store for each installation. The deployment binds the ledger and volume to the issuer, audience, organization claim and organization. Never enroll an existing local installation by setting hosted flags on its data directory.

The AWS template uses an internal load balancer, one application host, Multi-AZ PostgreSQL, encrypted storage and a versioned S3 archive bucket. Host replacement interrupts the application. The browser Coworker uses the signed-in person's permissions. Desktop runtime controls are unavailable. This deployment does not give each user an isolated operating system or a Python server. SCIM supports user lifecycle. Group grants still require administration.

## Operator workflow

1. Open **Cloud** as the administrator. Check the installation header and UTC usage. Daily read and assignment counters cover work admitted through the metered paths. An admitted attempt can consume budget even when the query later fails. Zero disables a limit. The price in USD per million reads is an operator estimate. Use AWS and warehouse controls for actual spend.
2. Enter restricted column names and preview one SELECT in the correct dialect. Compare production with the form draft. The preview parses SQL without running it. Review confidence on each edge. Unqualified names can be ambiguous. Use native warehouse grants, row policies and masking as the security boundary. The additional name check cannot see through a view or determine what a function returns.
3. Describe the change, commit it and stage the saved revision. Review the revision ID and limits before publishing. Refresh if another administrator changed the version. Rollback restores the previous production revision. Loading production into the form only resets the editor. The installation keeps policy history in its own Git repository. These stages apply to policy, independent of application code and warehouse migrations.
4. Under **Recovery**, create a backup, export its encrypted archive and rehearse recovery. Rehearsal verifies files in a separate temporary directory. Keep the vault key independently. Archive export is explicit, with a 4 GiB size bound. For offline staging run `python -m pramanyx.cloud.archive ARCHIVE_KEY NEW_DIRECTORY` in a protected recovery environment with the original configuration. Follow the coordinated database and volume recovery steps in the [AWS guide](AWS_INSTALL.md) before cutover.
5. In **Workers**, submit an approved numeric metric. Follow [worker setup](CLOUD_WORKERS.md) for heartbeat, retry, cancellation and recovery. Two development threads exercise the queue on one host. Use separate supervised workers and shared PostgreSQL for a host-loss test.
6. Use **Notebooks** for governed SQL and browser Python. Concurrent saves use revision checks. Review a conflicting draft before replacing it. A browser worker has no hard per-user memory quota. Under **Pipelines**, distinguish incremental reads from SQL Server CDC. Native CDC requires a configured capture instance and supports bounded keyed numeric changes. Remote Delta and Iceberg reads require an existing Trino catalog and support bounded single-table SQL.
7. Follow [production evaluations](PRODUCTION_EVALUATIONS.md) for agent checks. A matching answer from a governed rule can establish data consistency. Only verified model evidence qualifies a version for promotion.

## Acceptance evidence

| Local UI exercise | Observed result |
| --- | --- |
| Northwind Retail | Coworker and SQL with browser Python agreed on freight of 64,942.69 across 21 countries. |
| theLook sample | Coworker, notebook and worker each returned 60 for the selected returned-item metric. Incremental ingestion advanced from 200 to 300 records. |
| Queue recovery | The first worker drained after two samples. Its replacement finished all five with identical values. Cancellation preserved one saved sample. |
| Policy and recovery | A restricted read and a read over budget were denied. Rollback restored the original policy. Isolated archive rehearsal checked 544 files. |
| Editing and evaluation | A stale editor retained its draft. A deterministic answer could not qualify a model version. |

Before production, repeat against an actual private stack with separately provisioned users. Verify sign-in and suspension across tabs, access denial from another organization, worker process loss, RDS and S3 recovery, source CDC retention gaps, both Trino catalogs, scheduled inference, promotion and rollback. Record concurrency, recovery time and data loss under load. Local UI exercises and Terraform validation do not certify these deployment properties.

## Local rehearsal, 17–18 December 2026

The review UI used localhost port 3000 and the API used port 8000. The worker and identity exercises used a separate disposable PostgreSQL installation with synthetic accounts. Keep those identities, issuer and keys outside production. Use the UI for these checks. Record the active connection, query, saved results, elapsed time and any guard intervention.

| Exercise | How to repeat | Evidence from this run |
| --- | --- | --- |
| Two measures with a tied sort | In Coworker on Fixture DB, ask for item count and mean sale price by order item status, sorted by count descending then status. Open the source. | On theLook, the sample returned Complete 480 / 35.96, Cancelled 60 / 35.67, Returned 60 / 31.67. The source showed both measures and SQL. The chart caption named average sale price. |
| Source resolution | On Northwind Retail, rank the first three ship countries by average freight with order count. Repeat with “in Northwind”. Then explicitly compare Northwind Retail vs Northwind without a unique second source. | Both rankings gave Austria 40 / 184.79, Ireland 19 / 145.01, USA 122 / 112.88. The ambiguous comparison returned no figures. This is an ad hoc average. The approved freight total is a different measure. |
| Manual evaluation | In Production evaluations, replay one reviewed question per source and compare the saved runs. | Each matched 1/1 with no regression. Agreement with a previous query on current data cannot prove correctness. Inspect SQL and rows before selecting a reference. No personal credential was enabled for unattended work. |
| Bounded load | Run eight copies of the approved Northwind freight total with two local workers. On the separate PostgreSQL queue run four copies with two samples each on two worker processes. | Eight local jobs agreed on 64,942.69. All four PostgreSQL jobs completed across a five-second sample interval with the store pool TTL set to two seconds. These are small concurrency checks. |
| Recovery | Queue five samples and interrupt the worker after three. With recovery enabled, examine the replacement worker and attempts. Separately set retries to zero and drain the worker after two saves. Use Retry job after lease expiry. | Automatic recovery retained three samples and added two. Seven reads were reserved. With zero retries the failed job kept 2/5. Manual retry created a separate job for 3/3. Each fixture reading was 30.00. A repeated physical read is possible. |
| Session lifecycle | In the synthetic directory suspend the reviewer while two UI tabs are open, reactivate and require fresh sign-in. Check that a reviewer cannot administer the queue. | Previous results cleared and access required fresh sign-in. Wrong organization, unverified, unprovisioned and changed-subject identities were rejected. Browser SSO through the hosted HTTPS callback remains unverified. |
| Storage | Use the SQL editor and snapshot change capture on the disposable Trino catalogs. Repeat an unchanged batch. In Cloud, rehearse restore from the local S3-compatible archive after restart. | Iceberg had six rows totaling 700 and Delta had five totaling 450. Both repeat snapshots reported no changes. Restore checked 544 state files in isolation. This excludes external databases. |

Signed-in event clients receive organization-scoped refresh signals. Payloads and resource identifiers are omitted from both the live stream and recent activity endpoint in identity mode. Consumers should use the resource API for authorized details. The stream rechecks the session while polling. Before deployment, verify revocation and disconnected replay under sustained traffic across separate browser sessions.

### Remaining release checks

* Use a trusted HTTPS origin and a real identity provider for the complete redirect, PKCE, MFA, logout and user suspension flow. The local certificate was rejected. No trust settings were changed.
* Use a service-owned inference route and a second independently verified version for scheduled runs, regression blocking, promotion and rollback. This rehearsal used interactive credentials. The optional local embedding endpoint returned 404, so retrieval used lexical ranking where applicable.
* Exercise native change feeds across inserts, updates, deletes and expired offsets. The snapshot checks above cover initial and unchanged reads only.
* Restore and measure recovery on the intended managed database and encrypted object store. Verify isolation, network restrictions, key policy, failover, sustained concurrency and archive retention on the actual deployment.

### Applying the Unity Ontology design

The [Unity Ontology announcement](https://www.databricks.com/company/newsroom/press-releases/databricks-introduces-unity-ontology-open-governed-context-every) and [product documentation](https://docs.databricks.com/aws/en/unity-ontology) describe shared context, precedence for curated definitions, and source permissions for learned knowledge.

Proposed acceptance test for Pramanyx: put a conflicting learned definition beside an approved metric. Ask from Coworker, Ask, Data Canvas and an external agent under two different access levels. Each caller should receive only permitted evidence. Record the winning definition version, source snapshot and reason on the answer receipt. Withhold inaccessible snippets even from conflict explanations. Before promotion, replay the affected questions against the same source snapshot and require review for unexplained changes. A repeated wrong answer must never become its own approved baseline.

## Distributed rehearsal and performance baseline

On 18 December 2026 the [local Trino lab](../deploy/trino-lab/README.md) used Trino 476, a dedicated coordinator and two worker containers on one Mac. **Lakehouse SQL** returned the same five control values on Iceberg and Delta Lake. Each table had 2,000,000 orders, revenue of 11,000,000.00, IDs from 0 to 1,999,999 and 32 distinct shards. In the Trino UI, stage 2 of each query showed two separate workers with 16 completed splits and one million input rows apiece. Query IDs were `20261217_185923_00037_r6rub` and `20261217_185940_00058_r6rub`. Selecting the wrong format prevented execution. Catalog hints now preselect known formats in SQL and ingestion. The metadata check still decides whether to run.

The **Workers** UI submitted ten batches of eight jobs to two local processes using a shared PostgreSQL queue. Each job requested one sample of the synthetic approved freight metric with automatic retries off. The hourly reservation counter rose from 28 to 108. All 80 results matched 30.00. Percentiles below use nearest rank over the displayed millisecond timings.

| Browser interval | Median | p95 | p99 |
| --- | ---: | ---: | ---: |
| Submission to receipt | 374 ms | 565 ms | 619 ms |
| Submission to first observed terminal state | 2,133 ms | 3,462 ms | 3,516 ms |

The second row includes polling and queue delay. The exercise measured a single browser making bursts against one small metric. It cannot establish concurrent user capacity, sustained throughput, cross-host availability or inference latency.

## Proposed production acceptance plan

These are starting targets for an isolated, authorized staging installation. They are unmeasured. Record the build revision, instance sizes, warehouse configuration, test identities, dataset version, timestamps, cost cap and stop conditions before starting. Never run the drills against an unapproved customer workload.

| Gate | Evidence required to close it |
| --- | --- |
| AWS and recovery | Restore an encrypted S3 archive and matching RDS recovery point into a separate installation. Compare file digests, policy revisions and known answers. Verify the wrong key fails. Record actual recovery time and data loss. Exercise host replacement separately from worker lease recovery. The pilot needs redundant application hosts and a shared-state design before claiming seamless application failover. |
| Enterprise identity | Use two separate installations with a real issuer, PKCE, MFA and SCIM. Reuse display names across organizations. Test direct links, job IDs, archived evidence, event streams and scheduled work after suspension and reactivation. Require zero cross-organization disclosures and no stale session resumption. |
| Source engines | On a dedicated SQL Server CDC table, apply inserts, updates, deletes and a transaction spanning a batch boundary. Replay a batch and expire a checkpoint. Verify exactly one logical effect per change, no partial checkpoint and explicit recovery on a retention gap. Repeat the Trino controls on separate hosts and object storage, then interrupt a worker and reconcile the retry. |
| Model operations | Use a service-owned route with two verifiable versions. Run held-out questions on the baseline and candidate, inspect actual serving evidence, then schedule a check, sign out and verify a single run. Confirm an intentionally failing candidate cannot advance. Promote a passing version, roll back and verify the served version with a fresh question. Revoke the scheduler identity and confirm work stops. |
| Capacity | Start with 10, 25, 50 and 100 independent browser sessions at five-minute intervals. Hold the highest passing level for an hour, then repeat for four hours with worker loss and recovery. Use a fixed mix of 60% governed reads, 25% dashboard loads and 15% queued jobs. Isolate model calls in a separately budgeted run. |

For the capacity trial, start with p95 below 1 s for job receipts and below 5 s for small approved reads, under 0.5% unexpected failures, zero incorrect or unauthorized results and zero duplicate committed effects. Separate warehouse execution, browser polling and queue delay. Count timeouts and refused work. Report p50, p95, p99, successful operations per minute and the highest sustainable load. Stop on a permission failure, an incorrect result, uncontrolled queue growth or a budget breach. The local load control intentionally caps batches at eight and stays on loopback. Use independent browser sessions on the approved staging target.
