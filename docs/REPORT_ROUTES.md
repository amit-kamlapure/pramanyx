# Manual report routing

Open **Semantic Layer → Import → Portable definitions → Reports**. The normal **Run report** button always uses the current connection. The optional **Execution routes** comparison is for a signed reader in both the mapped owner group and an approved read group on each copy.

## Register the pair

Use [the portable definition workflow](PORTABLE_DEFINITIONS.md) to review and import the same single-table definition on both local copies. Choose a local DuckDB file and Unix-socket PostgreSQL. On each connection an administrator opens **Execution routes**, reviews the registration JSON, sets the peer to the other connection ID, and saves. For example, adapt the times and prices to your actual snapshot and use a different peer on the second connection.

```json
{
  "id": "order_book",
  "revision": 1,
  "peer_connection_id": "other_connection",
  "snapshot": "retail_1",
  "captured_at": "2026-12-28T00:00:00Z",
  "expires_at": "2026-12-29T00:00:00Z",
  "allow_summary": true,
  "expected_bytes": 2048,
  "card": {
    "source": "Illustration only",
    "effective": "2026-12-28",
    "platform": "0",
    "statement": "0.04",
    "egress_per_mib": "0"
  }
}
```

A matching snapshot label is an administrator assertion. Both registrations must allow aggregate movement. Use false to suspend it. Every edit creates a new generation and previous approvals cannot authorize changed definitions. Times need explicit offsets. The snapshot must be valid now and cover the requested UTC cutoff date. Each report also has its own period bounds. This pilot compares what is visible at read time. It does not reconstruct earlier database states.

## Compare and decide

1. Set the report dates and click **Execution routes → Compare routes**. Each eligible candidate runs a real uncached SQL check under the current reader's policy. One check per engine can be metered here, then again on confirmation. [SQL budget enforcement](SQL_COSTS.md) applies independently to each dispatch. The optional route card is a per-read planning estimate. Use null for an unknown card. Neither card replaces an invoice.
2. Inspect the snapshot, registration version, price source, observed time and exclusions. Smaller high and then low USD estimates rank first. Observed time only resolves equal prices. An unknown price has no rank. Local observations do not predict remote queue times.
3. Choose **Use current** or **Use alternative**. There is no automatic switch. Any changed terms or results invalidate the review. Recompare after a refusal. Recent route receipts show the original decision, both candidates and the selected SQL receipt. They are private to the reader and require current access. Reopen the same report to inspect them.

Each engine computes aggregate measures and a single SHA-256 fingerprint of sorted, typed row hashes over the visible mapped fields. This covers differences in unused columns, duplicate rows, nulls and offsetting changes. Source rows are not copied between engines. Values must agree exactly as returned, including ratios. Cross-engine differences can cause conservative refusals. If the original read fails there is no basis for a comparison. If only the alternative fails it is excluded.

This is a read-only equivalence trial. It scans and sorts all visible inputs, including rows outside the measure dates. Use small approved copies. There is no distributed snapshot lock, permanent rerouting, arbitrary query translation, joined report comparison or remote engine certification. Reproduce the signed browser journey with `scripts/verify_routes.py` using a disposable build and the C0 reference fixture. Never run this drill against an installed service.
