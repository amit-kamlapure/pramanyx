# Interactive analytics in Slack

## Recommendation

Start with one private weekly trading review. A manager changes the date or channel and sees the same briefing update with reconciled figures, a comparison, the last complete data period and a link back to Pramanyx. Ship shared-channel refresh only after proving a click cannot expose the clicker's private data to the channel.

The attachment covers the right business tasks. Its biggest omission is a rule for **whose permissions govern a refreshed message**. Its biggest duplication risk is a second chart engine and seven new agent tools alongside the ones already in use.

## What exists and what is missing

| Area | Evidence in the repository | Work remaining |
|---|---|---|
| Analysis | [Metric tools](../pramanyx/agent/metric_tools.py) already resolve named metrics with grain, filters and grouping. [AnswerEnvelope](../pramanyx/answer/envelope.py) carries figures, exhibits, caveats, follow-ups and provenance. | Persist the authorized query definition, metric versions, comparison window and evidence references behind each message. A new natural-language prompt on each click could silently change the answer. |
| Delivery | [Interactive conversations](../bots/slack/src/bot.ts) stream answers, handle reactions and follow-ups, and post tables, a chart and optional CSV. [Scheduled delivery](../pramanyx/automations/engine.py) separately gates sends, renders summaries and can attach a chart. | Give both paths the same ordered set of KPI, chart, evidence and action blocks. Keep delivery approvals and expose data freshness, metric definitions and caveats. Distinguish measured changes from proposed explanations. |
| Charts | The [browser resolver](../web/components/charts/vega/resolveSpec.ts) and [server export](../web/scripts/chart-ssr-entry.ts) share Vega-Lite and Vega. The [PNG route](../pramanyx/routers/charts.py) uses [resvg](../pramanyx/export/echarts.py). | Preserve the shared resolver. Require visual parity and a measured latency or deployment benefit before introducing vl-convert. Accept a closed chart intent and validated columns, with no remote URLs or model-supplied code. |
| Slack controls | The installed Slack adapter handles block actions, edits and file uploads. The [bot](../bots/slack/src/index.ts) uses Socket Mode. The [manifest](../pramanyx/slackbots/manifest.py) enables it. Both running bots reported `chat:write` and `files:write`. | Check [interactivity settings](https://docs.slack.dev/reference/app-manifest/) for each installation. Register analytics actions. Test date picker payloads specifically, since the installed adapter's generic value reads a selected option or action value. Do not assume it includes the selected date. |
| Identity | [Linking](../pramanyx/routers/slackbots.py) exists. In [the ask route](../pramanyx/routers/investigations.py), `said_asker` treats a supplied principal reference as attribution. | Resolve a verified Slack install, team and actor to the current Pramanyx identity. Check organization, workspace, agent, connection, metric, row and column access on every click, export and reopen. Deny missing or revoked links. |
| Recovery | [Scheduled posts](../pramanyx/slackbots/post.py) claim delivery keys and track uncertain sends. The [turn map](../bots/slack/src/turnmap.ts) remembers posted turns in local JSON. Outstanding conversation work waits in memory. | Persist action receipts and revisions through the existing job ledger. Expire sensitive cached results, scope them to access policy and data version, and record the query, actor, message, revision and outcome. Avoid storing full rows in new action records. |

## Renderer checks

I ran the existing server renderer locally with 13 synthetic inputs at width 760 and 2× raster scale. Eleven produced 1,520-pixel-wide PNGs. This tests the export path, not Slack mobile layout or business correctness.

- Line, donut via `pie`, grouped and stacked bars, waterfall, heatmap, scatter and target via `bullet` all rendered. Check grouping, totals and labels against a known table before accepting them.
- `area` produced line marks without a filled area. `counter` produced text. A trend card needs a baseline, movement and a meaningful direction. Lower return rates are favorable.
- `line_forecast` rendered a line with a band. Separately verify actual versus forecast series and the forecast cutoff. Neither the image nor a model should invent forecast values.
- Direct `sparkline` and `anomaly` requests returned no image. Add compact trends and evidence-backed annotations to shared chart forms. Enable conditional tables with text cues alongside color. Compute YoY, MoM and prior-period results in the semantic layer, including incomplete periods and zero denominators.

## Implementation order and release tests

1. **Private DM with Refresh and Open in Pramanyx.** Keep opaque action IDs in Slack. Store the installation, tenant, actor, channel, message timestamp, query definition, version and expiry in Pramanyx. Acknowledge promptly and run slow work in a job. Only the latest revision may edit the original bot message. A double click, delayed response, listener restart or permission revocation must never duplicate a post or reveal new data. Verify both desktop and mobile. Slack documents [interaction acknowledgments](https://docs.slack.dev/interactivity/handling-user-interaction/) and [edit ownership](https://docs.slack.dev/reference/methods/chat.update/).
2. **Comparisons and exploration.** Add range, comparison, channel, segment, metric and drill controls. Link follow-ups and anomaly investigations to the selected revision. Require identical results in Slack and native Pramanyx for the same authorized query. Test the same DM with a second user, a second tenant, expired controls and changed permissions. Preserve the last good answer on failure and label its age.
3. **Scheduled and proactive delivery.** Reuse [draft automation, monitor and briefing approval](../pramanyx/agent/spotlight_act.py). A shared post must stay within the approved audience's access. Route personal filters to a private result. Recheck sharing policy before uploading files. Test a private DM, a restricted channel, a removed member and a bot without file scope. Audit delivery and surface a text fallback on upload failure.

### Slack-specific corrections to the prompt

- [Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/) authenticates the WebSocket. Apply [signature and timestamp verification](https://docs.slack.dev/authentication/verifying-requests-from-slack/) on HTTP callbacks if introduced. Neither mechanism grants warehouse access.
- Use [Slack file references](https://docs.slack.dev/reference/block-kit/blocks/image-block/) and [the upload flow](https://docs.slack.dev/messaging/working-with-files/). A [private upload](https://docs.slack.dev/reference/methods/files.completeUploadExternal/) and a file shared to a channel have different audiences. Do not assume replacing a chart revokes earlier attachments.
- Provide [accessible summary text](https://docs.slack.dev/reference/methods/chat.postMessage/), image descriptions and concise titles. Respect the [message block budget](https://docs.slack.dev/reference/block-kit/blocks/). Try [native data tables](https://docs.slack.dev/reference/block-kit/blocks/data-table-block/) for sorting already-authorized rows. Changing a business filter must requery the underlying data. Respect [Retry-After](https://docs.slack.dev/apis/web-api/rate-limits/) and reconcile uncertain sends before retrying.

### Translate the seven requested tools into existing operations

| Requested operation | Implementation boundary |
|---|---|
| Generate and render a chart | Reuse [chart selection](../pramanyx/agent/chart_vocab.py) and the renderer. Validate fields, units, size and chart type against an authorized result handle. |
| Compose an analytics message | Extend [the Slack selection](../pramanyx/answer/doors.py) to compose multiple exhibits with a text fallback. |
| Publish or update | Use the governed delivery operation with an approved destination. Updates require a valid message reference and expected revision. Keep raw Slack tokens outside the agent. |
| Investigate an anomaly | Start an investigation with the metric, window, baseline and authorized evidence. Compare contributors and label unproven causes. |
| Schedule a briefing | Use the existing approval-based draft. Show destination, frequency, timezone and data scope before activation. |

## Proposed acceptance fixture

Reuse [BeautyCommerce](../pramanyx/demo/beautycommerce.py) for order lines, costs, channels and refunds. Add deterministic eligible sessions and order attribution for conversion. Orders alone cannot supply its denominator. Freeze the reporting clock and specify currency, refund timing, cost reversals and the business timezone. Use independent expected results for net revenue, gross margin percentage and converting sessions divided by eligible sessions. Include one known channel decline and one partial period. Require revenue to reconcile by channel and compute total rates from total numerators and denominators. Check the insight against those numbers and require a real evidence link for each finding.

**First release gate** — one approved user can refresh a private briefing, change its date, open the same result in Pramanyx and recover after a restart. A different user cannot reuse its controls.

## Phase 1 · Private weekly briefing

In a direct message with The Look Analyst, send `link` and enter the one-time code in **Settings → Integrations → Slack bots → Your Slack account**. Send `weekly briefing` or `weekly briefing ending 2026-12-20`. The default is the last closed Monday–Sunday in UTC. The picker selects the inclusive end of a seven-day window. **Previous week** moves it back seven days. **Refresh** reads the selected period again. **Open in Pramanyx** opens the saved comparison and daily revenue figures. Reopen from the original DM after any edit.

The first implementation supports a linked local operator and a managed Socket Mode bot with interactivity enabled. It requires an enabled agent scoped to one dataset, with approved dated revenue in USD, gross margin in percent and session-to-purchase conversion as a ratio. Rates use whole-period queries. All fourteen daily revenue rows must be present. The read timestamp records when Pramanyx queried the metrics, not an upstream ingestion watermark. Operators can set `PRAMANYX_WEB_URL` to a reachable authenticated web origin. The local fallback is `http://localhost:3000` on the same computer.

The job ledger holds encrypted aggregate snapshots with a seven-day access window and a 1,000-card limit. Controls are bound to the installation, actor, original DM, message and revision. A policy, agent configuration, account link or metric definition change invalidates access. A failed read preserves the last published revision. An interrupted refresh can be retried after the five-minute lease. An uncertain initial send is never automatically repeated. Check Slack before requesting a new card. Expiration and unlinking do not erase content already delivered to Slack.

### Verification · 26 December 2026

| Live DM action | Result | Job time |
|---|---|---:|
| Unlinked request | Linking instructions only | No metric job |
| Linked request | Revision 1, Dec 14–20, $159,152.38 | 18.0 s |
| Refresh | Revision 2, same window and figures | 8.1 s |
| Previous week after API and listener restart | Revision 3, Dec 7–13, $107,943.12 with chart | 88.6 s |
| Calendar selection | Revision 4, Dec 14–20 with chart | 12.0 s |

The message timestamp stayed the same. Independent full-period queries reconciled both revenue totals to the cent. The browser opened the saved result in its original workspace and refused an obsolete revision. The native page was also checked at 390 px width. Denial for a different user, changed permissions, duplicate clicks, lease loss, failed reads and chart fallback were tested in isolation. A physical Slack mobile client, an abrupt crash during a Slack API call, shared channels and enterprise identity delegation remain outside this verification.

## Revised Phase 3 · Continue in Collab

Start in a linked DM with a managed analyst. Select **Continue in Collab** on a weekly briefing or below a completed analyst answer. The browser opens the same analyst in the source workspace. Only the chosen question and its answer move over. Earlier Slack messages and unrelated threads stay out of the import. No public HTTPS endpoint is needed for the local operator on the same computer.

- **Investigate further** focuses the private reply field. A saved daily revenue briefing can answer direct high and low questions from the recorded period, including tied days. New scopes and complex questions use the analyst. A semantic check that timed out on a Slack follow-up cannot supply evidence for the next answer.
- **Discuss with team** requires a channel, a note and explicit confirmation of a preview. A private link gives teammates the note and grants no access to the sender’s DM. Reviewed figures include the displayed values, result cells and caveats, excluding the transcript and SQL. Large tables above 100 rows or 32 KiB of serialized rows require link mode. Both paths keep discussion in Collab.
- **Save question to dashboard** lets the sender review the wording and destination. It starts on demand. Private results do not accompany the question.
- In Collab, replies to imported answers open in a focused thread. Use **All messages** to return to the conversation. Mission reviews retain their surrounding decisions. The conversation list now shows recent messages and selected rooms use the logo palette.

Slack sends the action and opens the browser independently. The server checks the Socket Mode supervisor, DM, linked operator, agent, connection, permissions and workspace. A short-lived click authorizes a personal import for five minutes. A saved Collab link carries no grant. Repeating the action for the same answer or same briefing revision opens the existing encrypted thread. A later revision has its own record. Sharing checks the reader’s team scope at preview and confirmation and rejects a changed preview. Retries of the same confirmed share use one post.

### Verification and next steps

The Look Analyst returned a weekly briefing and an ordinary daily revenue chart in a private Slack DM. Both opened in Collab. After restarting the local service, the same Slack button returned to the same thread. The first live peak question exposed an unchecked timeout fallback. The corrected reading matched the briefing at $37,218.40 on December 20, 2026 UTC. A team snapshot was previewed and canceled. Confirmed posts and access changes were tested with isolated fixtures. No live room posts or dashboard saves were made.

Next, prioritize unread boundaries across devices, thread subscriptions, notification preferences and message editing with history. Validate a delegated multi-user installation and separate senders and readers before extending private imports beyond the linked local operator. Track time to first usable answer, successful follow-ups and return visits to Collab independently of Slack message volume.

## Revised Phase 4 · Collaborative investigations

Open an imported briefing or analyst result in Collab. Select a chart mark or use **Analyze a point** to choose a row and measure. If a mark maps to multiple rows, select the exact row manually. **Compare saved values** calculates a difference from the recorded cells. The server reads them from the visible thread and captures the selection, source, available definition versions and caveats with the question.

For a pair of daily revenue points in a private Slack briefing, **By acquisition channel** and **By country** read both days under the original analyst and filters. The breakdown is withheld if the definition changed, the scope cannot be recovered, or either day fails reconciliation to the cent. An older filtered briefing without structured filters must be refreshed. A contribution measures part of the change. Establishing a cause requires additional evidence.

Use **Discuss with team** to preview a note with a private link or a reviewed snapshot. Only a confirmed snapshot makes the figures available for investigation in that room. The breakdown snapshot includes grouped rows and the briefing scope. The private conversation and SQL stay out. A reader can annotate a point or ask two available specialists the same question. Each receives the selected evidence independently. Compare the replies and inspect their supporting evidence in the thread.

### Verification · 27 December 2026

In the existing private Collab thread with The Look Analyst, December 19–20 revenue rose from $25,754.80 to $37,218.40. An initial open-ended request for channel contributions was unverifiable. The same question on the new governed path returned five groups, led by Search at +$8,355.17. After an API restart, the original chart, comparison and channel breakdown reopened. A new country query returned 12 groups, led by China at +$6,359.15. Each breakdown independently summed to the $11,463.60 increase.

The live team preview was canceled. Confirmed sharing, annotations, retries, changes in access and independent specialist replies were exercised in isolated tests. The targeted backend suite passed 194 tests and the frontend suite passed 64. Slack delivery tests used mocked sends with DNS available for host validation.

## Revised Phase 5 · Proactive intelligence and decision workflows

Open **Watch & decide** on a weekly briefing in a private analyst thread. A newly shared, reviewed briefing snapshot with structured filters also supports a separate team watch. Sharing a note, a link or figures never starts a watch. The preview names the audience, analyst, filters and measure. A channel watch makes future readings and decisions visible to that channel. It requires a separate explicit start. Existing Slack schedules are independent.

- Choose revenue in USD or session conversion. Set an increase, decrease or either direction and a relative percentage threshold. Conversion is displayed as a percentage. Its alert compares relative change, not percentage points. A zero baseline has no relative verdict.
- Preview the two latest completed UTC days. Starting rechecks that exact evidence, metric version, thread and analyst. The first matching pair posts once. Checks run daily at 01:00 UTC. Optional quiet hours defer delivery and the next scheduled read until the chosen UTC hour. A manual check can still record evidence during quiet hours.
- **Review decision** on an alert opens the same encrypted Business Fabric history. The starter controls the watch until an accepted handoff. Existing readers can inspect the record. The owner can propose a decision with a target for the watched metric and a UTC review date, then separately approve or decline. No business action is executed.
- **Acknowledge** records that the owner saw an open incident. **Add correction** saves a dated note against the latest breach for existing readers. Earlier notes and original readings stay in history. Neither action closes an incident or sends a message. Only **Check now** or a scheduled check with a fresh comparable reading outside the alert condition confirms recovery.
- For an active team watch, choose **Hand off watch**, enter the member’s exact sign-in ID, then choose **Review handoff** and **Confirm offer**. The owner can **Cancel handoff** while it is pending. The named member opens or refreshes the same watch, selects **Review handoff**, then **Confirm takeover**. Both people must still be authorized for that channel and source. Control of the watch, pending decisions and future checks moves together. The former owner keeps only their existing reader access. No invitation or channel message is sent. Private analyst watches stay with their starter.
- **Measure follow-up** records a fresh reading. Before the due day closes, it reports progress only. After close, a manual or automatic review compares the due day's value with the approved target. A missed or met target alone establishes no causal effect. **Stop watch** disables automatic checks and notifications. **Close without verdict** ends an open review while preserving its evidence.
- The Fabric scheduler revalidates current access, policy, connection, workspace, agent and metric definition. The encrypted journal and refresh grant persist across restarts. A delivery retry reuses a stable message key. If a grant stops, inspect the error and preview a new watch once access and data are available. After an extended outage the watch checks the latest completed pair and the outstanding review date. It does not backfill an alert for each missed day.

### Verification · 27 December 2026 local time

In the private The Look Analyst thread, a 5% watch reported a 6.23% decline in daily revenue from $29,401.42 on December 24 to $27,568.89 on December 25 UTC. The receipt, proposed decision and approval survived API restarts. A live follow-up after restart read $27,568.89 and correctly left the still-open December 26 UTC review without a verdict. Rechecking the same pair produced no second alert. The temporary watch was stopped and the labeled test review closed. No team or Slack post was made.

Isolated tests exercised restricted channel access, delivery after an interruption, quiet hours, definition changes, missing readings and the automatic end-of-day verdict. The gross-margin calculation explanation is available on the figure by hover or keyboard focus. It is omitted from revenue replies, including earlier sealed replies when reopened.
