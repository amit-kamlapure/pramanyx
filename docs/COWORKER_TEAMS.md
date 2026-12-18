# Coworker teams

Ask, Data Canvas and new Coworker data conversations use the same routing rules. Ask a question in normal language. A direct lookup stays on the fast path. Diagnostic questions go to one investigator. Multiple independent approved measures or separate numeric cuts of one measure can go to a team. The composer signals potential team usage before submission. A team can use up to seven inference requests. Only a submitted question starts work.

- “Show Northwind order freight” reads the approved total.
- “Investigate Northwind order freight by shipping country” asks one analyst for a breakdown. When the configured keyed provider lacks a key, an eligible local sign-in can select one approved reading, one numeric filter and one direct grouping. This fallback cannot prove causes.
- “Reconcile Northwind order freight above 100 and at or below 100 against total freight” checks three readings in parallel.

Use `/quick`, `/agent` or `/teams` before the question to override a turn. Selecting Agent from the command menu keeps that mode until dismissed. A saved agent, attached file or focused page keeps its original scope. A saved agent cannot use a team to expand its access.

## Investigations in chat

Name each source and the measure you need from it. Include a measure from the current source. For example, in the Thelook returns canvas, ask “Show returned item count for sale price over 50 and the top three shipping countries by order freight from Northwind sales review for 2017. Apply the year only to freight.” To reverse the ranking, ask “Same review, but show the bottom two countries.” Follow-ups reuse the preceding instructions for up to four preceding turns and run fresh checks.

- Use up to four accessible connections in the current workspace, with at most one single-connection canvas per connection. From Data Canvas, name the peer canvas explicitly. A connection name cannot widen a canvas. Use unique full names.
- A planner and a separate review call use the same inference binding. The planner can select one to six approved readings. Each can have three filters, one direct grouping and a date window on its approved date field. Ranks return up to 25 groups. A breakdown reaching 1,000 groups is withheld to prevent ranking a truncated result. The whole answer is limited to 240 rows.
- The service validates the plan and rechecks access and definition revisions before parallel execution and before display. The source panel includes the verified readings and plan references under **How it was answered**. A failed check withholds the combined result.
- Separate sources are displayed side by side, without row joins or arithmetic across connections. Differences and percentages require the same measure. Reconciliation requires an additive total and two complementary groups. These workflows cannot take external actions.
- A multi-source result stays in the open conversation and is excluded from saved chat history and subsequent model history. Copy or download only into destinations authorized for every source. Ordinary audit and usage logging still applies. A combined answer has no single-metric publication receipt.

## Manual teams

A manually reviewed team uses one connection and one optional numeric cutoff per assignment across all dates.

For manual review, select **Work with a team** in Coworker or submit `/team` without a goal.

**Plan tasks** spends one request and saves a private plan. Inspect each assignment, measure and cutoff. **Run team** starts two to four specialists concurrently. Each independently selects a governed metric call from its brief. Disagreement with the plan prevents that read. The reviewer checks the selections against the goal. Pramanyx calculates the differences and verifies reconciliation before the lead can deliver a result.

The budget includes planning, one call per specialist, review and synthesis. Five to seven requests is a limit on calls, not on tokens or price. Expand the usage line for the individual requests. **Stop team** prevents later stages. Requests already in flight may still incur usage. **Recent goals** reopens an investigation on the same connection. **Follow up** includes the preceding question in a fresh plan. **Draft in chat** prepares an unsent message.

## Operating boundaries

- The inference provider receives the question, the prior question for a follow-up, eligible metric and field names, requested cutoffs, assignments and check outcomes. Computed figures, rows, credentials and generated SQL are excluded from model prompts. Do not include private values in a question.
- The configured inference provider is subject to organization policy. On a loopback-only, single-operator installation the personal Codex sign-in can be used when allowed. Explicit denial disables team planning. The local plan chooses its default model.
- The service stores encrypted run records in the evaluation store. History is scoped to the operator, organization, workspace, policy, connection and metric revisions. The latest 25 matching owner records are considered for display. The UI list limit does not delete older records.
- Each reading uses its own governed execution plan. Reads can see different source versions during concurrent ingestion. A matching sum checks arithmetic only. It does not establish a common snapshot or rule out missing records with zero contribution.
- Each API worker admits two executing teams and up to eight parallel specialists. Closing the dialog leaves the service running. The background job runs inside the API process. Interrupted jobs time out after ten minutes without automatic retries.

## Browser regression scenarios

Use an isolated demo with the two approved theLook item counts and Northwind order freight. Live tests use the configured inference provider.

1. Ask whether the total theLook returned item count matches the two sale price groups above 50 and at or below 50. Check the proposed filters before running. Expect 12 plus 48 to equal 60. Expand evidence and verify the returned status and source table.
2. Ask for both returned and completed counts in those two price groups. Expect four distinct assignments, both labels on the summary, and completed counts of 96 and 384.
3. In Northwind Retail, reconcile order freight above 100 and at or below 100. Close the team dialog during execution. Reopen from recent goals and confirm 43,579.03 plus 21,363.66 equals 64,942.69.
4. Ask for the difference using the five-request limit. Expect a gap of 22,215.37 in favor of the higher group. Check the usage details. Repeat and stop during specialist work. Reopen to verify there is no delivered answer.
5. Request a city forecast and email delivery. Expect clarification without a run button, warehouse read or email. On a connection without eligible metrics, planning must be disabled.


6. Run the same operations review from Coworker, Ask and Data Canvas. Name both canvases. On the demo, expect 12 returned items above 50. Verify the 2017 freight ranking in SQL Editor against Germany 6,232.55, USA 5,819.37 and Austria 3,745.65. Confirm that an empty 1997 ranking returns no figures.
7. Request all dates, then change only the ranking to the bottom two. Verify that the item counts stay unchanged. Ask to add freight and returns together, then try a bare peer connection from Data Canvas. Neither request should produce a combined total.

## Reuse an approved grouping

Ask **Show match fields for Northwind dispatch and Northwind sales review**. A result lists available fields for each reading. Check that both represent the same business concept. Matching uses two independently scoped aggregations, never a Cartesian join of source rows. Up to 240 groups per source and 120 matched pairs are supported. An incomplete, masked or ambiguous result prevents the comparison.

- **Save shared identity Country for Northwind dispatch.ShipCountry and Northwind sales review.ShipCountry** records a private mapping for this source pair.
- **Match Northwind order freight from Northwind dispatch with Northwind order freight from Northwind sales review using shared identity Country** rechecks both scopes, definitions and field origins. Use the two source names in each request.
- **List shared identities for Northwind dispatch and Northwind sales review** shows available mappings. **Forget shared identity Country for Northwind dispatch and Northwind sales review** removes that approval.
- **Match Returned item count from Thelook returns with Northwind order freight from Northwind sales review by calendar month** requires identical calendar months including the year. For a seasonal analysis, end the question with **by month of year** instead. This option sums additive readings for each month across years. Check the coverage dates on each column before comparing different periods.

Use **Find knowledge about freight** to search authorized references without adding search results to the model context. **Check again** refreshes access. Close the lookup before resuming analysis.

## Pause, reopen and resume

Select **Pause after readings** on a proposed team plan. Reopen **Recent goals** and choose **Resume review**. The reviewer and lead reuse the encrypted readings. A caller may dispatch separate assignments to different replicas. The coordinator picks up unclaimed assignments when the browser leaves. After an interruption, completed steps survive. A timed-out stage may already have spent model tokens, so retrying uncertain stages requires explicit additional budget. A fresh execution epoch prevents late workers from publishing results into the resumed run. Changes to the model binding, policy or metric revision require a new plan.
