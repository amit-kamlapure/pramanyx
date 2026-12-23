# Run a retail year through the UI

Harbour Retail has a web shop (theLook) and a wholesale arm (Northwind). An intern, an analyst and a leader should be able to defend the same number months later. This suite drives Chromium with Playwright. It types queries in the editor, chooses files in Catalog, reads rendered answers and records failures. It never writes application databases or passes a check by reading an API.

| Drill | Starting point | Evidence |
| --- | --- | --- |
| Signed profiles | Temporary API, local HTTPS issuer and blank state | 15 users in four permission classes, a separate organization, restricted search and sign-out |
| Profile lifecycle | Fresh temporary API and signed sessions | Invites, live transfers, offboarding, revoked exports, conflicting edits and separate profile, policy and model rollbacks |
| Retail calendar | Retained, populated training installation | Day zero, 52 weekly business scenarios, annual review, screenshots, HTML, JSON and JUnit |
| Financial close | Training installation with Workspace uploads and notebooks | 52 growing synthetic CSV snapshots and four historical closes after week 52 |

The drills are independent. The calendar uses one local operator with a separate browser context per persona. Each event has one lead. A persona label cannot establish access control. The signed drill tests the permissions separately. The business events compress a year into a sequence of actions. Only real observed scheduler ticks count as timing evidence.

## Setup

Use Python 3.11 and Node 20.9 or later. From the repository root run `uv sync --locked --python 3.11`, `.venv/bin/playwright install chromium` and `npm ci --prefix web`. Activate the environment with `source .venv/bin/activate`. Keep evidence outside the checkout in a private directory. Screenshots and error excerpts may contain names, queries and data.

### Start from blank state

No training files or identity credentials are needed for the signed drill. Leave port 18174 free. In a separate terminal start the frontend with the temporary API as its destination.

```sh
NEXT_PUBLIC_API_URL=http://127.0.0.1:18174 npm --prefix web run dev -- --hostname 127.0.0.1 --port 3211
```

In the first terminal run the following command. Use new output directories on every run.

```sh
python scripts/verify_identity_ui.py --year-one --headed --screenshots ../review/identity
python scripts/verify_identity_ui.py --profile-lifecycle --headed --screenshots ../review/profile-changes
```

The script starts a short-lived issuer on loopback and trusts its certificate only in the temporary API process. It checks the sign-in destination and issuer before filling any credential. The first owner assigns roles through Settings. Another owner signs in under a separate tenant claim. A directory comparison is only one isolation check. External SSO, provisioning, data-plane isolation and distributed deployment remain separate exercises.

Run the two commands sequentially. Each starts with a separate empty organization on port 18174. In the second, a profile administrator publishes profiles while an owner edits a stale revision. An editor has SQL open when the assignment changes. The drill checks live navigation, direct links, search, cancellation and reload. The receipt records hashes for the supporting screenshots only after all checks succeed. Profile updates are asynchronous. The drill waits up to 38 seconds for the next refresh and cannot establish immediate revocation at the data layer.

The **Year one · Signed profiles** workflow runs both drills manually. Set the repository variable `YEAR_ONE_WEEKLY` to `1` to enable the Monday schedule. It needs no customer environment or secrets. The training suite stays local.

### Replay the trained company

Use a dedicated disposable installation with the UI on 127.0.0.1 port 3211 pointed at its local training API. Stop the blank-state frontend first if it occupies that port. The signed drill also works with this UI by choosing the temporary API under Settings in isolated browser contexts. Keep model billing, outbound automation and delivery disconnected. Keep the retained scheduler off. The timing drill starts its own disposable scheduler. Never point this at a shared workspace. Use the launcher’s bounded shutdown when restarting the API. If starting Uvicorn directly, include `--timeout-graceful-shutdown 3` and wait for the old process to exit. An old stream can keep the Sheets file locked even after the port is free. A loopback URL alone cannot prove isolation.

Allow loopback ports 18174 (profiles), 18175 (session expiry), 18177 (embargo) and ephemeral ports for the disposable services. Install PostgreSQL server tools including `initdb` and `pg_ctl` for the credential rotation exercise. Week 34 requires a running local Ollama service with `qwen2.5-coder:14b` and `nomic-embed-text:latest` available. The second model is deliberately incompatible with generation. The test checks how the UI reports that failure.

Week 46 copies a frozen DuckDB file into a private scheduler installation. The default input directory is `../.local-business/year-one/inputs` relative to the checkout. When running from a release directory, set `YEAR_ONE_INPUTS` to the absolute directory containing `retail.duckdb`. The runner verifies the copy against [ledger.json](../scripts/year_one/ledger.json) before starting the scheduler.

The retained training state is a prerequisite. It is private and excluded from Git. This runner does not recreate the prior year's decisions, grants or operational history on an empty checkout. Preserve a separate copy before a run. The suite creates workbooks, pipelines, conversations, job receipts and uniquely named imports. It exercises a scheduled refresh and pauses that new pipeline. It also stages a restore rehearsal. Reruns can accumulate artifacts.

| Required UI state | Reference |
| --- | --- |
| Analyst navigation, Default and Harbour West workspaces | Harbour Retail, Kolkata, USD, April start and the 248-person year-end roster with the Harbour sales profile history |
| Northwind and theLook connections | Frozen samples described in [ledger.json](../scripts/year_one/ledger.json). 830 wholesale orders and 600 shop lines. Keep their currencies, calendars and identifiers independent. |
| Governed metrics | Order freight 64,942.69 and Returned items 60. Keep the distinct order draft and the two single-table Year One control canvases. |
| History | Campaign decision, return plan and alerts, sales profile versions, agent failure traces and a local backup |

In weeks 23, 29 and 30 the browser searches Agent Ops → Traces for the original failed runs. If newer activity has moved them outside the latest 4,000 events, it uses **More filters → Before (UTC)** with December 19, 2026 as the exclusive cutoff for the December 18 Harbour recordings. A missing or expired recording still blocks the check. The browser never resubmits the failed request.

```sh
# Restore missing training graphs after an API restart and check both order counts.
python -m scripts.year_one.prepare --isolated-demo
# In a disposable training copy only, add a same-label draft for the W40 discovery exercise.
python -m scripts.year_one.prepare --isolated-demo --crowd
python -m scripts.year_one --isolated-demo --signed-profiles --out ../review/calendar --keep-open
python -m scripts.year_one.rolling --isolated-demo --out ../review/ledger
```

The first command holds the browser open. Run the second from another terminal after the calendar finishes. Use `--headless` without `--keep-open` for unattended execution. The calendar validates a local HTTP origin and checks the backend displayed under System before workflows start. Select `--weeks smoke`, `--weeks P0`, `--weeks 10,26,49,52`, or a module such as `--weeks engineering`. The calendar compares the local checkout and suite fingerprints at start and finish. A change holds both gates and adds a JUnit failure. This check cannot identify which revision a running server loaded. Ensure the frontend and API serve that same source revision.

### Transfers, file replacements and worker checks

Week 42 measures Discover while one, two, four and then one other browser context
opens Catalog or Settings. Each level runs twice. The observer time includes the
time spent dispatching all navigation clicks. The report breaks that portion out
and shows the time for all views to become ready. Both observer times above three
seconds at one level fail the check. A single slow wave remains visible for review.
These are local browser timings, not an enterprise capacity estimate.

With `--signed-profiles`, a fresh profile drill runs inside the calendar invocation before the retained workspace scenarios. It uses the same local frontend and a separate disposable API. Weeks 1, 6, 16, 17, 27, 28, 47 and 49 require the signed drill and the training UI checks to pass. If the signed drill fails these weeks fail. Omitting the flag leaves preview-only results partial. A previous receipt cannot promote a later run. To repeat just these cases, add `--weeks administration`.

Week 9 uses **Catalog → Create or modify table**. Mark **Required** for fields that must be populated in this import. A missing value or failed cast blocks the whole file before publication. The alert reports the count of affected rows and up to five staged data positions, excluding the header. Unchecked fields still allow nulls. The choice applies to the current file only. Bulk upload does not apply this check.

Choose **Workspace** in **Incremental pipelines** to compare successive full replacements using **Snapshot CDC**. Select a unique integer row key and a separate numeric measure. Missing keys are deletions, so upload the complete table every time. Snapshot comparison covers up to 10,000 rows and observes only states available at a check. The drill verifies a late arrival, duplicate replay, three refused replacements, a corrected value and a deleted row. It independently tests retry on theLook.

The board handoffs reopen both receipt links in new browser contexts. The historical return count is 60 lines across 30 distinct orders. Wholesale freight is 64,942.69 at order grain. The decision reference checks the record against a fresh authorized read. It cannot grant access. The margin bridge illustrates a hypothetical scenario. It cannot identify a campaign's causal effect.

Week 37 removes a signed reader from a published audience. The drill checks the open tab, a fresh load and delivery controls. Day 365 verifies a real timeout on a separate local session. Neither exercise sends mail.

Week 30 searches the full run history so repeat runs cannot push the interrupted attempt out of reach. Week 43 can start the two development workers on an offline local SQLite queue. They live until the API shuts down. It leaves shared workers and unrelated schedulers alone. Use a disposable installation with no unrelated jobs. A worker test does not verify failover.

### What the local run measures

| Weeks | Evidence | Outside this drill |
| --- | --- | --- |
| 18, 19, 46 | Disposable PostgreSQL rotation, saved-question breakage, scheduled checks and retries | Managed warehouse credentials, distributed jobs |
| 23, 29, 35 | Bounded worker reads, mismatched units and browser-local read limits | Paid model spending or a shared billing cap |
| 32, 33 | Browser channel deduplication, stale approvals and delivery scope | External chat or ticket providers |
| 34 | Local routing decisions and a real model failure | Hosted inference and production model changes |
| 42, 44 | Interleaved browser activity and offline behavior | Simultaneous enterprise load, service-level guarantees |
| 48 | Local restore into temporary offline storage | S3 restore, multi-host failover |

The financial drill creates a unique table and replaces only that table with each cumulative snapshot. It deduplicates exact repeated events in the notebook query, not during ingestion. Refunds arrive two weeks late. Promotions increase volume and a matched adjustment reverses in week 45. The receipt contains the week, input rows, duplicate count, late count, refunds in cents and net cents. The 52nd snapshot has 886 rows, 13 copies, 50 late refunds, 74,025 refunded cents and 1,223,657 net cents.

## Decide what the evidence supports

Open `calendar/index.html` and filter by event, role, priority or result. Each card shows its acceptance criteria. The runner writes after every checkpoint and never merges separate attempts into a green calendar.

- **Pass** means the bounded task's assertions succeeded. **Partial** means specific business criteria remain open. **Blocked** means a prerequisite is missing. **Fail** includes a broken browser selector or missing screenshot.
- Default acceptance exits zero only for a single complete 54-pass run. This decision applies only to local simulation. An operator should review limitations in the notes before relying on a result.
- A separate regression check compares status against an earlier finished run. It requires every selected baseline result to be pass or partial. It rejects missing checks, failures, blocks and declines. It cannot detect every change within a partial result or authorize production release.

```sh
python -m scripts.year_one --isolated-demo --weeks smoke --gate regression \
  --baseline ../review/calendar/results.json --out ../review/smoke
python scripts/year_one_review.py --calendar ../review/calendar --ledger ../review/ledger \
  --identity ../review/identity --out ../review/evidence
```

The evidence command verifies calendar, signed lifecycle and weekly screenshot hashes, recomputes the synthetic controls, checks the identity image set and produces an offline index, an open-work CSV with space for assignees and review dates, SHA256SUMS and a ZIP. Use trusted local inputs only. Checksums detect file changes and do not authenticate the issuer of a report. The package keeps the calendar decision separate from the two other drills.

## Extend the suite

Add the business requirement and priority to [calendar.json](../scripts/year_one/calendar.json). Update the corresponding browser module, the independent controls and the relevant fixture prerequisites. Use visible labels and outcomes. Prove both a permitted action and a refusal where relevant. Preserve the first failure, make the correction, rerun into a new directory and compare. Never replace a missing provider with a canned successful answer.
