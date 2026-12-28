# Investigating a retail decline

## Start with an approved report

On a local DuckDB or socket PostgreSQL connection, use Semantic Layer → Import → Portable definitions → Move report → Retail template. Map the schema, table and seven columns to the actual order source. Choose the three existing groups. Check each definition with the accountable owner before confirming the import. This records the reviewing administrator and the approved report revision. The setup checklist is a human confirmation, not independent verification of the source or an electronic signature from the owner.

One row must represent one order. This template uses integer USD cents, completed sales on order date and completed-order refunds on posting date. Cancelled sales are excluded. Days are inclusive UTC dates. A refund posted on a different day affects that day's net even if the original sale was outside that day. For split refunds across posting days or multiple currencies use a different definition. The one-row template cannot represent those cases.

## Work through the change

1. A signed analyst with report access chooses a closed period on Net sales. **Explain decline** runs two fresh, metered queries, first the preceding equal-length period and then the selected period. Ensure both are within definition coverage. The two reads are sequential and do not share a database snapshot. If a decline is present the product opens a manual watch. It never schedules rechecks.
2. Compare order counts, gross sales and posted refunds. Check the definition revision and SQL receipts before recording a finding. A reconciliation explains the arithmetic. Business causes require additional evidence.
3. The starter can explicitly record a private decision in their own name once a finding is recorded. **Offer handoff** makes the incident available to the named member with equivalent report access. Ask them to open Decision log → Retail cases on that connection and accept. The offer can be cancelled until acceptance. No invitation is delivered. A handoff leaves the decision with its original owner.
4. The owner can use **Recheck outcome** to read the selected dates again. A change keeps the original evidence and reopens the private decision. Repeating the same values records a fresh receipt without another notice. The Inbox item links back without amounts. Enter a review note to mark the correction reviewed. There is no payment or refund operation.
5. Report access, effective policies, workspace, definition generation and scope are checked again on access. A changed mapping can make previous evidence unavailable. Only the decision owner sees their notes, outcomes and Inbox entry. No one gains catalog rights through an offer.

## Qualification

The signed Slack mapping applies only to a completed private answer bound at source, an existing verified identity link and the linked bot owner. The local exercise simulates the Slack event and uses actual signed browser sessions for Collab. It does not enable delegated provider access or prove account-wide Slack replacement. It is a separate identity and client check. The investigation starts from the migrated report.

Use `scripts/verify_retail_case.py` and `scripts/verify_slack_continuity_ui.py` only in a disposable built checkout with fresh output directories, an isolated HOME, state, disabled schedulers and no inherited service credentials. The first uses the test web server at localhost port 3001 and API port 18381. The second allocates temporary loopback ports.
