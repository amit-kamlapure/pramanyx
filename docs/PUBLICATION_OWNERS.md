# Review publication ownership on a local installation

Run the read-only report from the source root as an operator with authorized access to the installation's SQLite stores. Use the ledger and role database from the same installation and period. Supply the organization explicitly.

```sh
python scripts/publication_owners.py "$HOME/.pramanyx/state/system.db" \
    --org default --rbac "$HOME/.pramanyx/state/rbac.db"
```

The command prints aggregate counts. It opens existing files read-only and does not import or start the application. Omit `--rbac` for ledger counts alone. Use `--installation-counts` only for an installation-wide review. The additional schedule and Collab totals cannot be attributed to the selected organization.

## Interpret the counts

- `current_ontology_appointments` counts the latest published release at each current scope. A handoff belongs to one specific artifact. An earlier release’s appointment cannot cover a replacement. An unassigned release needs a decision from a signed organization administrator. For an unverifiable record, check the release version and stored handoff before acting.
- `ontology_releases_by_actor` describes the original publication. Original attribution stays intact through a change of owner.
- Account checks compare each recorded person to that organization’s directory and role records, including departure and inactive flags. A local match still requires a live identity and workspace access check. A sheet creator or guide publisher is a historical attribution. Staff transfers, account aliases and directory changes require separate review. Counts represent records, not distinct people.
- Historical deliveries, unpublished drafts and disabled schedules have separate counts. Preserve unknown authorship for old records. Check the current approval state in the product before publishing.

## Complete a handoff

A signed administrator opens **Ontology → Connection → Release** in an authorized workspace. Review the version and the current owner, then use **Assign owner** or **Change owner**. Select an existing active member with workspace catalog access. A confirmed handoff appends an audit entry without granting access. If the release or owner changed during review, reload before deciding. Repeat the report and reconcile outstanding entries. The report never grants permission, changes an appointment or signs off a release.
