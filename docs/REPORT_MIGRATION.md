# Moving a filtered revenue report

## Evaluate the source

Open **Semantic Layer → Import → Portable definitions → Move report** as a signed administrator in an authorized workspace. Use **Load example inventory** to see the supported JSON. Replace the example only with a redacted inventory you are authorized to move. Click **Inspect inventory**. This is a read-only assessment. A missing query, incompatible statement, unknown principal or deferred asset blocks installation. Inspection needs no provider token.

The supported source is a normalized, synthetic Databricks-style inventory. Databricks remains in Preview. Its actual workspace export and API have not been qualified. Each inventory has format `inventory/1` and uses these fields.

- A [portable definition](PORTABLE_DEFINITIONS.md) with a single logical source and named role requirements.
- One saved SQL metric selection. The exact supported form is `SELECT MEASURE(net_sales) AS net_sales FROM order_book` with the chosen metric and definition identifiers. The source ID must equal the logical root. No uploaded SQL is executed.
- One dashboard with a title, matching saved query ID, metric and inclusive UTC period. The cutoff checks coverage. It does not reconstruct earlier database states.
- The complete list of logical principals and any unsupported asset IDs. List any schedules, arbitrary apps, notebooks or other unsupported dependencies here. Remove them from the proposed move only after reviewing the impact. This import never activates them.

## Install and compare

1. Map the schema, table and fields to preloaded data. Explicitly map the owner requirement and each read role to different existing groups. A label only describes a requirement. Review actual membership in the destination before approving. No groups or grants are created.
2. **Review destination** verifies live types, field mappings, identities, definition conflicts and local metadata. Review the calculations, conditions, names, dates and audience. Corrections or different labels in the destination are a conflict. An administrator can choose a new ID and update the corresponding statement to keep both versions.
3. **Confirm report import** saves the query, definition and dashboard defaults together as one generation in the scoped catalog. A retry requires a fresh review. Identical imports reuse the saved version. Older ordinary definitions cannot silently gain a dashboard. A later reviewed definition revision keeps the layout if compatible. Returning an older file cannot overwrite it.
4. In **Reports**, open **Show saved SQL** to inspect the generated read for your mapped roles. This query stays with the report. It does not create a workspace-wide SQL Editor shortcut. **Run metric** uses current reader permissions and the normal query budget. Change dates to compare the same filter in each installation. The wider report also exposes its supporting measures. Choosing one display metric does not restrict access to those measures.
5. To use the report in a private app, open Apps, create or edit a draft, add the Report module and select **Choose portable metric**. Choose the migrated report and dates, click **Apply to app**, then **Done**. Runs are manual. The module pins the connection, workspace and revision and excludes live results from preview images. Published views and group previews withhold the portable read. Full dashboard layout interchange is outside this trial.
6. Keep the source available. Use **Export report** as an administrator, inspect the output and import it on the other installation through **Open report file**. Going back uses the same process. There is no background replication or automatic cutover.

## Verify outside the app

Use a trusted copy of the [standalone reader](../scripts/inspect_report_package.py) with Python 3.10 or newer on a Unix system. Run it from a regular directory with a new extraction path.

```sh
python3 -I -S scripts/inspect_report_package.py order_book.report.json --extract reviewed-report
```

The JSON envelope contains each named UTF-8 file and its SHA-256 digest. Checksums detect damage. Confirm the publisher and provenance independently. The installer regenerates the entire package including SQL. The reader checks file structure and integrity only and never executes SQL.

Review the definition, dashboard, dependency graph, evidence index and logical SQL files. The evidence index includes a definition fingerprint and revision. Source permissions, credentials, conversation history, physical bindings, data and receipts are omitted. The export contains authored labels and predicates. Treat them as sensitive metadata and inspect before sharing.

Only execute a reviewed statement for a permitted role against read-only data under matching native policies. SQL predicates alone cannot enforce access. The generated SQL uses a logical schema named `main`. Use existing views with those logical names or independently review substitutions. Confirm the grain check and units, all filtered totals and the expected denials. If results or access differ, keep the source report.

## Reproduction

In disposable builds only, run [the two-installation trial](../scripts/verify_report_move.py) and [the private app trial](../scripts/verify_migrated_dashboard.py) with the C0 fixture directory and distinct fresh output paths. Both use [the C4 trial environment](REPORT_ROUTES.md). These scripts use synthetic data, real local databases, signed isolated identities and Google Chrome. No invoice, remote warehouse, service account, publication or outbound delivery is required.
