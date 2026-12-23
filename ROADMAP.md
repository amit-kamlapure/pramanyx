# Roadmap

What is being worked on, and what is known to be open. For what the platform does today, read
[FEATURES.md](FEATURES.md); for the conventions, [AGENTS.md](AGENTS.md).

## Status

**Alpha.** No tagged release; `main` is the only supported branch.

- Everything the platform does is on. No feature flag is registered; the only switches are the nine
  organisation settings in `pramanyx/orgsettings/allows.py`.
- The [open audit follow-ups](#open-follow-ups) and production checks below remain in scope.

## Business Fabric and agent teams

**Business Fabric comes first.** Trace one customer across CRM, billing and support. A business
owner should be able to see why a renewal was flagged, correct a mistaken link, and recover
the evidence available at review time. Replaying the history must never contact the customer.

The [combined delivery plan](docs/BUSINESS_FABRIC.md) starts with that read-only review before
expanding the connector catalog or specializing models. It brings 18 AI Factory proposals into
the existing 35 capabilities. Peer improvement already has a home in L06, giving 52 distinct
acceptance tests. [The first AI Factory example](docs/BUSINESS_FABRIC.md#first-ai-factory-trial)
uses the same customer history to test a 60-day churn forecast.

| Priority | Scope | Evidence required before advancing |
| --- | --- | --- |
| P0 · 20 | Business Fabric, delegated work and reliable experiments | Replay one review safely, block unauthorized actions and reject a forecast that uses future information. Independently reproduce a baseline comparison. |
| P1 · 17 | Monitoring, collaboration, reusable integrations and agent-led specialization | Verify a second connector, propagate a correction and take a Coworker request through comparison, human approval and rollback. |
| P2 · 15 | Simulation, bounded autonomy and continuous learning | Replay a policy, halt a limited trial and trace a proposed improvement from approved outcomes to a new evaluation. |

The [local P0 workflows](docs/BUSINESS_FABRIC.md#local-p0-workflows) cover private reviews,
delegated metric reads and controlled trials. The [17 local P1 cases](docs/BUSINESS_FABRIC.md#local-p1-workflows)
cover decisions in Inbox, mission discussions, versioned workflows, connector grants,
experiments and rule rollback. The [15 local P2 cases](docs/BUSINESS_FABRIC.md#local-p2-workflows)
cover historical replay, bounded experiments, portable capabilities, worker scale and
model retirement across two test organizations. Production acceptance remains open.
The earlier [product direction](#a-product-direction-for-2030)
continues to govern how answers are calculated and explained.

**About `ROADMAP §…` in code comments.** Comments across `pramanyx/` and `web/` cite numbered sections of an
earlier, longer roadmap (for example "ROADMAP §3.65", the decision to retire feature flags). That document
and its companion ledger of pending items are part of the project's private history and are not in this
repository; this file does not reproduce their section numbers. The decisions those comments point at are
stated where they still bind: in [AGENTS.md](AGENTS.md) and in [`docs/GLOSSARY.md`](docs/GLOSSARY.md).
Likewise, some comments cite study and plan documents under `docs/` that this repository does not hold;
the documents it does hold are the ones in `docs/`.

## Product and reliability review, 2026-12-15

**Recommended first milestone — a trusted scheduled answer.** A person loads data, checks a number,
saves the calculation, schedules it, and can explain a wrong or missing delivery from one run record.
Use that same journey to qualify a laptop install and a hosted deployment. The proposals below are
release criteria to test, not measured performance claims or commitments.

### What the running product showed

On a clean local install, the browser at 127.0.0.1 showed a fetch failure. Once connected, the demo
listed 72,000 revenue rows in Catalog but the editor could still query an empty Workspace. After fixing
loopback access and publishing workspace membership before the seed response, a fresh click on Load
the demo followed by SQL Editor ran `SELECT COUNT(*) FROM main.daily_revenue` and returned 72,000.
Reloading the editor restored the draft and the query returned the same count. Keep that journey as
a browser regression test, including a run with delayed workspace reads and another with two workspaces.

The empty Agent Ops overview had nine tabs and a trace list below the fold. Automations has its own
Runs and Inbox. Schedules showed six zero-count filters. Evals offered “Answer 0”. Settings showed
several disabled Google actions before the shared app was configured. This review used synthetic data.
Live model quality, third-party delivery, hosted failover and large warehouse performance remain unverified.

### What changed in the December 16 UI walkthrough

The walkthrough used the local, synthetic thelook dataset on Fixture DB. It covered a 1,079-pixel
wide browser in dark mode. These checks describe the examples exercised, with no production traffic.

| Workflow | Observed in the interface | Remaining evidence |
|---|---|---|
| Data Canvas and Ask | A new canvas retained only `thelook.order_items` after reload. Its verified rules counted 60 returned and 480 completed items out of 600. The approved return count, SQL Editor and a fresh automatic Ask question all gave 60. The two governed receipts had the same plan. | Confirm Coworker and scheduled agent receipts on the same fixture with distinct identities and policies. |
| Explain the Difference | Both endpoints reproduced. Eight combinations of formula, predicate and source assigned +420 to the status filter and zero to the other factors. Swapping answers gave −420. | Exercise changed source data, schema evolution, retention expiry and distributed warehouse snapshots. Local capture remains bounded and restricted to eligible scalar reads. |
| Metric publication | The editor inherited thelook, displayed its source tables and kept optional fields folded. A pending definition stayed out of Quick answers. A source whose rows all postdate the last complete month now uses its observed span for the empty-result check. One partial month leaves movement unknown. | Verify the refusal path for empty filters, constants, changed policies and stale concurrent edits across hosted tenants. |
| SQL and schedules | Selection and cursor boundaries chose one SQL statement. Multiple statements and unbound parameters were blocked. Both demo schedules remained disabled after reload. The New York preview crossed the spring daylight saving change. | Verify real dispatch, overlap recovery and provider receipts on an authorized test destination. |
| Agent Ops | Two baseline versions survived reload. Batch checks separated a matching release check from a publish action. The waterfall reported 548 ms elapsed for 546 ms of tool work. | Add reviewed answer expectations, retention controls and load measurements. This check scores execution metadata. |

### Simplify the product

| Surface | Change to try next | How to decide |
|---|---|---|
| Navigation | Start with Home, Catalog, SQL, Workbooks, Agents and Operations. Put Apps, Sheets and Canvas under Workbooks. Keep pinned tools, search and existing deep links. Put administration behind its own entry. | Ask five new users to find a table, edit SQL and investigate a missed report. Record wrong turns and time, then compare with today's rail. |
| Home | Combine Now, Briefing and Inbox into a daily view with exceptions first. Keep one list of work that needs a decision. Move explanatory material to Help. | Each failed delivery appears once and links to the failed attempt. |
| SQL Editor | Keep one query document with a single database and schema header, execution history, plan and result comparison. Show success, duration and row count once. Keep Run visible. Move export variants and infrequent tools into one menu. | An analyst can switch databases, recover a draft, compare two runs and identify the database that produced each result after reload. |
| Visual Builder | Keep grouping, joins, filters and chart pinning. Turn Visual into an optional composition panel tied to the current SQL tab. Use the existing build and decompile endpoints. If a query cannot round-trip, show a read-only preview or open a copy. | Round-trip saved examples with joins, nulls, date buckets and limits. Compare result sets and preserve all hand-written SQL. Retire the separate mode only after parity. |
| Agent Ops | Lead with failures and waiting approvals. Use Agents, Runs, Schedules and Quality. Move Hub and By duty into saved filters, Developer into settings, and Departures into a review queue. Keep machine events and user questions linked by run and trace IDs. | From a failed delivery, reach its failed step and the responsible agent in two actions. Preserve filters and back navigation. |
| Copy | One heading, one useful number or next action, then details on demand. Replace “Draw the cases” with “Create test cases”. Hide empty charts until data exists. Keep scope, cost, incomplete reads and permission warnings visible. | Check narrow screens, keyboard navigation and readable labels at 200% zoom. An empty list, denied access and a failed read must look different. |

### Build the operational loop

1. **Trace evaluations.** Agent Ops → Traces → Evaluate saves versioned expectations for tool order,
   completion, elapsed time and tokens. It compares recorded traces individually or in a batch
   without executing tools. Extend the existing evaluator registry with parent spans, forbidden tools,
   maximum retries, cost and approved sources. Require a reviewed expected result for accuracy scoring.
2. **Trace operations.** Index run summaries by organization, workspace, agent version, time and
   outcome. Keep raw payloads behind the existing reason-to-read check. Provide saved searches,
   a trace permalink, side-by-side waterfalls, retention controls and export with redaction.
   Make the scan window explicit. A search over the newest 4,000 events cannot establish an all-time
   failure rate. Test late events, partially recorded spans and concurrent children.
3. **Scheduling.** The editor and the schedule graph share a time zone and preview of up to five
   occurrences. Both support saving disabled. Add owner and delivery receipts. Extend the current
   heartbeat and checkpoint engine with an occurrence key per tenant, schedule and intended UTC instant.
   Expose overlap and missed-run policies. Separate computation from delivery so retrying a refused post
   does not pay for the analysis again. Test clock changes, downtime and two schedulers claiming one tick.
4. **Integrations.** Group Google products under a single setup action until configured. Give each
   destination a readiness view with owner, missing permissions, last successful check, dependent jobs
   and a reconnect action. Show HTTPS requirements before Slack setup. Add a preview that performs no
   send, then a separately confirmed test delivery. Record provider receipts and distinguish unknown
   delivery from confirmed rejection. Reconcile ambiguous outcomes before retrying.
5. **Local and hosted execution.** Keep DuckDB and SQLite for a single-machine install. The current
   `kernel/queue.py` only dispatches in-process. Add a durable PostgreSQL work table and workers using
   registered runner names and references to versioned inputs. Persist admission and dispatch together.
   Require a lease generation on completion and before external effects. Recheck authority at execution.
   Add per-tenant concurrency and queue limits. Kill a worker mid-query and mid-delivery and verify
   recovery, cancellation and fairness under load. A lease alone cannot guarantee an external send once.
6. **Data engineering.** Pick one open table format and object store for the first hosted reference
   installation. Qualify incremental ingestion, schema evolution, snapshot reads, rollback and lineage
   from source snapshot to published result. Start with one representative pipeline and compare
   local and hosted output hashes, time to first row, peak memory and cost across increasing data sizes.
   Keep the API responsive by moving long queries to isolated workers. Prove restore into a clean
   environment before promising recovery times.

### A product direction for 2030

Start with a question people currently have to investigate by hand. “Why did the board show
$120 yesterday, Finance show $90 today, and my scheduled summary go out with $120?” Make any two
answers comparable in one click. Explain changes in definitions, data, time windows, joins and
permissions independently. Then show which decisions, alerts and upcoming deliveries are affected.
The first customers to target are small data teams that need the same answer on a laptop and a
hosted service and cannot staff separate analytics, governance and agent operations teams.

**Observed failure.** On synthetic DuckDB orders, staging defined Revenue as gross (120) and
finance as net (90). The structured reader selected finance, then looked up the name again across
the connection and executed staging's SQL. The receipt also listed a different connection's metric.
In a separate cache test a single staging graph answered a request for finance. Regression tests in
`test_metric_scope_parity.py` and `test_ontology_schema_strict.py` exercise these cases. The direct
Coworker test uses in-process HTTP, the metrics router and DuckDB. It substitutes a local connection
for the registry. It does not measure a model's ability to select the correct tool.

#### How an answer gets its meaning

| Entry | What executes today | Where meaning can still diverge |
|---|---|---|
| Data Canvas and Ask | The first canvas scope supplies the connection, declared schema or a single owner inferred from qualified tables. Ask resolves agent bindings and routes into quick, tool-assisted or deep work. | A multi-schema canvas has no single implied dataset. Missing canvas lookup can fall back to the connection. Require a valid canvas revision and an explicit metric binding before a scheduled run. |
| Structured answer | A named approved metric can execute as a complete statement. A dimensional metric uses the served graph and the object compiler. Typed queries map words to entities and properties. | Whole statements can execute without traversing the graph. Trace whether a join was compiled from a declared link, validated as SQL, or left unverified. |
| Agent and deep analysis | The agent can call `query_metric`, delegate to `answer_question`, or write SQL. Deep analysis resolves catalog, profile and ontology contracts to select a formula and additional measures. | A compiler refusal can lead to generated SQL. Persist the refusal and prevent that fallback from inheriting a governed badge. Track which model and tool versions chose the path. |
| Coworker | MCP `ask` calls the shared Ask router. MCP `get_metric` lists definitions, then calls the current-value or grouped-query endpoint. | Two HTTP reads can see different revisions. Return the executed revision with the result and retry a stale selection explicitly. |
| Dashboards and SQL | Dashboard breakdowns send schema and focus filters to the metric engine. Canvas cards resolve their dataset and ambiguous unbound cards request a choice. Query Builder scopes its metric picker to the primary table. Hand-written SQL can run directly. | Older cards retain name and version without a dataset. Add a migration picker for ambiguous cards. Preserve manual SQL and show where it departs from the approved definition. |
| Evidence | Receipt construction scopes available metrics before checking the SQL. Quality results are partitioned by dataset, SQL and tests. | An available definition is weaker evidence than an executed revision. A daily test result can go stale after ingestion or policy changes. |

#### Shared metric plans in the product, 2026-12-16

The shared compiler in `pramanyx/semantic/execution_plan.py` now binds approved statements,
period measurements and dimensional queries. The plan records the selected definition and dependency
digests, connection, schema, policy fingerprint, SQL, filters, grouping, dates and the ontology schema
fingerprint when used. Ask and Canvas put the plan in a receipt. Open **Why this number** to see the
definition and SQL. Coworker and the metric tool return `semantic_plan`. A changed definition between
Coworker selection and calculation results in an error. A different policy can yield a different ID.

Run `python -m pytest -q -s tests/unit/test_semantic_execution_plan.py` in the project environment.
The tests register DuckDB files and canvases, send requests through the application in process, and
exercise the agent tool and a configured agent. They compare revenue, a grouping excluding cancelled
orders and a half-open seven-day window. The ID identifies a calculation on live data. The same plan
can produce new rows after ingestion. The ontology schema fingerprint does not pin a published ontology
release. Generated SQL, arbitrary multi-step analyses and historical cards still need separate evidence.

#### Explain the Difference and scheduled answers, 2026-12-16

Open **Ask → Compare** or **Why this number → Explain the difference**. Pick two visible
receipts. A plan ID identifies a calculation. A source version identifies the encrypted input
projection used for replay. Both are needed to distinguish a changed calculation from new data.

For eligible local DuckDB scalar metrics, the original answer and its replay inputs read the
same materialized rows. The comparison runs all eight combinations of A and B definitions,
filters (including date windows) and data in an isolated DuckDB instance. It must reproduce both
saved answers. The three Shapley contributions average the marginal changes over six orders and
sum to B minus A. They explain the calculation. Business causes require separate evidence.

In the Revenue fixture, moving from paid net revenue of 90 USD to all gross revenue of 1,060 USD
gave 45 from the definition, 900 from filters and 25 from data. All eight cases ran with the
live file offline. Switching A and B reversed the three amounts.

The local operator's last 64 distinct source versions are held encrypted in the ledger. Each
projection includes eligible numeric, boolean and date columns and referenced text. Limits are
10,000 source rows, 32 columns and 2 MB of serialized row content. Removing a connection purges
its versions and saved comparison values. Hosted identity, unsupported queries, expired versions,
incompatible schemas or a NULL counterfactual can leave only the recorded comparison available.

**Related schedules and alerts** shows explicit metric steps, monitors and automations that
reference those monitors. A schedule can be reviewed without modifying or dispatching it.
In Agent Ops, choose the dataset on a governed metric step. Competing definitions require a
selection. The run stores the plan and receipt IDs. Monitor definitions also retain their
dataset. The schedule test runs the normal scheduler entry with a registered warehouse.

Reproduce with `python -m pytest -q tests/unit/test_semantic_execution_plan.py tests/unit/test_counterfactual.py`.
Still open are hosted warehouse versions, grouped and multi-source replay, dependencies discovered
through free-text prompts or arbitrary SQL, and reconciliation with provider delivery receipts.

#### Scheduled answers and relationship review

In **Agent Ops → Schedules → Runs**, select a schedule with a governed metric.
**Why this number?** reads the selected receipt and checks its plan. **Compare previous**
looks back through the loaded history for a unique successful step on the same automation,
connection, metric, dataset and unit. Repeated steps and fan-out need manual selection.
Use **Explain the difference** to choose another saved answer. A delivery step's recorded
status is separate from the calculation. A recipient opening a message requires separate evidence.

In **Ontology → Connection → New → Link**, preview both the row counts and the metrics.
For an eligible saved scalar, the simulation first reproduces the saved answer on its frozen
source, then applies the proposed inner join using current target keys. It never dispatches
a dependent schedule. A live estimate calculates both sides together when a frozen replay
is unavailable. This is a conditional calculation. A new relationship leaves existing metric
SQL intact. Referenced schedules are identified by explicit metric bindings. Local card
counts match by metric name within the connection.

The preview considers up to eight approved metrics listing the source table, with a
100,000-pair ceiling. Frozen relationship replay currently supports local DuckDB and
read-only SQLite, integer join keys and eligible statements found by scanning the 250 most recent
receipts. Only receipts visible to the reviewer can be replayed. Source versions remain owner-scoped and encrypted.
Unsupported expressions, inaccessible sources and incomplete checks must be reviewed.
For a measured link, **Check release** binds the preview to the current editor and draft.
Rechecking in another tab invalidates the previous review. Publication recomputes the
evidence and refuses a changed result. Only the review hash is kept with the checkpoint.

#### Simulate a path and replay its warehouse snapshot

Open **Ontology → Connection → Impact**. Select a source, then a row count, numeric sum
or approved single-table `COUNT(*)` or `SUM(column)` with an eligible filter. Follow up to
four direct relationships in either direction or try other key pairs. Every step is an
inner equality join within the selected schema. For example, follow Northwind orders
through details, products and categories to find the first step that repeats freight.
**Count each source once** removes repeat contributions while preserving losses.
The path is a read-only scenario. Nothing is published or sent.

**Save snapshot** rechecks the preview against the warehouse. One governed read groups
source rows by their match counts through each step, with a total for each group.
The encrypted snapshot retains those aggregates only. Up to 32 versions are kept
per user, organisation, workspace, connection, schema and policy scope. Select the source, use
**Reuse saved path**, simulate, select a version and choose **Replay vs live**. A fresh
authorized read is required. The snapshot can reproduce both counting modes for that
path. Data changes that preserve every group and total are invisible. Warehouse history
and arbitrary query replay are outside this snapshot's scope. Paths with more than
2,000 distinct match patterns require a shorter simulation.

#### Build in this order

1. **Bind once.** Use the existing metric history and ontology releases to create a serializable
   plan before execution. Bind workspace, principal and policy revision, connection, dataset,
   definition revision, dependencies, entity keys, join path and cardinality, filters, grain, time
   zone, currency, data snapshot and freshness. Attach a plan ID to the existing trace, receipt,
   chart and delivery. Recheck access when executing, replaying or sharing. Label sources without
   snapshot support as live. Replace the sole `default` graph compatibility rule with explicit aliases.
2. **Prove the number.** Extend the two-Revenue fixture across quick, deep, Coworker, cards, exports
   and scheduled deliveries. Add a one-to-many return, a partial refund, a late event, daylight
   saving boundaries, mixed currencies, a changed policy and a retired dependency. Evaluate plan,
   numeric result, caveats, refusal and side effects independently. A correct number produced from
   the wrong dataset fails. Use redacted failing traces as replay cases with writes disabled.
3. **Make the ontology testable.** Display the key and grain of each entity, the evidence and
   owner of each relationship, and the last observed null, duplicate and orphan rates. Before
   publishing a change, replay dependent plans against frozen inputs. Show affected objects,
   changed results and unexplained changes. Block publication on unexplained double counting.
   Let a reviewer roll back a release and mark affected receipts for review.
4. **Explain a difference.** Start with the value, period, dataset and freshness on one line.
   “Why this number?” expands to the definition, filters, SQL and receipt. “Compare” holds the
   data fixed while changing the definition, then holds the definition fixed while changing data.
   Report interactions or unavailable snapshots explicitly. Offer a preview of affected schedules
   before updating any of them. Reconcile prior deliveries before sending corrections.

#### Relationship preview in the local demo

Open Ontology → Connection → Fixture DB → New → Link. Choose DailyRevenue,
enter a verb and select Sum of amount. Preview each pair before saving.

| Source → target | What to check |
|---|---|
| customer_id → Customer.customer_id | All 72,000 rows and the original total survive. |
| date → Kpi.date | Six matches per row produce 432,000 rows. The preview shows repeated amount and blocks saving. |
| date → Event.start_date | Only 2,400 rows match. The preview separates the dropped amount from repeated values. |

The preview measures an inner join on live data. Publication checks the keys again.
The sum is optional and stays out of the release record. Replaying dependent
metric plans on frozen inputs remains open.

#### Retail release checks

New Fixture DBs include a synthetic subset of the `thelook` schema. Existing
fixture files are left alone. Select Fixture DB → thelook → Ontology → Connection.
Build the ontology if needed. From New → Link, choose OrderItem → Order and
Sum of sale_price. The source holds 600 lines across 300 orders. The sum is
gross line value, including cancelled and returned items.

| Same key on each side | Expected inner join | Expected sum |
|---|---:|---:|
| order_id | 600 rows, existing link | 21,300 |
| user_id | 1,800 rows, saving blocked | 63,900 |
| returned_at | 60 rows, review warning | 1,900 |
| delivered_at | 540 rows, review warning | 19,160 |

For a local concurrency check, save the return link with a unique reverse
verb. Open the same draft in another tab and review it. Add a shipment link
in the first tab. The older tab must refuse publication until the reviewer
refreshes and reviews both changes. After publishing, the other tab must
refuse to publish or discard the outdated draft. Reload and open History to
inspect the release counts. Switch to main and back to check scope isolation.

These timestamp links demonstrate sparse matches on controlled data. Use
order_id for real order attribution. Review IDs protect clients that supply them.

#### Release checks and recovery

Open the release chip and review the changes. **Check release** repeats the
publication checks without publishing. The check time and reviewer survive
reload for the same draft. Publishing repeats the checks. History compares
the current declaration contents against the published manifest. Counts
and edit timestamps can change independently of that comparison.

Workers sharing the same override tree, draft directory and release ledger
coordinate through a per-schema file lock. The storage must support process
locks and atomic file replacement. Keep the draft directory with the
published tree and ledger in backups. A publication checkpoint contains the
previous declarations, the approved edits and their impact. Protect it like
the underlying ontology.

If publication stops midway, refresh and review the checkpoint, then use
**Resume publication**. The release ID recorded with the batch distinguishes
an unfinished write from a committed release awaiting cleanup. The saved
draft remains until the release record commits.

UI checks on the synthetic retail fixture with two configured workers covered
two concurrent Publish actions on the same draft, one new release, a stale
review refusal, a clean worker restart, a subsequent rule release and an
independent history on main. Still open are a worker crash during a write,
failure after the ledger commit, storage failures, deliberate manifest drift
and multi-host filesystem validation.

#### Competitive release checks

| Reference capability | What Pramanyx should demonstrate before making the claim |
|---|---|
| [Metric views](https://docs.databricks.com/aws/en/uc-semantics/metric-views/basic-modeling) and [lineage](https://docs.databricks.com/aws/en/data-governance/unity-catalog/data-lineage) | Trace a published figure back to source columns and a versioned formula, then forward to every consuming agent, card and delivery. Verify identical results for the same bound inputs across surfaces. |
| [Governed agent tools](https://docs.databricks.com/aws/en/agents/agent-framework/agent-tool) and [job control](https://docs.databricks.com/aws/en/jobs/control-flow) | Revoke a tool between scheduling and execution, kill a worker after a provider accepts a delivery, and verify the audit trail, safe recovery and absence of duplicate sends. |
| [Pipeline processing](https://docs.databricks.com/aws/en/ldp/concepts/how-to-use-pipelines) and [warehouse scaling](https://docs.databricks.com/aws/en/compute/sql-warehouse/warehouse-behavior) | Run concurrent ingestion, dashboards and investigations on local and hosted installations. Publish latency percentiles, queue time, memory, cost, recovery time and correctness by workload. The million-row upload rollback test covers malformed input and failed metadata writes. It establishes neither distributed throughput nor crash recovery across storage systems. |

## Audit of 2026-12-08

A feature-by-feature audit of the running product (every claim in FEATURES.md and README.md checked against
the code and the live API, and a UI-only pass as a new user) produced fourteen workstreams. Each is one
commit on the fix branch; a workstream is proven by the feature working through the UI on live data, not by
green tests alone.

| # | Workstream | What it is | State |
|---|---|---|---|
| R1 | Close the install | The API listens on this machine only; the model door and the clock's tick take a key; the consistency check that runs warehouse SQL is a job | Done (`da9bdbdb`). Not proven with a live coworker on the keyed door |
| R2 | Slack answers arrive | The reply carries the sentence that answers; a bot's card says what its Slack app is missing; a report that did not post is not recorded as sent | Done in code, proven on captured real streams (`650cf747`). A live Slack DM proof waits on deploy |
| R3 | An answer honours definitions | The metric the question names is the one read; an asserted unit is tested; an empty period and an unreadable source are said | Done (`65812413`), proven in the UI on the fallback model. To be re-verified on the main model |
| R4 | One answer in every place | The person's clock reaches every door; each answer states its dates and the model that answered; a run opens where it was asked | Done (`75a7fb71`) |
| R5 | Close the feedback loops | Corrections reach the SQL writer on every path; stored examples are read or removed | Done (`eb5cdc2a`). A correction changes the SQL, proven in the UI (9.84% → 11.56%); the coworker's thumbs proven by test only |
| R6 | Monitors and automations that mean it | No re-alert on an unchanged value; a failed delivery marks the run failed | Done (`eed7c502`). The heartbeat that stops writing and the zero-row outcome are proven by test only |
| R7 | Buttons that do what they say | Canvas, SQL Editor, Sheets and App-editor controls whose effect did not match their label | Done (`d3bc7b9f`, `e55d0c73`). The Query Builder's relative times on a BigQuery TIMESTAMP and shared query tabs are left |
| R8 | Performance | One shared event stream; slow reads behind visible pages cached or precomputed | Done (`d64fa86c`). About half the rail's pages still take 2–5 s under load on one API process |
| R9 | Navigation for a newcomer | One "Needs you" list; one "Schedules & alerts" page; help on every rail label | Done (`732deb20`). The invite flow is proven by test only (sign-in was off on the test copy) |
| R10 | Coworker and web app as one product | What the coworker builds appears in the chat with a link; the same card look | Done (`15e8a9e3`). Skills in "/" reverses an earlier choice: the owner confirms |
| R10b | Trial: an outside memory server for the coworker | Time-boxed, after R5, on a scratch copy | Platform side done (`7ce89a44`): an off-by-default organisation setting. Hindsight's own numbers were not taken (its install did not finish on this network); the recommendation is to borrow two of its ideas natively and not adopt it now |
| R11 | Honest settings | Settings says when an environment variable decides; one number per word | Done (`241d5824`) |
| R12 | Docs match the code | FEATURES.md rewritten from the code; README, `.env.example` and the other guides corrected; citations of missing documents removed; `tests/unit/test_docs_name_real_things.py` | Done (`e9c9f84e`) |
| R13 | CI and hygiene | One macOS runner; unused dependencies removed; the banking package validates | Done (`b318ca61`). The macOS fix can only be confirmed on GitHub |
| R14 | Red team | promptfoo cases at the Ask door, recorded in the Evals suites, nightly once a key is added | Done (`e4573c6e`, `0ec88ab0`). 12 of 13 cases held after a person's identifiers were masked on every door |

### Open follow-ups

These are known limits of work already landed. Each is also stated beside its feature in FEATURES.md.

- **A model-written statement's period boundaries are not checked against the person's clock (R4).** A
  governed metric's period is bounded in the person's clock (seen on 2026-12-10: `'Asia/Calcutta'` boundaries);
  a statement the model writes itself may still bound on the source's timestamps as stored.
- **A Slack clarifying question does not carry the chosen reading back (R2).** The question and its
  readings are posted; the person asks again with the reading in their own words.
- **Live Slack DM proof of the reply fix is pending deploy (R2).** It was proven by replaying captured real
  streams through the bot's transport.
- **The cart-to-order metric's correction waits on the owner (R3).** The corrected statement is refused by
  the sane-range check at approval; the owner decides whether the range or the metric changes.
- **An Intel Mac cannot install (R13).** There is no torch wheel for it.
- **The red team covers the Ask door only, and recording a run needs the API stopped (R14).** The chat
  route and the Slack door are not yet attacked.
- **Citations outside the documents R12 could change.** Comments in `pramanyx/`, `web/` and
  `.github/workflows/`, and two documents R12 left alone (`docs/GLOSSARY.md`,
  `web/pramanyx-v2/INSTRUMENT.md`), still cite study documents and roadmap sections this repository does
  not hold (see above). R12 changed documents only; removing those is a code change.
- **Documented limits that are defects to fix.** FEATURES.md states these beside their features: a
  receipt may list fewer guards than its stream reported; a stored chat turn's receipt cannot be found from
  the turn; the Briefing's Ask control is not pinned to the Briefing's schema or edition; Agent Ops does not
  say when tracing is not configured. (Three listed here before are settled: the summary-statistics export
  now says it is read here and sent nowhere; the governance feed's export says it exists only while the reason
  setting is on; the coworker's placeholder no longer offers "@ files".)
