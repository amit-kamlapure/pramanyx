# Pramanyx UX roadmap for teams familiar with Databricks

## Release decision

Start with the path from a SQL result to the exact run that produced it. Then connect that run to its business meaning and the place where a team can act on it. Preserve the current product boundaries. The logo goes home inside the current app, and the app switcher changes apps.

See the [paired Chrome walkthrough](CHROME_UX_FOLLOWUP.md) and the [implementation and verification record](PRAMANYX_UX_VERIFICATION.md) for coverage and remaining usability work. The [Chrome walkthrough](COLLAB_ENTERPRISE_GAPS.md#chrome-observations-and-recommendations) covered Databricks Free Edition Home, Catalog, SQL Editor, Query History, a lab profile and Genie Agents. The comparison also uses the working Coworker and Collab pilot, screenshots and a review of the Pramanyx implementation. We have no matched newcomer timings or evidence of enterprise-wide superiority.

## What the walkthrough changed

| Workflow | What stood out | Product decision |
|---|---|---|
| Return to work | Course cards and streaks preceded suggested work on Databricks Home. | Keep recent work, pinned items and business exceptions near the top. Put tutorials in first-run help. |
| Inspect data | Four selections reached the lab table from Home. Its qualified name, copy, favorite and contextual tabs stayed together. | Keep our tree, certification, business mapping, approved metrics and Open in SQL. Bring identity and actions into a stable header. |
| Write SQL | Restored query tabs, a distinct Run menu, compute selection, saving, scheduling and sharing were easy to locate. | Keep Run and Limit together, make save state clear and keep connection context in one place. Preserve drafts and undo when inspecting other work. |
| Diagnose a run | Selecting duration opened details. Longest operations surfaced join 13. Selecting it exposed 41 ms, 4 MB peak and 35 output rows. Rows changed the graph’s legend while preserving the plan. | Use our existing graph. Improve navigation, completeness and measured data. The operator time alone cannot explain 2.82 seconds of elapsed time. |
| Ask a question | The lab agent presented concrete example questions beside the prompt. History and configuration were distinct controls. | Keep private analyst conversations and evidence. Shorten starter prompts, make scope visible and keep configuration out of routine questioning. |

## Proposed delivery order

Each phase ends in a usable workflow. The sequence expresses priority, with no calendar commitment before profiling coverage and staffing are known.

### 0 · Establish the baseline

**Product and design.** Use a common synthetic retail dataset. Record the starting screen, clicks, backtracking, first correct result, wrong connection or audience, and time lost waiting for data. Test at desktop, 885 px and 390 px widths. Compare desktop workflows on the same viewport. Use keyboard-only navigation as a separate pass.

**Exit** — establish baseline results for the five tasks below before changing the screens. Use voluntary sessions. Exclude query bodies, answers, message text and customer identifiers from measurements.

### 1 · Make query diagnosis reliable

**Backend first.** [History](../web/components/query/QueryHistory.tsx) currently filters and sorts the returned page. The [audit reader](../pramanyx/security/audit.py) fetches 101 rows for up to 100 candidates per page. Move date range, duration, status, source, run ID, text and sort into the [history API](../pramanyx/routers/query.py). Apply existing visibility and redaction checks before returning results, facets or counts. Use stable pagination with a tie-breaker and reset it on filter changes. Do not put raw SQL or search text in shareable URLs.

**Editor and history.** Rename the result grid’s Profile tab to **Column profile**. Put **View query profile** in Execution and beside the duration when available. Map each executed statement to its history run ID explicitly. Never guess by matching SQL, time or receipt. Retain the editor’s quick list as **Recent runs** with **Open full history**. Keep Query History directly after SQL Editor.

**Interaction.** Preserve filters, scroll, selection and the editor draft across the detail drawer, graph and Back. Add **Open SQL in new tab** using the authorized statement, original connection and schema. Opening a run or draft must never execute it. Use a distinct message for cached results, unsupported engines, missing capture and denied access where safe. Keep the actual result limit and load-more control.

**Exit** — seed 250 runs with the slowest matching run outside page one, tied timestamps, two identical SQL statements and an inaccessible run. Find the correct run, open its profile within two actions from results and return to the original editor without losing a change. No hidden SQL, counts or automatic reruns.

### 2 · Simplify the Platform shell and Catalog

**Design and web.** Add a compact, permission-aware **New** menu for query, canvas, page and schedule. Keep search centered, connection visible and the app switcher explicit. Put **Catalog**, **SQL Editor** and **Query History** within the first visible navigation area for analysts. Keep the current URLs and role permissions. Keep every navigation section open, including AI and Admin. Only the entire rail may switch to icons. Show all allowed creation actions in a single list. Keep Catalog, SQL Editor and Query History together in Data & SQL. Keep definitions, relationships and decisions together in Business. Distinguish **Discover** for finding assets, **Catalog** for physical data and **Semantic Layer** for business definitions.

On Platform Home, order **Continue working**, **Needs attention** and **Pinned** for returning analysts. Give business readers the briefing first. Reuse the [current home widgets](../web/app/page.tsx) and [command palette](../web/components/CommandPalette.tsx). Show type, connection and schema beside ambiguous search results.

In [Catalog](../web/components/catalog/CatalogTable.tsx), promote copy and favorite from Tools. Keep Overview, Columns, Preview, Lineage and Business mapping visible. Group Usage, Findings, Docs and Activity under More when space is constrained. Keep new SQL tabs scoped to the selected table. Make the active field linkable. Show concise certification and ownership, with definitions on hover, keyboard focus or tap.

**Exit** — find the right field in two schemas with an identically named table, open SQL, then return to the same field and expanded tree. No manual re-selection of connection or schema.

### 3 · Turn performance measurements into an explanation

**Engine and web.** Keep [operator search, ranking, semantic zoom and minimap](../web/components/query/QueryGraph.tsx). Remove the fixed Finished state from the graph when an engine supplies no operator states. Enable a metric only when its meaning and units are known. Separate elapsed time, engine time, summed operator work and client fetch. Show unmeasured time explicitly. One measured query-wide memory peak cannot describe individual nodes.

Start with the [existing DuckDB capture](../pramanyx/db/query_profile.py). Next evaluate BigQuery job stages for The Look, followed by PostgreSQL for LuxExperience. Render stages as stages. Use metrics retained from the original execution. Never issue a second warehouse query just to fill a profile. Compare runs only when compatible, with differences in filters, dates, cache, engine and data volume visible.

**Exit** — explain the monthly revenue example using repeated comparable runs. Report cold and warm results separately, median and p95, plus result equivalence. Demonstrate unavailable telemetry without manufactured values. Keep the existing 45/45 semantic suite as a regression gate for changes touching planning or execution.

### 4 · Connect the business answer to the technical evidence

**Semantic layer, Business Fabric and Collab.** From a revenue result, open **How calculated** to see the approved definition at run time, grain, filters, relationship path and definition changes. Link to the exact execution and its profile when available. Distinguish the original answer from today’s definition. Keep consequential warnings visible and move routine methodology into Details.

On [Coworker home](../web/app/coworker/Start.tsx), offer short questions grounded in available measures. Use the same caption for assumptions across Coworker, SQL and Collab. From the answer offer **Analyze privately**, then **Discuss with team** with a destination and content preview. Keep restricted link and reviewed snapshot as explicit options. On mobile, make Catch up directly reachable and restore the focused message after returning from evidence.

**Exit** — a reader can explain why two revenue numbers differ, inspect supporting evidence, start a private investigation and review a proposed team share without a post. Revoke access and verify the old link cannot reveal the evidence. Repeat after restart.

## Usability scorecard

| Task | Proposed acceptance target |
|---|---|
| Resume a saved query on the intended connection | At most two selections from Home when listed in Recent |
| Inspect the correct field, open SQL and return | No lost table, column, tree expansion or draft |
| Find the slowest eligible query from last week | Correct across all pages, including ties and withheld rows |
| Explain a change in monthly revenue | Correctly distinguish changed filter, definition, data and execution time |
| Resume a private analyst thread on mobile | Exact answer focused, no duplicate sends or unintended sharing |

Start with five Databricks-familiar newcomers for discovery, then validate the revised tasks with a separate group. Counterbalance product order. Proposed release targets are at least 90% unassisted completion per task, a 25% reduction in median completion time versus the current Pramanyx baseline, and zero wrong-audience disclosures or unintended executions. Report participant counts and failures alongside percentages.

## References

Databricks documents the available [history filters](https://docs.databricks.com/aws/en/sql/user/queries/query-history) and the distinction between wall time, task time, graph metrics and [profile availability](https://docs.databricks.com/aws/en/sql/user/queries/query-profile). These references inform the interaction design. They do not establish what another engine can measure.
