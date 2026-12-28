# Portable definitions v1

In a signed workspace, choose the destination connection, then open **Semantic Layer → Import → Portable definitions**. Under **Map a definition**, choose **Load retail example** or paste the JSON copied from **Reports → Review or export** on the origin. Only the definition travels between installations. Confirm that each label, alias and filter value is safe to disclose before copying.

An administrator enters the destination schema, tables, columns and existing group IDs separately. For the [synthetic example](../web/lib/portableExample.json) the example mapping starts with identical names. Map the logical field `refund_date` to `payout_day` if that is its name in the target database. For example, the following JSON replaces the empty `groups` object when these three groups already exist.

```json
{"steward":"curators","unrestricted":"finance","western":"regional"}
```

Choose **Review mapping**. Resolve every missing field, incompatible type, duplicate name or group conflict. Review the full definition and mapping as well as the change list. **Confirm import** accepts only the reviewed version. A new revision supersedes the previous version. The metastore retains the previous definition, reviewer and mapping. Importing the same version and mapping again creates no revision. Change a label or mapping by increasing the revision.

Reader groups may now open **Reports**, select dates, check **Estimate** or **Run report**, and use **Show source units**. Anyone outside the mapped groups sees no report. An administrator can inspect a definition without gaining permission to run it.

## Contract

The application OpenAPI schema for `PortableImport` describes all fields. [PortableDefinition](../pramanyx/semantic/portable.py) is the input and export format. Unknown fields are rejected. Existing unstructured or SQL-based intake bundles remain separate. This release moves definitions authored in this format. It cannot infer financial semantics from arbitrary SQL or convert an entire legacy workspace.

| Field | Interpretation |
|---|---|
| version, id, revision | Literal `portable/1`, stable package name and positive monotonically increasing revision. The package name is scoped by organization, workspace and destination connection. |
| sources, root | Local logical source IDs. Every source declares a grain key and named fields of type integer, date or text. Field IDs are unique within a package. A target maps every source and every field exactly once. |
| joins | Named left joins from the root foreign key to a dimension grain key in the same schema. Supports many-to-one joins. Empty results, duplicate fact keys, null keys or a join that repeats a visible fact withhold totals. Unmatched dimension values are null. |
| metrics | IDs, labels, synonyms and closed calculations. Sum integer minor units or count non-null fields, with inclusive date filtering and equality filters on text. Rows outside the allowlist are excluded. A null date or value contributes nothing. No qualifying sum contributes zero within a nonempty authorized dataset. |
| derived metrics | Difference of like units or ratio of two base aggregates for the full period. A zero denominator returns null. The retail definition includes completed sales by order date and completed refunds by posting date. Earlier orders can contribute a refund. Cancellations have a separate count. |
| calendar, valid_from, valid_to | UTC calendar dates with inclusive endpoints. End must not exceed cutoff or declared coverage. No timestamp conversion. The coverage declaration requires independent verification by the destination. |
| owner_requirement, access | Logical stewardship and reader roles. Destination group IDs, member names, physical tables, sign-ins, grants and secrets stay outside the definition. Existing grants and row policies continue to apply. Group membership is checked on each read. A deleted and recreated group needs a new review. A reader with several roles receives their union within current source restrictions. |
| lineage | Explicit measure inputs, filters, date keys, source fields, join IDs and dependency edges. The meaning fingerprint excludes presentation labels, synonyms and revision. Approval covers those, the local mapping, live types, reviewer and destination generation. A matching fingerprint alone conveys no permission or proof that two datasets agree. |

## Reproduction

Use a fresh isolated checkout with its production web build on loopback port 3001 as in [the retail benchmark](RETAIL_BENCHMARK.md). Use distinct fresh output folders. Keep schedulers disabled, enable the synthetic lab using local PostgreSQL binaries and set HOME and the state directory inside the isolated tree. The tests sign in with disposable identities.

```sh
python scripts/verify_portable.py "$REFERENCE" "$OUT/transfer"
python scripts/verify_catalog_paths.py "$OUT/catalog"
```

The second script runs its own ephemeral web and API pair. The first sends invented inputs through the visible application and compares the results to the locked answer file after observation. Verify the [catalog adapter limits](CATALOG_PORTABILITY.md) separately. External services, large-scale workload suitability and production access controls remain unqualified.
