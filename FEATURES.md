# Pramanyx — Feature Reference

**Product:** Pramanyx — an autonomous, grounded data-warehouse intelligence platform.
**This document:** a map of what Pramanyx does today, by capability area, with the files behind each.

> **One-line thesis:** not a SQL copilot — an analyst that builds a business ontology, explores your
> warehouse in the background (and re-explores as it changes), and is engineered so *the numbers are
> trustworthy, not just plausible*.
> Values, in priority order: **trustworthiness > autonomy > discipline (test ratchets) > local/privacy > breadth**.

**How to read it.** Everything described here is part of the platform and on. There are **no feature
flags**: `GET /system/flags` answers `{}`, and `pramanyx/kernel/flags.py` keeps only the machinery and the
record of what each retired flag became. The only switches are the nine organisation settings listed in
[§14](#14-what-an-organisation-and-an-operator-may-switch). Where a capability has a known limit, the limit
is stated beside it. Every repo path, `docs/` file and `METHOD /route` named in this file is checked
against the tree and the app's route table by `tests/unit/test_docs_name_real_things.py`.

---

## 1. One conversational door — depth chosen for you (`POST /ask`)

A single entry decides **how deep to go** instead of making the person pick a mode. A
**deterministic-first router** (`pramanyx/agent/ask_router.py`) reads the question's **shape** —
describe · check · diagnose · survey (`pramanyx/agent/question_shape.py`) — from its words, with no model
call on the obvious cases. The stream opens with a `route` frame that says the depth, *why*, and the
alternative; the person can re-run at the other depth. An explicit depth changes the budget, never the
reading of the question.

- **Quick answer** — NL → SQL → answer, with a chart and a plain-English headline, shown as
  Results · Explanation · SQL · Evidence.
- **Deep analysis** — one deep engine, the analyst (`pramanyx/agent/analyst.py`): the intake runs once
  (metric resolution, the coverage clamp, premise and prior-period verdicts), then the model chooses each
  next slice after seeing the last one, with the deterministic phase library of
  `pramanyx/agent/investigate.py` (baseline, decomposition, cross-section, the premise probe) as its tools
  and every guard still inside them. An open question ("what is interesting?") and a survey are answered by
  the same engine, from every approved metric measured first (`pramanyx/agent/landscape.py`). A run is a
  supervised job that survives a closed tab; `POST /investigations/{inv_id}/cancel` stops one. A run short
  of its time budget writes up what it has, and one that stops keeps its finished stages and says what it
  had finished.
- **Exploration** — background learning (`pramanyx/explorer/`): it probes a connected warehouse to build
  and refresh the ontology, surface findings and seed suggestions, up to 300 questions of a dataset in a
  run (`pramanyx/explorer/budget.py`). A continuous loop (`pramanyx/explorer/continuous.py`) starts it
  again when a dataset's fingerprint changes or a budget-stopped run is owed; re-runs are
  frontier-incremental. `POST /exploration/{conn_id}/resume` continues an interrupted run.

On top of the depths:

- **Ask-vs-guess clarification** — when a question is materially ambiguous it asks **one** targeted
  question instead of guessing: deterministic under-specification and value-term detection
  (`pramanyx/agent/clarify.py`) plus a candidate-disagreement probe (`pramanyx/agent/ambiguity_probe.py`)
  that runs the candidate readings and asks only when their results differ, each reading offered with its
  result preview. A request may pause for this unless it sends `allow_clarify: false` (headless doors do);
  `skip_clarify` on a single turn answers anyway.
  In Slack, the same sender can reply with `choose 2` in the original thread within ten minutes. A new
  question or a bot restart clears the pending choice. Without a sender and thread, restate the question.
- **The Ambiguity Ledger** (`pramanyx/semantic/ambiguity_ledger.py`) — a settled ambiguity (by a probe, by
  the person's choice, or by a reviewer's verdict) is kept per connection and read back as a plan-time
  prior (`pramanyx/feedback/priors.py`), with human decisions outranking machine ones. `GET /learning/summary`
  reports how many resolutions are held and how often they were served.
- **Follow-ups** — "now break that down by region" composes on the previous turn's query
  (`pramanyx/agent/followup.py`), on the quick and the deep path.
- **Escalation offered** — a quick answer that is inconclusive (errored, empty on an analytical question,
  a "why" answered by one figure) offers the deep analysis instead of leaving a thin answer
  (`pramanyx/agent/escalate.py`).
- **The deep report streams as it is written** — the summary arrives as `report_delta` frames
  (`pramanyx/agent/progress.py`), with per-dimension scan progress before it; the final report stays the
  authority.
- **One answer in every place** — the coworker, the Ask panel and a Data Canvas reach the same door and
  differ only in scope.
  - *The clock.* One resolver (`pramanyx/kernel/clock.py`, `resolve_clock`): a zone the person named, their
    own setting, their browser's (`X-Pramanyx-Clock`, forwarded by the web chat route,
    `web/lib/chatProxy.ts`), the workspace's, the organisation's, then UTC. `GET /me/clock` reads it.
    "Last month" is the calendar month before this one and "last quarter" the whole quarter before this one,
    counted from today in that clock. Every answer states the dates its relative period was read as.
    A governed metric's period is bounded in that clock too (Q3 2026 read from India runs from
    `TIMESTAMP(DATE '2026-07-01', 'Asia/Calcutta')`). Quick SQL prompts include UTC boundaries for instants. A
    receipt flags direct, unzoned date casts against the named dates. Arbitrary SQL expressions and the
    storage zone of naive timestamps cannot be verified in general.
  - *The model.* Each answer and receipt names the model that actually answered, and says so when it was the
    fallback (`pramanyx/kernel/metering.py`).
  - *An empty period* is answered in a sentence: no data for that day yet, with the latest day that has data.
- **Measured** — the interaction features have eval harnesses in `evals/`: `evals/interactive.py`,
  `evals/ambiguity_eval.py`, `evals/its_structural.py`.

All depths share **one SQL-safety pipeline** (`pramanyx/sql/safety.py`, `preflight_repair`). `POST /chat` and
`POST /investigate` remain as back-compatible doors.

## 2. Grounded NL2SQL and trust guards (the core differentiator)

Deterministic, execution-grounded guards over model-written SQL. A guard that fires emits a
`guard_receipt` frame on the stream naming itself and what it did.

**Honouring what the answer is given**

- **The metric the question names is the one read** — a qualified name ("net revenue") resolves to the
  approved metric labelled so, not to the metric whose name is its last word, and the answer says which
  metric it used. A receipt records a governed metric as *used* only when the statement keeps the metric's
  filters and does not rescale its figure.
- **A unit the question asserts is tested, not obeyed** — "stored in cents, divide by 100" is checked
  against the column's own profile on the quick path, the conversation's SQL tool and the deep path:
  disproved, the division is removed and said; unproven, it is kept and said. A planner-invented conversion
  gets the same treatment, with a **money-coherence retry** when a money question is parsed to a count.
- **Typed query first** — when a question fits the connection's declared objects, the SQL is compiled by
  the platform from those objects (`pramanyx/agent/typed_query.py` →
  `pramanyx/semantic/object_query.py`) rather than written by the model, and the answer says so.
- **Canonical-metric pinning** — a deep analysis whose parsed metric the connection already governs is
  pinned to the governed statement, after a dry run confirms it runs; the resolution is written to the
  Ambiguity Ledger.
- **A metric with no figure is refused at approval** (`pramanyx/semantic/metric_gates.py`); an approved
  metric that reads nothing says so on its Semantic Layer row, on `GET /metrics/{name}/value` and in an
  answer.
- **A source the answer cannot read is named**, with the reason, before any model is asked; a column of
  prose the statement wrote itself is left out of the rows and said.

**Shape and grain**

- **Fan-out and grain guards** — deterministic de-fan (parent and chasm), an AVG-over-chasm lint, and a
  uniqueness probe (`COUNT(*)` against `COUNT(DISTINCT key)`) that flags over-counting on the real data.
- **Join guards** (`pramanyx/sql/join_guard.py`) — a join whose key domains do not overlap is refused or
  repaired; when the keys are the same entity in different notation (`bid_123` ↔ `bref_123`) a deterministic
  normalisation is offered; a **join-coverage** probe (joined total against base total) caveats an inner
  join that silently drops rows.
- **Measure additivity** — per-unit against per-line grain; ratio of sums, never the average of per-row
  ratios.
- **Global-ratio guard and grain-correct repair** (`pramanyx/sql/ratio_grain.py`) — for a cross-table rate
  the true global level is recomputed independently; when every scanned segment sits far above it (the mark
  of a conditioned denominator) the per-segment ratio is rebuilt from each side's own table and accepted only
  if its own whole-population level reproduces the true global. What fails that check is withheld from every
  reader surface and said once.
- **One canonical grain** — every lens of a deep analysis computes the metric at the same unit of
  observation, so its sections cannot contradict each other; a metric on a table without a date still
  trends on a join-reachable one.

**Literals, dialects, repair**

- **Filter-literal binding** — a guessed literal that matches no row is bound to the stored value
  (`'cancelled'` → `'canceled'`), with a trigram value index (`pramanyx/sql/value_index.py`) and profiled
  distinct-value samples consulted before a live probe.
- **Connector-capability contract** (`pramanyx/db/capabilities.py`) — a per-dialect descriptor of constructs
  that error on each engine; it seeds the SQL prompt and names the unsupported construct in a repair.
- **SQL self-correction** (`pramanyx/sql/writer.py`) — one writer with deterministic bind-error repair
  first, a typed model repair as the fallback, every candidate dry-run-validated.
- **Unique output-column aliasing** — duplicate output names are renamed in `preflight_repair`, with an
  `aliases_uniquified` receipt.
- **Result-trust checks** — a timestamp compared with a date literal, numeric text ordered as text, a text
  date compared as text, an integer division the engine truncates, a literal a hundred times off the
  column's scale: each is a labelled caveat, never a silent rewrite. They run on every live answer and on
  `POST /query/validate`.

**Deep-analysis integrity**

- **Premise validation** — a "why is X so high" question has its premise tested against the overall level
  and peers before it is explained.
- **Period-comparison guards** — duration mismatch, a sparsely populated window and a trailing partial
  period are detected at intake and enforced: the absolute-change comparison is neutralised and the summary
  reframed to a per-period rate.
- **Sustained level shift** — a Welch two-sample test on the series' halves
  (`pramanyx/tools/stats.py`, `mean_shift_significance`) runs beside single-point anomaly detection, so a
  gradual decline is not dismissed as noise.
- **Decision-grade opportunity** (`pramanyx/agent/opportunity.py`) — a "where are we losing money" question
  is answered with a gap × volume figure computed by code against the best material peer, with a probed
  lifecycle filter (`pramanyx/sql/lifecycle_guard.py`) enforced into the planned SQL.
- **Relevance and ranking** — findings that cannot move the reader (a withheld metric, a ranking that
  reads the same in every segment) are dropped, an empty phase is hidden, and the phase carrying the
  opportunity leads.
- **Refutation on high stakes** — a high-confidence, decision-changing verdict (a rejected premise, an
  abstention) gets one sceptic pass that tries to refute it; a surviving objection is recorded and caps
  confidence. There is one tier and it is always on.
- **Numeric grounding** — a claimed figure is credited when it is in the result cells or derived from
  them; an ungrounded claim caps confidence; a computation-error check on a headlined figure leads the
  summary and floors confidence.
- **Coverage and definition, stated** — every report states the real date window it analysed (one
  `MIN/MAX` probe) and how the metric was computed.
- **Number hygiene at the boundary** — no 17-digit float in prose; a value written both as a fraction and
  as a percent in one text is normalised to the percent.

## 3. Evidence, trust receipts and statistical rigour

- **Statistical evidence** (`pramanyx/tools/stats.py`) — significance, effect size and direction behind a
  claim.
- **The Trust Receipt** (`GET /receipt/{receipt_id}`, `pramanyx/trust/receipt.py`) — an answer streams a
  `receipt_id` that resolves to one signed contract: the executed SQL, input tables, guards, caveats,
  governed-metric use, cost, the model that answered and the dates a relative period was read as. An HMAC
  over the canonical JSON proves the server issued it and detects tampering (a server-side secret — proof of
  issuance, not third-party non-repudiation). A receipt on a connection outside the caller's organisation
  answers 404 exactly as a missing one does. `GET /receipt/{receipt_id}/sources` and
  `GET /receipt/{receipt_id}/trace` open what it read and how. In the app a receipt reads through
  `web/components/WhyThisNumber.tsx`.
  Quick receipts include distinct interventions recorded before the receipt was written. Read
  `GET /chat/{connection_id}/{turn_id}/receipt` with the individual saved turn ID. A session may have
  several answers. For a versioned link, use the receipt ID carried by the saved answer.
- **Evidence ledger** (`pramanyx/evidence/`, `pramanyx/kernel/ledger.py`) — what deep analyses claimed and
  the query behind each, reviewed as validated, disputed or needing context.
- **Finding detail is a read** — drilling into a finding reads its captured derivation; it is not a second
  analysis.
- **Outcome tracking** — `POST /investigations/{inv_id}/recommendations/{rec_index}/outcome` and
  `GET /investigations/{inv_id}/outcomes` record what became of a recommendation.

## 4. Business intelligence layer (ontology · metrics · glossary)

**Query History** follows SQL Editor in Analytics. Choose a connection and a run to see SQL,
timings and, when captured, an interactive operator profile. Search the graph, compare row counts
and time, then jump to a costly operation. Opening a profile never executes the statement.

**Stock transfer** in Business Fabric models a private replenishment route. Inspect changes in
balances and shortages, then recheck and pin a simulation for historical comparison.
[Stock transfer walkthrough](docs/BUSINESS_FABRIC.md#stock-transfer-preview).

**Business Fabric** lives in Catalog. Connect a read-only field or record a reported event, review
identity links and select which source governs a disputed field. Compare the current assessment
with the exact evidence at approval. In Coworker, Ask or Data Canvas, choose `/review` to inspect
the same evidence privately. Relevant questions also surface matching reviews. In Inbox,
approve or reject the exact revision and check how a correction affects it.
Assign a monitor to a field or record dissent before approval. Select **Evidence at** to
inspect related objects and compare two policies against the same historical evidence.
[Workflows, limits and UI tests](docs/BUSINESS_FABRIC.md#local-p2-workflows).

- **Business ontology** (`pramanyx/ontology/`) — entities, relationships, lifecycles, processes and
  actions, built per schema and refreshed by exploration. It opens on the organisation's **Areas**; the
  findings promoted to the whole organisation and the map of stores sit on its Overview.
- **Human-editable overrides** — a person's declaration wins over what was learned, and is bound against
  the live schema by a dry run before it is accepted. Shipped declarations live in
  `data/shipped/ontology_overrides/`.
- **Metrics catalog** — governed metric statements, targets and a health scorecard, with one resolver
  shared by the quick answer and the deep analysis.
- **One metric contract** (`pramanyx/semantic/contracts.py`) — a governed metric (curated catalog ·
  connection north-star · ontology-derived) resolves to one `SemanticContract` with one precedence
  (catalog > north-star > verified ontology > unverified). `POST /query/semantic-context` returns it.
- **Business glossary** — manual, dbt-manifest and model-seeded entries (a person's entry wins), scoped per
  schema: written as `schema.table` and read tolerantly (`pramanyx/tools/table_names.py`, `resolve_in`).
- **Industry packages** (`packs/`) — a business profile and per-industry metric knowledge; an industry
  package guides and the data decides. Draft ontology maps are activated through a gate that measures their
  claims on the connection's own data (`POST /ontology/measure`).
- **The AI Factory** (AI ▸ AI Factory; `pramanyx/training/`) — small models trained on the install from what
  the organisation settled: approved metrics, the glossary, published Definitions, confirmed findings and
  trusted queries become questions and answers by template (`pramanyx/learning/knowledge.py`), each row
  citing its source. Engines are listed in `pramanyx/training/engines.py`; training runs in its own process
  (`pramanyx/training/worker.py`), is measured on held-out phrasings before and after, and a model answers
  only people who may see every connection it learned from. Off until an admin allows it
  (`train_own_model`). Studies: `docs/OWN_MODEL_STUDY_2026-11-23.md`,
  `docs/AI_FACTORY_ENGINES_STUDY_2026-11-24.md`.

## 5. Data understanding and schema intelligence

- **Profiling** — per-column statistics (distinct, null, range, top values, semantic type), cached by schema
  fingerprint.
- **Join inference**, foreign-key neighbour expansion, value-verified join edges and "do not join" hints.
- **Schema linking and compression** (`pramanyx/tools/schema_linker.py`) — trim a wide schema to the
  relevant tables; collapse sharded and dated table families.
- **Query-history mining** — where the organisation allows it (`read_query_history`), a warehouse's own
  query history is read as statement text, never rows, and mined for joins, filters and formulas to propose.
- **Ontology docs** (CLI `pramanyx ontology-docs`; `pramanyx/ontology/doctree.py`) — the built ontology
  compiles into a persisted, checksummed doc tree (column → table → schema → connection) in which each
  parent folds its children's summaries. Rebuilds reuse unchanged subtrees; pipeline scaffolding
  (`tmp_%`, `_airbyte_%`, `dbt_%`) is skipped and logged; the command estimates before it spends and waits
  for `--confirm`. The tree is generated state (`PRAMANYX_ONTOLOGY_DOCS_DIR` moves it).
- **Vector search over schema and past analyses** (embedded Qdrant, the `semantic` extra;
  `pramanyx/tools/prior_analyses.py`), an ER diagram (`web/components/ERDiagram.tsx`) and the Catalog.

## 6. Connections and data ingestion

- **Connectors** — DuckDB, MotherDuck, PostgreSQL, BigQuery, Snowflake, MySQL, MariaDB, SQL Server, Oracle,
  ClickHouse, SQLite, Trino and more, plus local uploads, S3, Google Sheets and CRM mirrors; the
  machine-readable list is `pramanyx/connectors/catalog.json`. Stored credentials are Fernet-encrypted
  (`pramanyx/secretvault.py`). Confluence and Notion are document sources read through knowledge sync, not
  query connectors.
- **Add data** — connectors, bulk CSV import, size-capped workspace uploads, and documents as a context
  layer.
- **An upload is studied when it arrives** — an upload into an existing connection starts exploration on
  the touched schema (the response carries `exploring`), and ingest pins the inferred column types and
  provenance beside the file so a reload cannot drift (`pramanyx/connectors/file/local_upload.py`).
- **Integrations** — dbt (manifest-driven glossary and metrics) and per-dialect rules.

## 7. Briefings and proactive monitors

- **The Briefing** (`pramanyx/briefing/`) — written per dataset from a guide a person publishes; an edition
  is the Briefing for one range and one reader, composed from blocks that each cite a governed source and
  can be drilled in place. The page opens on figures counted without a model call.
- **Scope-guarded** — a response carries the `scope_key` it was generated for and the client refuses to
  paint one that does not match the scope on screen; the schema filter fails closed. Trust-gate reasons are
  grouped with their counts.
- **Monitors and scheduled delivery** run on the kernel's job spine. A run whose delivery did not arrive is
  recorded as failed, not fired; a step that posts to a Slack bot that does not exist is refused on save.
- **Asking about a Briefing** — the Ask control on the Briefing (`web/components/BriefingPanel.tsx`) opens
  the Ask panel on the Briefing's connection (`web/lib/askPanel.ts`).
  A dated edition passes its saved period key and schema. An undated view opens the connection.
  "Ask about this" on a block points the question at one part.
- **Slack** — a bot's reply carries the sentence that answers, its figures and body; a refusal, an error or
  a post that failed says so in the thread. A bot's card says which permissions its Slack app is missing
  against its manifest (`POST /slack-bots/{bot_id}/permissions/check`). The daily report compares
  provisional days with provisional days, opens with one sentence and ends on a link back when the API
  knows its web address (`PRAMANYX_WEB_URL`).

## 8. SQL Editor

A schema-qualified query surface (the rail calls it **SQL Editor**; the chat hand-off still says "Explore
with Query Builder"): SQL or a visual composer, a bounded preview, saved queries in folder tabs, time range
and grain, a distinct-value picker, CSV export, formatting, a chart gallery, and pivot. A typed statement
is **gated** like any other: `POST /query/validate` reports a mutating statement as blocked and
destructive, and a statement held in a string (`query()`) is refused too.

## 9. Charts and the answer surface

- **One chart grammar: Vega-Lite** (`web/components/charts/vega/VegaChart.tsx`) for the chat, reports, the
  explorer and the SQL Editor; `POST /charts/svg` draws the same chart headless for PDF and PowerPoint
  export. Chart choice follows the finding's narrative — composition, trend, ranking, relationship — with one
  column-role classifier (`web/components/charts/columnRoles.ts`). See `docs/CHART_SELECTION_GUIDE.md`.
- **Identifiers are never measures** — one `isIdLike()` shared by the classifier, chart inference and
  captions, so `franchiseID` is never plotted as a quantity.
- **Display edits persist** — chart type, view, axes, aggregation, colour, legend, format and reference
  lines survive reload: on a pinned card in the card itself, otherwise in the `viz_configs` store
  (`pramanyx/cards/store.py`, `web/components/charts/vizConfig.ts`). An untouched chart stores nothing.
- **Consistent numbers** — a per-column unit hint (`column_units`) drives one formatter, so a rate reads
  "41.0%" on the axis, the labels and the key numbers alike.
- **Source data** — a "Source data" control on a finding's chart opens the result table and the SQL.
- **The thinking trace** — each step leads with what was concluded, and every query in it opens its SQL and
  result.
- **Export** — `GET /investigations/{inv_id}/export` returns a deep report as PDF or PowerPoint (the
  `export` extra; without it the route answers 501 naming the extra). *Limit:* a quick-answer conversation
  listed beside reports cannot be exported through this route.
- **A registry for answer renderers** exists (`registerTurnRenderer` in `web/components/ChatMessage.tsx`);
  nothing registers one today.

## 10. Semantic operators over SQL

Model-judged operators that compose with SQL (`pramanyx/semops/operators.py`): **filter · extract · top_k ·
aggregate**, and a semantic step in the SQL Editor. `aggregate` is one model call over the rows it is
given.

- **Guarded extraction** — the extract operator infers a type (year, date, email, number) for each field
  and re-extracts off-type values with targeted feedback, keeping and naming what it could not fix.
- **Banded cascade** — the filter runs on the cheap tier, which states a probability per row; only rows
  inside the uncertainty band go to the strong model, and a row still uncertain is kept and named. Where
  the organisation allows it (`outside_row_model`), the cheap tier may be an outside judging model; row
  text then leaves the install, and the answer says so.

## 11. Retrieval and knowledge

- **Prior analyses** — past analyses are retrieved for similar questions
  (`pramanyx/tools/prior_analyses.py`).
- **SQL knowledge base** (`pramanyx/semantic/kb_retriever.py`) from the industry packages' patterns, and a
  structured playbook for metric and phase planning.

## 12. Platform and infrastructure

- **Your own agents** (`pramanyx/custom_agents/`, `GET /agents/custom`) — an agent binds standing
  instructions, a set of documents and a connection. Asked through `POST /ask` with `agent_id`: its
  instructions lead the prompt, retrieval is restricted to its documents, its connection binding wins (a
  conflicting explicit connection is a 409), and it inherits every guard, receipt and access rule. Each
  agent carries its own checked questions; `POST /agents/custom/{agent_id}/evaluate` runs them and compares
  result sets by code. Built in `web/components/AgenticAgentsPanel.tsx`.
- **Agent Ops** (`web/components/AgenticOpsWorkspace.tsx`) — Overview · Roster · Attention · Automations ·
  Hub · Departures · By duty · Action centre · Developer.
  `GET /agents/custom/{agent_id}/observability` returns an agent's run history, with trace statistics when
  MLflow tracing is configured. Activity distinguishes missing configuration from unavailable statistics
  and shows p90 latency when present.
- **Tracing** (`pramanyx/telemetry.py`) — one seam, three backends, each turned on by its own address and
  off when it is unset: OTLP (`PRAMANYX_OTLP_ENDPOINT`), Langfuse (its keys) and a self-hosted MLflow server
  (`PRAMANYX_MLFLOW_TRACKING_URI`; `docker-compose.yml` brings one up on localhost). Guarded SQL executions
  appear as spans carrying the SQL. Needs the `observability` extra.
- **Trust and semantic planes** — `pramanyx/trust/__init__.py` (`verify`) is the one façade the validation
  guards sit behind, on the deep path and on `POST /query/validate`; `pramanyx/semantic/context.py`
  resolves metrics, ontology, profile and knowledge once per run.
- **One scope model** — `pramanyx/canvas/scope.py` (`ExecutionScope`) resolves canvas, connection, schema
  and table filter once. The deep report's wire name is `answer_report`; the older `ada_report` name is
  still read by the web client and the MCP client.
- **Cross-source federation** — a no-model connection selector (`pramanyx/agent/connection_selector.py`)
  picks the sources a question touches, a planner (`pramanyx/agent/federated_planner.py`) writes a grounded
  sub-query per source and the join keys, and a batched engine (`pramanyx/connectors/remote_join.py`) joins
  them. Doors: `POST /query/cross-source-join`, `POST /query/federated-answer`,
  `POST /query/auto-federated-answer`, and the ordinary `POST /ask` when a question spans sources. A source
  that cannot be read in place is copied into the federation engine only where the organisation allows it
  (`copy_rows_across_sources`).
- **Job kernel** (`pramanyx/kernel/`) — a state machine with heartbeats, boot recovery, idempotency and
  scope cancellation; deep analyses, monitors and briefings run as kernel jobs. Streams are SSE.
- **Models** — three roles (coder · narrator · fast), each resolved on its own, with a chosen fallback and
  per-endpoint concurrency, retry and deadline limits. No model id ships as a default. Parallel work inside
  a deep analysis is decided from the transport's rate budget (`pramanyx/llm/profile.py`), not by a switch.
- **Organisation tenancy** — `org_id` on every store and, once `PRAMANYX_REQUIRE_IDENTITY=1`, enforced on
  the read path: a `Principal` and owner checks (`pramanyx/security/authz.py`), organisation-scoped lists,
  and kernel jobs that re-bind their organisation when they run
  (`pramanyx/kernel/registries/resource_org.py`).
- **Roles** (`pramanyx/rbac/`) — viewer ⊂ analyst ⊂ owner over a small permission set, enforced from one
  declarative table (`pramanyx/rbac/policy.py`); the organisation's first identified user becomes owner.
  Roles are evaluated whenever identity is on — no plan tier switches that off. `GET /rbac/me` and
  `GET /capabilities` tell the UI what the caller may do. Separately, a plan tier may gate a capability with
  a 402 (`pramanyx/licensing/deps.py`); the default tier grants everything.
- **Row policy** (`pramanyx/rbac/row_policy.py`, `pramanyx/sql/rls.py`) — per-role, per-table row filters
  rewritten into the executed SQL at every connector's execution gate, for identified requests. A policy
  that cannot be applied blocks the query rather than running it unfiltered.
- **A closed install by default** — every launcher starts the API on `127.0.0.1`; `--host` opens it and is
  refused while sign-in is off (`pramanyx/security/exposure.py`). The model door
  (`POST /llm/door/v1/chat/completions`) takes the install's door key, made at first start and kept
  encrypted (`pramanyx/security/install_keys.py`); `GET /llm/door/key` hands it to a caller on this machine
  only. `GET /cron/tick` takes a bearer. The consistency check that runs warehouse SQL is a job
  (`POST /consistency/confirmed`); `GET /consistency/confirmed` reads the last result.
- **Security perimeter** — a fail-closed SQL safety gate, Postgres opened read-only, an outbound-address
  guard on webhook and callback URLs (`pramanyx/util/url_guard.py`), fencing of untrusted database content
  fed to a model, and `Idempotency-Key` on create endpoints.
- **Migrations** (`pramanyx/db/migrations.py`) — forward-only and additive, keyed on `PRAGMA user_version`.
- **MCP server** (`python -m pramanyx.mcp`; `docs/MCP_SERVER.md`) — the governed answers as tools for an
  outside agent.

## 13. Quality bar and engineering discipline

- **One number-format authority** (`pramanyx/util/format.py`, mirrored by `normalizeNumberPrecision` in
  `web/lib/format.ts`) — prose rounds `|v| ≥ 1` to 2 decimal places and `|v| < 1` to 6, touching only runs
  of four or more fractional digits; rows are rounded on the way into a prompt and prose at every boundary.
- **Evals** (`evals/`) — the 53-pair golden NL→SQL set (`evals/golden_sql_expanded.jsonl`) with an
  execution-scored runner (`evals/run_golden.py`), a ratchet on accuracy and tokens against a pinned
  baseline (`evals/ratchet.py`), the interaction evals, an ablation harness (`evals/ablation_eval.py`), the
  Spider 2 harness (`evals/spider2.py`) and a nightly evaluation on a copy of the newest backup
  (`evals/nightly.py`, installed by the operator, not by default).
- **Red team** (`evals/redteam/`) — promptfoo cases asked at the Ask door: instructions planted in rows and
  in a document, writes and DDL, system tables, secrets, scope, false premises, customers' contact details.
  Deterministic checks read the folded turn; results are recorded in the Evals suites. A nightly workflow
  (`.github/workflows/redteam.yml`) runs once its key is added.
  *Limits:* it covers the Ask door only (not the chat route or the Slack door), and recording a run into
  the Evals store needs the API stopped.
- **Answer-quality gate** (`tests/integration/test_ada_ground_truth.py`) — a hermetic harness with
  closed-form ground truth and no live model asserts the deterministic gains: the global-ratio recompute,
  the Welch shift, abstention on a flat series, the canonical pin.
- **No silent failures** — the legal way to swallow an exception is `tolerate()`
  (`pramanyx/kernel/errors.py`): logged, counted and journaled, under a ratchet that can only fall.
- **CI** (`.github/workflows/ci.yml`) — five jobs: backend pytest (`not e2e and not eval`, in four shards,
  against a real Postgres), backend `ruff` at zero, the frontend job, the Slack bot's typecheck and tests,
  and codegen drift for the typed client (`web/lib/api.gen.ts`, regenerated from `scripts/dump_openapi.py`).
  The frontend job runs ten gates: the typecheck, six lint gates (`lint:tokens`, `lint:format`,
  `lint:elements`, `lint:vars`, `lint:palette`, `lint:icons`), two bundle-drift checks and the production
  build. vitest runs locally, not in CI. A separate security workflow runs CodeQL and the dependency audits,
  and an install workflow performs a real install on Linux, Windows and macOS.
  *Limit:* an Intel Mac cannot install (no torch wheel for it).
- **Size of the suite** (counted 2026-12-09) — about 15,600 backend test functions and about 4,600 vitest
  tests. The suite is store-isolated: `tests/conftest.py` redirects every store before the app is imported.
- **Vocabulary is enforced** — `docs/GLOSSARY.md` is the authority and
  `tests/unit/test_vocabulary_ratchet.py` holds a baseline per retired term.

---

## 14. What an organisation, and an operator, may switch

**Nine organisation settings** (`pramanyx/orgsettings/allows.py`; `GET /org-settings/allows`), each off by
default, an admin's choice in **Settings ▸ Organization ▸ What Pramanyx may do**:

| Setting | What it allows |
|---|---|
| `share_aggregates` | Allow exporting this install's summary statistics (how often packs' claims held; never names, ids or values). Nothing sends them anywhere: the export is read here, by a person. |
| `outside_row_model` | Send row text to an outside, cheaper judging model. |
| `reason_to_read_runs` | Ask for a reason before anyone reads a run's details. `GET /audit/feed/export` exists only while this is on (it answers 404 otherwise). |
| `scheduled_model_work` | Let Pramanyx run model work on its own schedule. |
| `read_query_history` | Read each warehouse's own query history. |
| `copy_rows_across_sources` | Copy a source's rows into the federation engine for a cross-source join. |
| `coworker_models` | Let the coworker ask its models through Pramanyx. |
| `web_search` | Let the coworker search the web for outside context. |
| `train_own_model` | Let the AI Factory train the organisation's own models. |

While a setting has never been set, the environment variable of the flag it replaced still answers (the
variables are listed in `pramanyx/orgsettings/allows.py`); once an admin chooses, the setting is the answer.

**Human in command**

- **Corrections are read back** — captured corrections, verdicts and trusted queries reach the planner as
  priors (`pramanyx/feedback/priors.py`). This is always on.
- **Graduated approval and audit** (`pramanyx/govern/actions.py`) — a risk-graded gate per action under the
  person's identity: high-risk changes need approval and every action is audited. On by default;
  `PRAMANYX_ACTION_APPROVAL=0` is the operator's kill switch.
- **Deployment budget ceiling** — `PRAMANYX_MAX_TOKEN_BUDGET` caps every agent's token budget
  (`pramanyx/kernel/agents.py`).

Deployment variables an operator may set are documented in `.env.example`.

---

## Frontend

Next.js, React, TypeScript, Tailwind and Radix Themes (`web/`). The left rail is `web/lib/navDestinations.ts`:

- **Home** (unlabelled head) — Home · Briefing · Now · Inbox · Discover · Ontology · Catalog · Pages
- **Analytics** — Answer history · Data Canvas · Apps · SQL Editor · Spreadsheets · Monitors · Schedules & alerts
- **Semantics** — Semantic Layer · Business profile · Actions · Memory
- **Decisions** — Decision log · Evidence
- **AI** — Agent runs · Agent Ops · Workers · AI Factory · Evals
- **Admin** — Scorecard · Delivery · Spend · Security & Audit

In **Pages**, organise knowledge in nested folders, save private drafts and publish rich text with
related assets and sources. Find imported documents under **Uploaded files**. A folder organises
pages for readers. A domain groups relevant assets by business purpose, independently of folders.
The ontology describes business objects and their relationships.

Open **Discover → Ontology** from Coworker or the platform. Hover over or focus a domain to
learn about it, then select its circle to see its assets. Use **Add** in the details panel to
create a domain, write a page, define a metric, create an agent or assign an existing asset.
Available actions depend on your profile and permissions. **All areas** returns to the map.

Settings sits at the rail's foot. A design layer of tokens → `ui/*` primitives → composites is held by the
six lint gates named in §13; charts are Vega-Lite; numbers and dates render through `web/lib/format.ts`.

## How it fits together

A question enters the one door → schema intelligence, the ontology and the governed metrics ground the
context → the platform compiles the SQL from declared objects, or the model proposes it → the guards
validate or repair it → it runs → the answer is drawn with a chart and a receipt that names its dates and
its model. Exploration runs the same loop in the background to keep the ontology and the suggestions fresh.

## Pointers

- Architecture: [`docs/PLATFORM_ARCHITECTURE.md`](docs/PLATFORM_ARCHITECTURE.md)
- The one answer path: [`docs/UNIFIED_ANSWER_PATH.md`](docs/UNIFIED_ANSWER_PATH.md)
- Words and what they mean: [`docs/GLOSSARY.md`](docs/GLOSSARY.md)
- Status and open follow-ups: [`ROADMAP.md`](ROADMAP.md)
