# One investigation across Coworker, Ask and Data Canvas

The [Business Fabric plan](BUSINESS_FABRIC.md) supplies the source events, object identities
and permissions for this workflow. A mission can have many sessions. A retry of an existing
event must resume the same work or return its receipt.

**Design proposal.** The [Databricks Omnigent article and diagrams](https://www.databricks.com/blog/how-databricks-runs-700-software-factories-omnigent) show how a durable session can connect an external trigger, a workflow, a review and a board. The proposal below applies that pattern to governed analytics. The unified board and external adapters are future work.

## Start with a sales investigation

A monitor flags a sales decline. A Slack reply asks whether a change in return policy explains it. Coworker opens the same investigation, Ask shows the metric definition, and Data Canvas displays the segments behind the change. The analyst can steer a blocked step from any surface. The session retains the original question, evidence and approval history.

1. Resolve the caller, workspace, connection, approved metric and allowed time range. Ask for clarification if the definition is ambiguous.
2. Pin the workflow revision, source snapshot references and read budget. Give separate workers the definition, filter and data comparisons that are ready to run independently.
3. Check grain, freshness, row permissions and numerical reconciliation. Report missing snapshots or unexplained residuals. Stop when the evidence cannot support attribution.
4. Replay protected questions. Require human review before publishing a definition or sending a reply outside the workspace. Bind the approval to the result digest, recipient and current authorization. Recheck all three before delivery.
5. Record the outcome. A correction becomes a review candidate. Only an approved revision with passing replays can replace the governed definition.

## Extend existing components

| Existing component | Proposed change |
| --- | --- |
| [Slack bot](../bots/slack/src/bot.ts) and [arrivals](../pramanyx/routers/arrivals.py) | Map a verified event to a new or resumed session by installation, channel and thread. Start with Slack, then add GitHub, Jira, Linear and PagerDuty one integration at a time. |
| [Automation graph](../pramanyx/automations/graph.py) and [versions](../pramanyx/automations/versions.py) | Pin the revision per run. Let the outer graph decide which dependencies are satisfied. Inside a step, enforce a maximum attempt count, time and spend. Surface failed checks to a person. |
| [Goal teams](../pramanyx/routers/goal_teams.py) and [work scopes](../pramanyx/routers/work_scopes.py) | Store a root session ID on every child job, result and checkpoint. Intersect initiating and current permissions on resume. Isolate worker context and pass typed outputs between steps. |
| [Agent Runs](../web/components/runs/AgentRuns.tsx) | Add a board view, with deep links from conversation turns and charts. Open the selected transcript, evidence, step inputs and intervention controls in context. |

## Session controls and failure cases

Keep an append-only event stream per organization, workspace and session. Reject stale commands using an expected revision. Record who requested each change. A stopped session cannot resume implicitly. A worker that lost its lease cannot commit results. Record outbound delivery intent and a stable idempotency key before sending. Reconcile ambiguous delivery outcomes before retrying.

The board derives its columns from state. Drafts await submission. Running shows active steps. Needs review lists blocked or failed checks and names the next decision. Completed results stay unread per viewer until opened. Closed sessions retain their history. Moving a card can request an allowed transition, never bypass an approval. Hide unrelated controls in conversation views.

For inbound events verify the provider signature and timestamp, deduplicate on tenant and event ID, and map the sender to a permissioned identity. Treat payload text as untrusted. Keep [token hooks](../pramanyx/routers/hooks.py) separate. Reject unknown senders, revoked users and cross-organization thread references. Repeated events must produce one session and at most one approved delivery.

## First release test

Start from a synthetic inbound Slack event. Confirm a single session in all three surfaces. Interrupt one worker, resume from its checkpoint, block publication with an intentionally failing replay, repair the definition and rerun. Revoke the approver before delivery and verify the prepared message remains unsent. Repeat with two organizations using the same display name. Record the transcript, event IDs, permission decisions and delivery receipts in the test report.
