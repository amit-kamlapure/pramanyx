# Platform and Coworker UX verification

Local pilot · 27 December 2026 · [Roadmap](PRAMANYX_UX_ROADMAP.md)

## What changed

| Phase | What a user can do | Verification |
|---|---|---|
| 0 · Baseline | Follow five tasks across desktop, compact and phone layouts. | Before the changes, history search and ordering covered the loaded page, Home led with Recent work and phone Catch up needed the conversation list. These are observations from one installation. No participant timings were collected. |
| 1 · Query diagnosis | Search the permitted history, sort by duration, inspect a run from the editor, reopen its SQL in a new draft and return with filters intact. | Tested 250 eligible runs plus an inaccessible one. The oldest eligible run was slowest. Verified pagination without repeats, denied access, error states, retained drafts, Back and exact run links. Application result-cache hits do not create an execution. |
| 2 · Navigation and Catalog | Open New beside the rail, then choose Add or upload data, SQL query, Data Canvas, Page, Schedule, Monitor, Agent or Briefing schedule in one list. Permissions and available connections determine visibility. | The [follow-up Chrome check](CHROME_UX_FOLLOWUP.md) verified direct Monitor access and keyboard navigation through the flat menu. All navigation groups stay open. SQL Editor and Query History are adjacent. Copied a field link, opened an unexecuted schema-qualified draft, went Back and independently reopened the field URL. |
| 3 · Profiles | Inspect measured work, rank and search operators or stages, change overlays and compare compatible captures. | DuckDB exposes operators. BigQuery exposes job and stage measurements. PostgreSQL exposes driver and fetch times. A query-wide memory figure stays at query level. Missing counters stay unavailable. No warehouse query is issued to reconstruct a plan. |
| 4 · Evidence | Open How calculated, check recorded scope and filters, compare versions and investigate privately. | At 390 px, reopened the private analyst thread, checked its saved revenue version against the current definition, opened the two sharing choices and cancelled. Verified direct Catch up. No Slack or team post. |

The app titles remained Pramanyx and Coworker. The New menu uses existing Pramanyx actions. The latest design decision keeps every navigation section open, including AI and Admin. The whole rail can still switch to icons.

## Correctness and timing

The planner lab used five workloads across nine data variations. Each model passed 45/45 at both 5 and 500,000 orders. The original, renamed, reordered and combined models passed **360/360** in total.

For monthly revenue, the lab regenerated SQL with the current planner, materialized 500,000 synthetic orders, and compared every output with the independent reference query. All 126 matched. Each of 21 read-only DuckDB connections ran once cold and five more times warm, in UTC on one thread. Cold means the first statement on a new connection. Opening the connection, dropping OS caches, network and browser rendering were outside the measurement.

| Measurement in ms | Cold median | Cold p95 | Warm median | Warm p95 |
|---|---:|---:|---:|---:|
| Execution including profile extraction | 2.525 | 2.787 | 2.265 | 2.469 |
| DuckDB latency | 2.326 | 2.554 | 2.112 | 2.273 |

The p95 uses nearest rank. In the final capture, grouping took 1.13 ms, scan 0.531 ms, projection 0.178 ms and top-N 0.001 ms. Grouping was the largest measured operation in that capture. These numbers do not establish a change relative to an earlier release.

## Release checks

- 337 web tests in 53 suites, TypeScript and six design checks passed. Coverage included navigation permissions, keyboard access, graph overlays, reactivation after a run and evidence handling.
- 230 targeted backend tests passed. An ignored Qdrant client cleanup exception appeared at interpreter shutdown after pytest completed. The tests used isolated stores.
- A private browser session exercised local services before and after restart. Two constant-only BigQuery checks returned the same expected total. The pre-restart profile still showed its recorded engine and stage counters. Reopening a statement did not execute it.
- The live check caught stale history on return from SQL Editor, duplicate graph controls and a mismatch between string stage IDs and integer input IDs in the BigQuery SDK. Regression coverage includes the SDK representation and incomplete plans.
- After the final restart, the same filter advanced from two matching runs to three, then four without a refresh. Generated inputs, a union and ranking produced ten rows. The graph showed the edge from stage 0 to stage 1 with 5 ms and 7 ms of measured work respectively. Ranking reported 58.3% for stage 1. The two-stage capture opened again from history and served as a comparison baseline. No further job-counter warnings appeared during that check.

## Validation still needed

The pilot does not establish the roadmap’s newcomer completion rate or time savings. Recruit five voluntary participants followed by an independent validation group. Record task outcome, selections, backtracking, wait time and connection or audience mistakes. Exclude SQL, message content and identifying data. Repeat the Catalog exercise with duplicate table names across two live schemas. Confirm role changes with isolated accounts. The live run used the existing private analyst thread and did not change any user’s permissions, publish a schedule or send a message.

Older runs and briefings can lack a capture, definition revision or execution ID. No historical execution is inferred from similar SQL or a nearby timestamp. Manual SQL with a matching aggregate remains manual. A matching expression alone cannot prove that filters, join paths or data were equivalent. Treat the run comparison as evidence for investigation.

