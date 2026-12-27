# Business Fabric and agent teams

**Proposed release criteria** for the [Pramanyx roadmap](../ROADMAP.md#business-fabric-and-agent-teams).
Business Fabric is the common way to connect records, changes and permissions across applications.
It should let someone ask “Why did we flag this customer on Monday, and why is the flag gone today?”
and get both answers, with evidence, from Coworker, Ask or Data Canvas.

See the [OpenWorkspace design review](OPENWORKSPACE_REVIEW.md) for a proposed
retail workflow linking a Page citation to a mission decision.

## Stock transfer preview

1. In **Catalog → Business Fabric**, create a private object or open a review. Choose **Stock transfer**.
2. Save the receiving store first. Give it a unique ID, SKU, inventory unit, balance, transfer eligibility, cost per unit and currency. Enter commitments in allocation order, such as `C=9`. The pilot models one SKU per location ID. IDs and location types are stable.
3. Register the sending warehouse with the same SKU and unit. Choose the store in **Replenishes**. The source sets the cost and currency. Allow preview at both ends. For example, with 25 boxes and commitments `A=12, B=10`, sending ten boxes leaves 15 and makes B short by seven. A receiving store with three boxes can now cover all nine promised boxes.
4. Select **Preview transfer**. The calculation allocates available units in priority order at each location. Only commitments whose shortage changes are listed. Insufficient physical stock blocks the preview. A shortage against a future promise remains visible for review.
5. **Recheck and pin preview** checks permissions and the review revision again, recomputes the scenario and stores a private receipt. Open it later or use the revision picker. A new location receipt or changed evidence requires a new preview. No stock, deliveries or approvals change.

Manual balances are scenario inputs. A linked balance uses the latest resolved whole-unit field in the review. Refresh linked fields before simulating. Missing, disputed or expired values block the preview. This action does not poll an inventory system. Eligibility is a scenario constraint and grants no inventory-write permission. A real movement would require a separately authorized execution path.

## Explaining a historical decision

In Catalog → Business Fabric, open a private customer review. Use **Record invoice** to retain an invoice ID, source record, event time, amount and currency. This adds a receipt to the encrypted review journal without changing approval of the decision fields. It does not fetch a company's historical invoices.

Choose **Why did the flag change?** Set **As known at** to the original revision, then **Use links through** to the revision containing a correction. Compare the original rule inputs with the same inputs under the corrected links. **Today** uses fresh evaluation of the latest retained evidence, which may have expired. Open **Source links** and the invoice evidence to inspect effective intervals, recorded revisions, missing links and reasons for the reassignment. Withdrawn reviews are unavailable.

**Event time** assigns each invoice before grouping. The start of a link is inclusive and the end exclusive. **Month end** uses the last instant of the UTC month. An unfinished month stays unresolved. **Current** uses the decision clock for the two historical columns and the present clock for today. Reconciliation compares only the same historical invoices, separately for each month and currency. These receipts remain private and do not feed shared metrics, schedules or prompts.

## Local P0 workflows

| Where | What to try | Boundary |
| --- | --- | --- |
| Catalog → Business Fabric | Create a customer. Grant a read for one key and one field. Confirm the relationship, set field authority and save a review rule. Use **Evidence at** to compare revisions. | Personal reviews. Connected reads support SQLite, DuckDB, local uploads and PostgreSQL. Listen checks one mapping every 30 seconds while the review stays open. Recheck after interruptions. No background change feed. |
| Coworker, Ask or Data Canvas | Choose `/review` in the composer. Compare the same object and revision across all three. | Requires Catalog and analysis access. The picker keeps evidence out of messages and model prompts. Withdrawing a review permanently closes access to it and retains encrypted receipts. |
| Missions, Agent Ops → Agents → Runs, Memory | Link a review and trace its inquiry. Pin an agent revision, run a metric and publish the selected result. Correct or expire a preference and rebuild the index. | Publication shares a measurement with eligible readers. A changed definition withholds previous results. Operator notes stay private. |
| Workers | Queue approved metric samples. Pause, resume on another worker, take over, revoke a grant or stop. | The recipient is the submitter's private board. A monetary ceiling requires a configured price. No external writes. |
| AI Factory → Reliability | Inspect a CSV cohort, fix leakage, set weekly capacity and compare the current rule, a simple baseline and the candidate. Verify the receipt and test an altered score. | Requires training authorization. The server independently recomputes the score. A successful comparison cannot deploy a model. |

Unchanged connected readings refresh their verification time. Repeated reported events preserve
the original receipt time. Facts expire after 24 hours. Rechecking stale evidence requires a
fresh approval. A held mapping keeps the last good value available for inspection.

## Local P1 workflows

Use the two retail samples to follow one review from the first change to a decision. The IDs
below match the [17 acceptance cases](#p1--monitoring-collaboration-and-agent-led-specialization-17).

| Cases | Where to start | What to verify |
| --- | --- | --- |
| A01, A02, A05 | Catalog → Business Fabric → Inbox | Backdate a link and compare what was effective with what was known. Recheck the same owner's review after a correction. An old tab cannot approve the changed evidence. Reject or approve the current revision. |
| A03 | Coworker, Ask or Data Canvas | Ask about a connected metric. Open the related review from the conversation. Suggestions match the current connection and terms in the latest question. The profile and source grants still apply. |
| A04, A10 | Missions | Post to the mission thread and request an agent status update. Check the sender and audience. A message cannot approve work. Record observed results and usage against the baseline, cost and service limits. Missing observations stay unknown. |
| A06–A08 | Workers → successful job → Open workflow studio | Draft a rule, test saved samples and compare revisions. Roll back during a pinned run. Expire checkpoint access and authorize a restore. Customize and review a private app, roll it back and open its original measurement in Apps. |
| A09 | Memory | Trace a proposed summary to individual preferences. Resolve a conflict and expire the old preference. |
| A11 | Settings → Integrations → Marketplace | Install a read-only manifest on each connection. Inspect field authority and lineage. Approve additional scope on upgrade, then revoke access and reopen in another tab. The SDK accepts declarative mappings only. |
| A12–A15 | Coworker → Propose forecast, AI Factory → Experiments | Confirm the horizon, target, evidence date and budget. Review a skip or inspect the candidate and worker receipts. Compare revisions on validation data and stop on a regression or exhausted budget. |
| A16, A17 | AI Factory → Business suites | Add approved CSV examples and exceptions. Compare a threshold in shadow, inspect the independent recomputation and approve a revision. Exercise the exception veto, restore the prior rule after a breach, then revoke a source and check blocked runs. |

### Operating the local workflows

- **Background refresh.** Listen only runs while the review is open. To continue after
  closing the tab, start background refresh on an accepted field in Catalog → Business
  Fabric. Local checks run every 30 seconds. A provider refresh also syncs the shared
  collection every 5, 15 or 60 minutes. This requires sync authority. Check the verification
  timestamp and unchanged count, then stop the grant when finished. A failed read cannot
  renew the previous evidence. A changed mapping needs review.
- **Provider connections.** The supported mirrors include HubSpot deals and tickets,
  Stripe subscriptions and invoices, and [Frappe CRM and ERPNext](#frappe-crm-and-erpnext). In Settings → Integrations → Marketplace, a deployment
  administrator can separately enable signed change notices and a read-only MCP tool.
  Configure the exact HTTPS callback with the provider. Notices are deduplicated and
  counted. They do not replace verified source reads or trigger a write. The MCP tool
  reads the first granted field on a single record, with a client key and current access.
  Withdraw the installation to close both paths.
- **Coworker → Channels.** Use a team channel for anyone with matching connection access
  in the same workspace and policy partition. Use a mission channel for its current
  participants. Both have threaded replies, search over channel details and latest
  messages, and per-reader unread positions in this browser. A copied link grants no
  access. Changes in membership or policy can make earlier threads inaccessible.
- **Decisions.** Open Approvals in a mission channel to inspect a linked review. Share a summary and an existing Slack,
  Teams or GitHub permalink with participants. This does not import an external thread
  or post a reply. Review evidence in Inbox before approving. If the revision changes,
  reload the review and decide again.
- **Department plans.** The creator can schedule a department plan hourly, daily or
  weekly with a service model and verified identity. Access, plan and model are checked
  again before execution. Held work pauses for review. Personal sign-in remains manual.
- **Workflow studio.** Start with a tested revision. Request a proposal, label expected
  verdicts and compare with both the original and active rules. For an active local rule
  with at least three samples, use Find a better rule to compare reductions with the same
  threshold and direction. Only the selected reduction is tested on the last sample.
  These small, potentially correlated observations cannot establish predictive quality.
  Reviewers must explicitly approve activation. Existing runs retain their pinned revisions.
- **AI Factory.** Replay reviewed questions and check the serving version. Use the active
  promotion's approved report as a regression baseline. Reverted or stale evidence cannot
  anchor checks. A matching replay measures consistency with prior SQL on today's data.

See the [signed load and recovery drill](SIGNED_LOAD.md) for scope and local measurements.

**Local boundaries.** Generated apps stay private. Checkpoint and study
workers run local processes. Prompt trials use a statistical text classifier. The budget counts
local credits. The final test set stays outside the experiment workers. A suite approval
changes a private rule only.

## Frappe CRM and ERPNext

Use a site with [CRM](https://github.com/frappe/crm) and
[ERPNext](https://github.com/frappe/erpnext) installed together. The connector reads
the [Frappe resource API](https://docs.frappe.io/framework/user/en/api/rest).

1. Create a dedicated API user. Grant read access only to the chosen DocTypes and
   fields. Verify visible records as that user. CRM hierarchy and assignment rules
   can return an empty list even with DocType read permission.
2. In **Catalog → Add data → Frappe CRM & ERPNext**, enter the HTTPS site origin,
   API key and secret. Choose comma-separated collections or leave blank for all five.
3. Open **Catalog → Settings → Sync and files → Sync now**. Refresh status, then check
   counts, document names, currency, posting state and balances against the source.
   Each successful collection sync replaces its saved snapshot. Account names alone
   are unreliable join keys across systems. Confirm the mapping before using a result.
4. In **Integrations → Marketplace**, choose a package and field, then grant a single
   record using its exact document name. Confirm the link in **Catalog → Business Fabric**.
   **Review evidence → Start Frappe sync** refreshes the entire selected collection
   and verifies the granted field. Stop it in the same panel.
5. Optional signed notices need the displayed template, per-channel secret and a public
   HTTPS callback. Frappe signs the body without a delivery timestamp. Notices are
   deduplicated by document version and never establish the current value.

| Collection | Frappe DocType | Example field |
| --- | --- | --- |
| deals | CRM Deal | Deal value |
| leads | CRM Lead | Lead status |
| customers | Customer | Territory |
| invoices | Sales Invoice | Outstanding amount |
| issues | Issue | Issue status |

For the isolated Harbor Retail demo only, the backend can opt into exactly
`PRAMANYX_FRAPPE_LOCAL_ORIGIN=http://127.0.0.1:18085`. Keep the port on loopback.
The [browser check](../scripts/verify_frappe_ui.py) expects the training records,
Pramanyx on port 3000 and credentials in private files outside the checkout.
The reader file contains the 15-character key followed immediately by its secret.
Use `--help` for document overrides. The default check posts a training thread,
changes a training issue and stops its temporary refresh. Run `--step schedule`
separately to keep the three demo reviews refreshing.

## Local P2 workflows

| Cases | Where to start | What to verify |
| --- | --- | --- |
| L01–03, L07 | Catalog → Business Fabric | Assign a field monitor. Rechecking the same evidence leaves it idle. Separate and relink the record to see two checks. Select an approval in **Evidence at** to inspect the workspace twin, test dissent without a cited record and replay two saved policies. |
| L04–05 | Missions → Forecasts & trials | Inspect six complete windows and an interval, change an assumption, then register groups, a record budget and a service limit. A breach stops the historical comparison. |
| L06, L11 | Agent Ops → Agents → Peer review | Test a proposed exclusion on frozen cases. Reject it without changing either agent. Review recurring corrections and dismiss a learning opportunity without starting training. |
| L08–09 | Settings → Integrations → Marketplace | Test generated mappings before approval. Move a rule, workflow, review app and evaluations to another workspace. Grant access there and act on the new Inbox item. |
| L10 | Workers → Succeeded job → Local scale trial | Compare wake times, retries, duplicate actions, isolation failures and resource usage across four sizes. Reopen the saved report. |
| L12–15 | AI Factory → Business suites → Model portfolio | Review mature outcomes, evaluate a compact candidate on later examples and approve it. Test fallback, inspect cohort drift and stop unsafe use. Retire one organization's model and check both routes with new predictions. |

The twin includes only private reviews still accessible to the reader. Historical replay
uses the evidence and clock at the selected revision, even for a later rule. Dissent
tests how a decision depends on one record. It does not establish the alternative.
Mission comparisons read up to 10,000 records and cannot establish causality.
Connector generation maps supported fields using local rules. Packages exclude grants.
The scale trial distributes work between two processes on one host with up to a million
dormant identities and 2,000 active requests. Compact routing measures local model
reads and uses the reference model for uncertain inputs. A drift stop requires review
before another release.

## Repeat the UI checks

To verify MCP discovery separately, run
`python scripts/verify_mcp_ui.py ../review/mcp --isolated-demo --port 3230`
from this checkout with a disposable same-machine UI and API. The test uses
the repository's local fixture, checks that two tools require an explicit grant,
disables the server, reloads and removes the temporary entry. It invokes no tools.

Use a disposable [year-one](YEAR_ONE.md) installation with the two retail samples, original
control canvases, All tools, local development workers, schedulers disabled and Playwright
Chromium installed. Serve the UI on 127.0.0.1 port 3000 and API on port 8000. Run from the
repository root. Choose a fresh tag for each mission run. These checks write training records,
approve two local metrics and exercise training settings. Never target a shared installation.

```sh
python scripts/verify_fabric_ui.py ../Business-Fabric
python scripts/verify_fabric_ui.py ../Business-Fabric --restricted
python scripts/verify_mission_sessions_ui.py ../Business-Fabric --tag review01 --retail-metrics
# Restart the API on the same disposable state before reopening.
python scripts/verify_mission_sessions_ui.py ../Business-Fabric --tag review01 --retail-metrics --reopen
python scripts/verify_worker_sessions_ui.py ../Business-Fabric
python scripts/verify_reliability_ui.py ../Business-Fabric

# P1 uses the approved metrics and completed local jobs above.
python scripts/verify_review_inbox_ui.py ../Business-Fabric-P1
python scripts/verify_review_inbox_ui.py ../Business-Fabric-P1 --conversation
python scripts/verify_mission_review_ui.py ../Business-Fabric-P1
python scripts/verify_workflow_studio_ui.py ../Business-Fabric-P1
python scripts/verify_marketplace_ui.py ../Business-Fabric-P1
python scripts/verify_studies_ui.py ../Business-Fabric-P1
python scripts/verify_business_suites_ui.py ../Business-Fabric-P1

# P2 reuses the retail metrics and jobs. Start with the default workspace.
python scripts/verify_l01_ui.py ../Business-Fabric-P2
python scripts/verify_l04_ui.py ../Business-Fabric-P2
python scripts/verify_l06_ui.py ../Business-Fabric-P2 --tag review01
python scripts/verify_l08_ui.py ../Business-Fabric-P2
python scripts/verify_l10_ui.py ../Business-Fabric-P2
python scripts/verify_l12_ui.py ../Business-Fabric-P2
# Use a fresh output directory. The identity check runs its own local API.
python scripts/verify_identity_ui.py --portfolio --screenshots ../Business-Fabric-P2/signed
```

### Live routing checks

Run these in the isolated retail workspace after the two mission metrics are approved.
Use the same tag and the two Year One control canvases. Confirm the intended inference
route in Settings before sending test data. Team planning uses the organization's model
when its Coworker permission is enabled. Restore any temporary permission after testing.

```sh
python scripts/verify_routing_ui.py ../Routing --tag review01
# Reuse only the two known ranking questions above. This consumes plan usage.
python scripts/verify_retail_replay_ui.py ../Replay --live-inference --northwind "$NORTHWIND_ID" --thelook "$THELOOK_ID"
python scripts/verify_fabric_ui.py ../Background --background
# Use this in place of the standard workflow studio check for a live draft on each dataset.
python scripts/verify_workflow_studio_ui.py ../Business-Fabric-P1 --live-model chatgpt/gpt-5.6-luna
```

For a retained retail workspace on port 3230, pass `--port 3230` to the routing, team roster, mission session, workflow studio and local portfolio checks. This keeps settings and test actions in the same workspace. The roster check also needs `--live-inference`, the original metric tag and both connection IDs.

A saved department plan shares assignments with active colleagues in the same workspace and department who have matching roles, groups and row filters. Each recipient reviews a new run against their own approved metrics. Access is checked again when the plan reopens. A changed definition requires replanning. Results, operator notes and approvals stay with the original run.

The routing check covers single-query rankings, private cross-source readings, scalar
agreement, Ask and Data Canvas. Cross-source results stay separate. Comparing the numbers
of two readings within one source does not establish equivalent definitions.

If the test cohort has already been reserved, run
`python scripts/verify_fresh_trials_ui.py ../FreshTrials` for the reliability and study
checks on a temporary API with schedulers disabled. It uses the local UI and a fresh
browser context. Never clear a prior reservation to rerun a study.

The restricted check hides Catalog in personal shortcuts and restores it. The reliability check
uses the CSV fixtures under `tests/fixtures/reliability` and restores the training setting.
Build each connection's ontology before the conversation check. The studies use the retail
fixtures in `tests/fixtures/studies` and `tests/fixtures/reliability`. Northwind has a labeled
60-day study. The theLook trial uses a two-day shipping outcome. Both exercise the skip path
for insufficient evidence. The portfolio check temporarily enables local training and
restores the prior setting. Its signed variant uses two organizations on a disposable
local identity provider and port 18178. Pass `--chromium` with a browser path if needed. These small samples test mechanics. Production predictive quality,
hosted inference, live CRM and billing feeds, enterprise identity providers,
multi-host recovery and external dispatch remain separate acceptance work.

## First delivery

**Business Fabric comes first.** Start with a read-only renewal review in a disposable workspace.
Use synthetic CRM, billing and support records. Demonstrate F01–F07 with the mission trace in F08
before expanding the connector catalog or starting AI Factory work.

| Time | Incoming evidence | What the reviewer should see |
| --- | --- | --- |
| 09:00 | CRM account ACC-123 postponed renewal. Billing reports a failed payment for cus_789. A reviewed mapping connects both to Acme. | One customer with two distinct source records. A rule requiring both facts opens one internal review. There is no automatic customer contact. |
| 09:05 | Billing repeats the event. Support account ORG-456 has the same display name and no verified key. | Still one review. Show the repeated event in its receipt. Keep the support account separate and offer an authorized reviewer the match evidence. |
| 10:30 | Billing retracts the failure, effective at 09:00. | The current view drops the payment concern. The original decision still shows what was known at 09:05. Reassess the review, invalidate pending action approvals and explain the correction. |

The rule is illustrative. A missing, stale or withheld fact leaves the result unverified. Only
an explicit correction retracts a prior fact. If someone confirms the wrong account, let a reviewer
undo the link, rebuild affected views and flag decisions that relied on it.

## Build on the existing stores

| Responsibility | Starting point in the codebase | Extension |
| --- | --- | --- |
| Connect | [Connector declarations](../pramanyx/connectors/declarations.py), [API mirrors](../pramanyx/connectors/api/base_sync.py), [operations](../pramanyx/integrations/operations.py) | One manifest declares supported reads, events, object mappings, actions and verification methods. Show unsupported operations and required scopes before connection. |
| Capture | [Incremental reads](../pramanyx/pipeline/incremental.py), [change capture](../pramanyx/pipeline/cdc.py), [kernel journal](../pramanyx/kernel/events.py) | Record external observations separately from internal execution events in the same journal infrastructure. Track consumer checkpoints and failed records. |
| Resolve | [Organization domains](../pramanyx/ontology/domains.py), [source keys](../pramanyx/ontology/sources.py), [bindings](../pramanyx/ontology/bindings.py) | Add durable links between source records and individual business objects. Keep the evidence, reviewer, effective dates and superseded links. |
| Remember | [Claims and decisions](../pramanyx/record/), [document index](../pramanyx/knowledge/indexer.py) | Rebuild current views and access-filtered search from authorized records. Keep historical decisions tied to their original evidence. |
| Act | [Missions](../pramanyx/record/mission.py), [session plan](AGENT_SESSION_WORKFLOWS.md), [departure checks](../pramanyx/govern/departure.py) | Follow each event through inquiry, workflow, approval, attempted action and observed outcome. Reconcile uncertain deliveries before retry. |
| Learn | [Approved examples](../pramanyx/learning/knowledge.py), [training worker](../pramanyx/training/worker.py), [experiments](../pramanyx/evals/experiments.py), [production evaluation](../pramanyx/evals/production.py), [deployments](../pramanyx/evals/deployment.py) | Attach an authorized data revision, independent evaluation and release decision to the mission. Return measured outcomes to Business Fabric for review. |

### Three design decisions

1. **Move only the data a connection allows.** Offer live queries, a synchronized copy or a change
   stream where supported. Use APIs or SQL for source operations, webhooks or change capture for
   updates and MCP for approved tools. Record required scopes, freshness, retention and replay limits.
   Keep live-only records at source. If their history cannot be reconstructed, say so. Keep search
   indexes and memory summaries disposable. A deletion or revoked grant must also affect derived copies.
2. **Separate business identity from login identity.** Scope each source key by organization,
   installation, object type and external ID. Link it to a stable business object within that
   organization. Distinguish an account, a payer, a contact and a parent company. Names suggest
   candidates. Only verified identifiers or reviewed mappings can link records. Define who owns
   each field, such as CRM for renewal date and billing for payment state. Surface unresolved conflicts.
3. **Keep the business clock and the observation clock.** For each event retain the scoped source key,
   provider event ID or documented deduplication key, revision, schema version, effective time,
   receipt time, policy scope and permitted evidence reference. Reject conflicting reuse of an event ID.
   Commit the observation and ingestion cursor together. Apply source ordering when known and hold
   ambiguous changes for review. Rebuild views without replaying external actions. A correction creates
   a new revision and identifies what it supersedes.

## First AI Factory trial

An account manager asks Coworker, “Which customers are likely to leave in the next 60 days?”
The first deliverable is a testable decision about whom the team can review each week. Forecasting
risk grants no permission to contact customers. One Acme review tests provenance. Estimating
performance requires a cohort of customers with known outcomes.

1. **Diagnose the problem.** Agree on what counts as leaving, the prediction date, outreach
   capacity and the cost of false alarms. Resolve conflicting definitions in the ontology and
   missing or stale records in the connector or retrieval path. Fix ambiguous prompts, repeated
   workflow errors and tool permissions at their source. Record a decision to skip training when
   one of these fixes suffices.
2. **Reconstruct what was knowable.** Use only authorized fields available at the prediction time.
   A 09:05 forecast cannot use the 10:30 correction. Keep the correction for subsequent forecasts
   and invalidate affected evaluations for review. Wait for a complete 60-day outcome window.
   Keep unknown outcomes separate. Group linked customer IDs, separate training, tuning and final
   test customers, and leave enough time for earlier labels to mature before the next period.
   Holding out alternate phrasings tests recall. It cannot establish performance on future customers.
3. **Compare on equal terms.** Register the current rule, a simple statistical baseline, the
   minimum useful gain and cost, latency and segment limits before running trials. Start with
   classical ML for structured prediction. Test a language model only where permitted text adds
   value. Consider fine-tuning for persistent domain errors after testing retrieval and prompts.
   For high recurring cost, compare a smaller model using the same quality limits.
4. **Separate experimentation from verification.** Analysts define the decision, data engineers
   prepare snapshots, and researchers and data scientists propose candidates. Experiment agents
   tune on validation data within a fixed budget. An independent auditor alone runs the locked
   final test, recomputes scores from recorded predictions and can veto release. Record dataset,
   split, code, model, prompt, seed, environment, cost and run IDs. A failed audit requires a new
   review. If test results guide further tuning, reserve a fresh final cohort.
5. **Make release reversible.** A governance agent checks current grants and routes the exact
   revision to a human owner. Start in shadow mode, with no external effects. Monitor delayed
   outcomes and service limits. Restore the last authorized version or stop if none is safe.
   Feed only approved outcomes back into the next proposal. Keep observed retention separate
   from claims that outreach caused it, which require a controlled trial.

## One delivery sequence

The 24 agent and 16 integration proposals share five capabilities, leaving 35 distinct entries.
The 18 AI Factory proposals add F15–F20, A12–A17 and L11–L15 and extend L06 in place.
Each of the 52 rows below describes a proposed UI test. Passing a phase requires evidence for
its rows and continued success on earlier checks.

### P0 · Business Fabric, delegated work and reliable experiments (20)

| ID | Capability | Acceptance in the UI |
| --- | --- | --- |
| F01 | Integration contract | Inspect read, listen, map, act and verify support and grant the minimum permissions. |
| F02 | Permissions and lineage | Trace a field to its source. A restricted user cannot retrieve it through search, exports, messages, replay or an agent. |
| F03 | Business event log and listeners | Inspect duplicates, replay after interruption and see one logical result per event. |
| F04 | Schema evolution and quality | Quarantine incompatible data, show the last good revision and recover after remapping. |
| F05 | Business object registry | Open one customer, see its source identifiers and distinguish a related payer from the same legal entity. |
| F06 | Cross-application identity resolution | Review a proposed link, reject a namesake and reverse a mistaken match. |
| F07 | Source authority | Show why a field won, retain competing values and hold an unresolved conflict. |
| F08 | Mission history | Follow one mission through inquiries, runs, decisions and outcomes with separate IDs for each. |
| F09 | Persistent agents | Reopen an instance after restart and inspect the definition revision used by each session. |
| F10 | Conversation boundaries | Publish a selected result while restricting the execution transcript to authorized operators. |
| F11 | Durable workflows | Resume on another worker from the last committed step. A stale worker cannot overwrite it. |
| F12 | Delegated authority | Stop at a spending limit or revoked grant. Check the exact action, recipient and evidence revision again before dispatch. |
| F13 | Versioned memory | Inspect corrections, expire a record and verify that rebuilding the index cannot restore it. |
| F14 | Session board | Pause, take over and stop work. A late event cannot reopen a stopped session. |
| F15 | Automated dataset quality checks | Surface missing labels, duplicate rows, stale inputs, rare outcomes and underrepresented groups. Block invalid or insufficient samples and show the reason. |
| F16 | Leakage detection | Seed a future field, a label proxy and a duplicate across training and evaluation. Identify each source and block the run. |
| F17 | Entity and time splits | Inspect disjoint customer groups and ordered time windows. Keep linked aliases together and exclude labels that were incomplete at each cutoff. |
| F18 | Metric recommendations | Set weekly review capacity. Explain and recommend recall at that capacity, show precision and false alarm cost, and record the owner's choice before fitting. |
| F19 | Independent evidence verification | Recompute a reported score from pinned execution receipts and predictions. A missing run or altered result vetoes release. |
| F20 | Mandatory baselines | Run the current approach and a simple alternative on the same held-out cohort. Keep the incumbent if gains are uncertain or any agreed limit fails. |

After the read-only review, rehearse restarts, conflicting decisions and revoked access with
F09–F14 before enabling external writes. Prove F15–F20 on approved fixtures before opening
agent-led experiments. Training requires organization opt-in and purpose-specific authorization.

### P1 · Monitoring, collaboration and agent-led specialization (17)

| ID | Capability | Acceptance in the UI |
| --- | --- | --- |
| A01 | Temporal business graph | Compare relationships effective on Monday with those known to the reviewer on Monday. |
| A02 | Continuous signals | Route a qualifying change to one owner and reassess the same review after correction. |
| A03 | Contextual Coworker | Open relevant evidence or actions from the active conversation, respecting the user's profile. |
| A04 | Human and agent communication | Continue a mission in an authorized channel. Verify sender and audience and keep message content separate from approval authority. |
| A05 | Inbox approval apps | Inspect the proposed change and its consequences, reject it or approve that exact revision. |
| A06 | Agent-authored workflows | Compare revisions, test on saved inputs and roll back while active runs retain their pinned revision. |
| A07 | Isolated execution | Restore a checkpoint without inheriting expired credentials or another organization's data. |
| A08 | Governed app generation | Customize a generated app, review the change, release it and roll back. |
| A09 | Memory consolidation | Review a suggested summary, trace its claims and resolve contradictory evidence. |
| A10 | Outcome evaluation | Compare results against the recorded baseline, cost and service limits. Mark missing outcomes as unknown. |
| A11 | Marketplace and developer SDK | Install a second connector from its manifest, repeat the P0 checks, upgrade it and revoke access cleanly. |
| A12 | Conversational model creation | Ask Coworker for a 60-day churn forecast, confirm the target, inputs and limits, then inspect a versioned candidate or a reason to skip training. |
| A13 | Prompt optimization | Compare prompt revisions on validation cases within a cost limit. Keep the original if the candidate introduces a regression. |
| A14 | Method selection | Inspect why a rule, classical ML or a language model best fits the task. Compare quality, cost and latency with the approved baseline. |
| A15 | Multi-agent experiments | Assign parallel trials to isolated workers with a shared budget. Stop at the limit and verify that no experimenter can inspect the final test or approve its own work. |
| A16 | Business evaluation sets | Turn approved cases and exceptions into a versioned suite for one organization. Revoke a source and verify that affected cases and runs are blocked. |
| A17 | Governed promotion and rollback | Observe shadow results, approve one audited revision, simulate a breach and restore the previous authorized version. Block stale approvals. |

[Coworker Collab](COWORKER_BUZZ.md) uses a private [Buzz](https://github.com/block/buzz)
group for live updates in the local deployment. Pramanyx stores messages, verifies access
when readers retrieve them, links mission threads and records individual review decisions.
External handoffs share a permalink internally. They do not synchronize external conversations.

### P2 · Simulation, bounded autonomy and continuous learning (15)

| ID | Capability | Acceptance in the UI |
| --- | --- | --- |
| L01 | Entity agents | Wake only the agents responsible for affected accounts or products. |
| L02 | Organizational digital twin | Inspect a read-only model of objects, constraints and relationships at a chosen revision. |
| L03 | Historical policy replay | Compare decisions under two policy revisions using the evidence known at the time. |
| L04 | Forecasts and counterfactuals | Distinguish observations, predictions and simulated alternatives. Show assumptions and uncertainty. |
| L05 | Controlled experiments | Register a hypothesis, comparison group, budget and stop rule. Demonstrate a service breach halting a trial. |
| L06 | Peer improvement | Inspect one agent's proposed change to another agent, compare both versions on saved cases and reject the proposal without changing the running agent. |
| L07 | Independent dissent | Preserve an alternative explanation and the evidence that could disprove it alongside the decision. |
| L08 | Portable business capabilities | Install a package of rules, workflows, apps and evaluations in another workspace with fresh grants. |
| L09 | Agent-generated connectors | Inspect generated source mappings, tests and requested access in isolation before administrator approval. |
| L10 | Distributed execution | Measure wake latency, duplicate actions, isolation and cost at increasing scale. A million dormant identities is a target requiring evidence. |
| L11 | Learning opportunity discovery | Group recurring corrections or high-cost tasks into one proposal with evidence, frequency, expected value and an owner. Dismiss it without starting a run. |
| L12 | Continuous specialization | Replay approved, mature outcomes to create one candidate per revision. Exclude revoked and unreviewed records. Require fresh evaluation and approval for every release. |
| L13 | Smaller task models | Compare a smaller model on recurring work against the current route. Verify savings at the agreed quality and route difficult cases back to the approved fallback. |
| L14 | Automated drift investigation | Trace falling performance to changes in inputs, labels or behavior by cohort. Show uncertainty, propose a repair and stop unsafe use without silently retraining. |
| L15 | Organization model portfolios | Inspect each task's owner, permitted data, model version, cost and fallback. Retire a version in one organization and verify another organization's routes stay unchanged. |

The first full mission targets 5% relative contribution margin growth over a year with a fixed
budget, no higher churn and no service deterioration. Test fewer split shipments against usual
shipping. Lower freight cost alone cannot establish mission success.

## Release evidence

Extend the [year-one UI simulation](YEAR_ONE.md) with the renewal example. Keep CRM, billing
and support as clearly labeled fixtures until each real installation passes its own verification.
Use theLook and Northwind as independent retail sources. A matching customer number in both
must never establish identity by itself.

- **Admin** connects the sources, inspects scope and maps fields. Change a field type, interrupt
  ingestion and resume. Account for every record as accepted, repeated or held.
- **Analyst** compares the same authorized customer in Ask, Coworker and Data Canvas. Check the
  object ID, revision, effective time and citations. Rebuild the view from events and compare again.
- **Reviewer** opens the original evidence and the corrected view, sees why approval expired and
  confirms that replay delivered no message. A timeout after a simulated send must prompt reconciliation.
- **Restricted user** tries search, a copied link, agent recall and export after revocation.
  Repeat with the same external IDs in a second organization. No private values or relationships may leak.
- **Experiment owner and independent auditor** run the churn trial under separate identities.
  Test a broken account link, a leaked correction, an unsupported gain and a valid improvement.
  Only the last reaches human review. Withdraw a source grant between approval and release.
  Block deployment, trace affected datasets and models, and verify the fallback still has permission.

Save screenshots and redacted receipts per role. Report synthetic, live-provider and load-test
results separately. An unrun check stays open.

## Engineering references

[Google Research’s Model Specializer](https://research.google/blog/beyond-the-bottleneck-rapid-ai-prototyping-with-model-specializer/)
inspired the experiment sequence. The [AI Factory design](AI_FACTORY_PLAN_2026-11-25.md) describes
the existing division of responsibilities between Pramanyx and training engines.

[Build Your Own X](https://github.com/codecrafters-io/build-your-own-x) points to three useful
design exercises. Use small examples to define failure cases against the existing platform.

| Reading | Exercise for Pramanyx |
| --- | --- |
| [An Archaeology-Inspired Database](https://aosabook.org/en/500L/an-archaeology-inspired-database.html) | Reconstruct both versions of the renewal review after the late correction. Compare F13 and A01. |
| [Dagoba](https://aosabook.org/en/500L/dagoba-an-in-memory-graph-database.html) | Traverse customer, payer and invoice relationships with a cycle and two paths to the same invoice. Verify that it counts once and that hidden links stay hidden. |
| [A Kafka-like system](https://github.com/buildthingsuseful/build-your-own-kafka) | Interrupt a consumer between writing the review and acknowledging an event. Deliver the event again and verify F03 and F11. |

These tutorials inform the tests. They introduce no runtime dependencies or requirements to
replace the existing database, journal or ontology.
