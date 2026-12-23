# What Pramanyx can learn from OpenWorkspace

**Recommendation** — Let someone reopen a decision from a conversation, a Page or an
approval and see exactly what supported it. Start with one mission in Business Fabric.
Keep the source records in their existing systems. This is a design proposal based on
the upstream repository, without installing it or adding a service.

## One retail decision

A returns manager asks whether to increase staffing. In the retail sample, **60 items**
were returned across **30 orders**. Staffing by item and staffing by parcel could lead
to different decisions. Neither number tells us how many parcels arrived. The manager
should be able to point to the line in a Page that makes the assumption, ask Operations
to verify it and withhold the staffing change until the evidence is available.

Northwind's **64,942.69** is freight on wholesale orders. Showing it alongside returns
is useful for checking separate sources. It cannot establish the cost of a retail return.

## What to borrow

| Upstream pattern | Where it fits | First check |
| --- | --- | --- |
| [Projects](https://github.com/dream-num/openworkspace/blob/main/modules/projects/README.md) preserve links to original records and distinguish participation from sharing. | Open a mission from Coworker, Inbox or a Page. Show the same pending question and the evidence that this viewer may inspect. | Remove a reader from Finance while the mission is open. A refresh, search result, notification or agent must never reveal the withdrawn figures. |
| [Decision evidence](https://github.com/dream-num/openworkspace/blob/main/docs/decisions/0089-decision-evidence-anchors-provenance-stances.md) identifies a specific passage and distinguishes stated positions from inferred ones. | Cite a Page block, metric revision, chart point or result cell. Keep the unit, time window and source revision alongside the decision. | Change the definition from items to orders. Mark dependent decisions for review. Leave unrelated freight evidence intact. |
| [Approvals](https://github.com/dream-num/openworkspace/blob/main/modules/approvals/README.md) version templates and attachments and resolve eligible reviewers. | Keep one request ID and one decision history across Inbox and mission discussions. Show the change since the last review. | Approve an older revision from a second tab after the recipient changes. Reject it and preserve the unsent draft. |
| [Automation](https://github.com/dream-num/openworkspace/blob/main/modules/automation/README.md) checks prerequisites and rechecks the condition before making a change. | Preview the target, affected records, cost and stop conditions. Recheck authority and risk after every pause. | Let the alert resolve before the operator approves. Record why execution stopped and avoid an unnecessary delivery. |

## Smallest useful implementation

1. **P0 — Cite and reopen.** Extend the existing [mission review](../pramanyx/record/mission_review.py)
   and Page citations with a source-owned locator and immutable revision. Resolve access at
   read time for both the person and any delegated agent. Never copy restricted snippets
   into the mission index. When a location disappears, report the missing evidence
   without silently redirecting to another passage.
2. **P1 — Ask for a decision.** Put one contextual action next to the disputed claim.
   Route it to an eligible reviewer through the existing Inbox. Bind approval to the
   exact action, recipient, evidence and revision. A model can suggest a position.
   Only an explicit action by an eligible reviewer records consent.
3. **P1 — Close the loop.** Subscribe to changes for the cited records. Recheck the
   affected decisions, group duplicates and show one actionable update. Track the
   measured outcome separately from the proposal. Keep missing outcomes unknown.

Start with two browser sessions, a manager and a restricted analyst. Test a correction,
a permission withdrawal and a retry after an uncertain response. Pass only if the
authorized reader can recover the decision, the restricted reader cannot reconstruct
it, and no external action happens twice. Measure time to find the source and time to
resolve the correction against the current flow.

Keep the existing editor and navigation. A second document store, chat client or
approval queue would give people more places to reconcile permissions and decisions.
Defer historical message mining. Let teams explicitly attach earlier evidence.
