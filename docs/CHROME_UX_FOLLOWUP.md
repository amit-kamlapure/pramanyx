# Pramanyx and Databricks in Chrome

27 December 2026 · Signed-in desktop walkthrough · [UX roadmap](PRAMANYX_UX_ROADMAP.md)

## Original finding

The biggest onboarding gap is getting back to a saved query. In Databricks the sidebar distinguishes writing, finding and diagnosing SQL. In Pramanyx an analyst must first open SQL Editor to find Saved, and its scope is one connection. The same person can find an execution by searching Query History, but that does not establish which version someone saved or approved.

## What changed in this pass

New lists every permitted action in one menu. Monitor opened the unsaved form directly. End focused Briefing schedule and Escape returned focus to New. The updated groups appeared on the original Chrome tab and on a fresh load of a prior run link after restarting the local API.

| Always-open group | Full-access shortcuts |
|---|---|
| Top of sidebar | Home, Briefing, Inbox, Discover, Pages |
| Data & SQL | Catalog, SQL Editor, Query History |
| Analytics | Data Canvas, Apps, Spreadsheets, Schedules & alerts |
| Business | Semantic Layer, Ontology, Decision log |
| AI | Agent Ops, AI Factory, Evals |
| Admin | Spend, Security & Audit |

Settings stays pinned. Existing tool grants, route IDs, custom profile membership and pins are preserved. Query History inherits SQL Editor access. New uses the same permission checks as before. TypeScript, six design checks, 340 frontend tests and four backend navigation tests passed.

## Paired observations

| Task | Databricks Free Edition | Pramanyx |
|---|---|---|
| Return to work | Suggested and Favorites followed learning cards. Recents was in the sidebar. | Continue working and Needs you were useful. All tools, Load the demo, a second search and multiple history actions competed with them. |
| Identify the order key | Home → Catalog → suggested orders showed order_id in Overview. The test table was already suggested. | Home → Catalog → theLook → orders showed grain and business object. Columns exposed the field link. The table overview repeated the copy action. |
| Find a saved query | Queries offered search, owner, modified date, favorites and a preview with permissions. | SQL Editor → Saved reported no saved queries for this connection. This session did not test opening a populated saved list. |
| Write and run SQL | Create query exposed catalog, schema, warehouse, schedule, save, comments and sharing. The stopped Starter warehouse prompted before starting. | New → SQL query kept the connection and schema. Run and Limit were together. The connection selector was in the table pane, the scope by the editor footer, and saving in the tab strip. |
| Explain a result | See performance exposed statement timing, tasks and read/write volumes. Query History → run → longest operations grouped operators. | View query profile opened from results in one click. Switching to Rows, ranking stages, returning and searching by the test alias worked. The history drawer also offered How calculated, comparison and reopening SQL. |
| Find a dashboard | Dashboards displayed search, owner, recent changes, favorites and preview. | Apps included the familiar filter trio plus Certified and a connection selector. The Apps label requires guessing where dashboards live. |
| Find an analyst | Genie Agents offered the same filters and metadata preview as Queries and Dashboards. | From the platform sidebar, Agent Ops → Agents → The Look Analyst → Chat passed through fleet management. Coworker already offers a shorter route. |
| Check an alert | Alerts had a direct Create alert action plus the same search and quick filters. | Schedules & alerts combined several types of work. A user encounters Check a metric, Monitor, Review alerts and Edit in Monitors. The monitor form supports approved metrics, SQL and six condition types. |

The query grouped three inline amounts by two regions on both platforms. Both returned 45 and 30 in the same order. Databricks displayed 1.763 s runtime and attributed 77.8% of measured operator time to shuffle and 22.2% to grouping. Pramanyx displayed 1.0 s overall, 122 ms engine time and one 2 ms BigQuery stage. These counters have different boundaries. The percentages describe measured operator work only. No speed ranking follows from one run on different engines.

## Recommended order

1. **Make saved queries findable.** Add Saved queries just below Query History, preserving the requested adjacency with SQL Editor. Reuse the saved-query store and permission checks. Start on the current connection. Show owner, connection, schema, modified time and preview. Let the user open an unexecuted draft. First test two identically named queries on different connections.
2. **Use the Apps list as the common pattern.** Apply search, relevant filters, previews and consistent primary actions to saved queries, agents and alerts. Add Dashboard as a search synonym for Apps. Offer a direct Ask action in analyst search results while keeping configuration in Agent Ops. A reader should reach an authorized conversation without entering administration.
3. **Make scope obvious before Run.** Show connection and schema together beside Run, including with the table pane hidden. Put save state and scheduling next to the query title. Keep the one-click profile and manual execution requirement.
4. **Explain where time went.** Show the largest measured cost, its share of measured work and the time outside measured stages. Report what the engine actually supplies. Link the observation to its stage or operator. Never attribute all elapsed time to a single measurement. Keep How calculated alongside the evidence.
5. **Reduce orientation work.** Put Continue working first for returning users, reserve demo prompts for first use, and distinguish recent asset, conversation and execution history. Add recently used, qualified tables to Catalog and show compact field types on Overview. Preserve field links, grain and ownership.
6. **Make attention states actionable.** Separate an old last-run error from an overdue or currently failing automation. Show last attempted time, next eligible run and a read-only diagnosis link. In this session Dispatch promise watch and Units Sold showed failed last runs 44 and 17 days earlier. Units Sold also showed due now. No tests were sent or schedules changed.

This was a single guided walkthrough using existing accounts. Different table contents and suggestion history affect the paths. It is not a measured study of first-time users. Repeat with newcomers using matched workspaces before making completion-time claims.



## Follow-up implementation and verification

| Workflow | What changed | Evidence |
| --- | --- | --- |
| Return to SQL | Saved queries follows Query History. Search, preview and open a separate SQL draft in the selected connection. | Two legacy queries in Workspace and none on theLook in Chrome. Isolated tests cover identical names, owners, parameters and schemas across sources. Existing records without metadata show unknown owner and unspecified schema. |
| Find an analyst | Search for a dashboard to reach Apps. Ask opens a conversation with an enabled analyst from the current connection’s private directory. Agents and schedules have filters and previews. | Chrome opened The Look Analyst directly. A reader test excludes Agent Ops from navigation. |
| Run deliberately | The editor shows connection and schema by Run. Scheduling and saved changes sit in the tab controls. | Opening a draft and reviewing a schedule did not execute either. The explicit test ran an aggregate over constants and returned 21 and 5. |
| Investigate elapsed time | The largest measured operator or stage links to the graph. Its denominator is measured work. New complete BigQuery plans also record engine time outside the union of stage intervals. | The test recorded 3 ms of stage work and 120 ms of engine time outside stages. Both values persisted through restart. Overlapping intervals are covered by a regression test. Incomplete or older plans show no estimate. |
| Resume work | Home leads with recent work for profiles with that widget. Separate filters distinguish assets, conversations and analyses. Catalog resolves recent keys against visible tables. | Chrome reopened the qualified orders table and jumped from its overview to the order ID field with its copy link. |
| Diagnose schedules | The inventory includes quiet scheduler checks and delivery claims when computing eligibility. Diagnosis separates past probe errors from current failures and overdue runs. | The read-only conditions both returned false. Dispatch had unchanged breach values. Units Sold read successfully and its backtest covered 195 days with a 29-day settling window. |

The Dispatch error came from a missing ontology in November. Units Sold timed out reaching Google sign-in in December. Monitor job submission now uses shorter retry budgets. The original failures remain in history. A quiet scheduler check does not certify delivery. No delivery was requested during verification, and neither watch was rescheduled.
