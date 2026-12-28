"""Local SQLite operator check. Counts only. Never decrypt content or open the app's writable stores."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


def identity(value):
    """Conservative provenance classification. A string does not prove directory membership."""
    name = str(value or "").strip()
    if name.removeprefix("user:").strip().casefold() in {
        "",
        "default",
        "anonymous",
        "person",
        "local operator",
        "unknown",
    }:
        return "missing_or_placeholder"
    return "user_stamp" if name.startswith("user:") else "other_stamp"


def account_state(db, org, principal):
    """A local directory match does not certify present access to a workspace."""
    if identity(principal) != "user_stamp":
        return "no_person_stamp"
    user = principal[5:]
    if (
        not user.isprintable()
        or ":" in user
        or any(c.isspace() for c in user)
        or user == "*"
    ):
        return "no_person_stamp"
    active, assigned, departed = db.execute(
        """SELECT
             (SELECT active FROM accounts.people WHERE org_id=?1 AND email=?2),
             EXISTS(SELECT 1 FROM accounts.role_assignments WHERE org_id=?1 AND user_id=?2),
             EXISTS(SELECT 1 FROM accounts.staff_departures WHERE org_id=?1 AND person=?2)""",
        (org, user),
    ).fetchone()
    if departed or active == 0:
        return "inactive_or_departed"
    if active == 1 or assigned:
        return "local_match_needs_access_review"
    return "no_local_match"


def appointment(db, org, head):
    """Match release_owner._state by exact current artifact, never by publisher."""
    if not head["artifact_id"]:
        return "unverifiable", None
    last = db.execute(
        """SELECT conn_id, json_extract(payload,'$.release_id'),
                  json_extract(payload,'$.schema_name'), json_extract(payload,'$.to_owner')
           FROM artifacts WHERE org_id=? AND kind='ontology_release_handoff'
             AND natural_key=? ORDER BY version DESC LIMIT 1""",
        (org, "ontology_release_handoff:" + head["artifact_id"]),
    ).fetchone()
    if not last:
        return "unassigned", None
    conn, release, schema, user = last
    scope = f"{conn}/{schema or 'default'}"
    if (
        conn != head["conn_id"]
        or not isinstance(schema, str)
        or head["natural_key"] != f"ontology-release:{scope}"
        or release != f"{scope}@{head['version']}"
        or not isinstance(user, str)
        or identity(user) == "missing_or_placeholder"
        or ":" in user
        or user == "*"
        or not user.isprintable()
        or any(c.isspace() for c in user)
    ):
        return "unverifiable", None
    return "assigned", "user:" + user


def inspect(path: Path, org: str, *, rbac: Path | None = None):
    if not org.strip():
        raise ValueError("An organization is required")
    with closing(
        sqlite3.connect(
            path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=2
        )
    ) as db:
        db.execute("PRAGMA query_only = ON")
        if rbac is not None:
            db.execute(
                "ATTACH DATABASE ? AS accounts",
                (rbac.resolve(strict=True).as_uri() + "?mode=ro",),
            )
        db.execute("BEGIN")
        db.row_factory = sqlite3.Row
        # Older exports without an artifact ID cannot establish an appointment.
        identifier = (
            "id"
            if any(
                c["name"] == "id" for c in db.execute("PRAGMA table_info(artifacts)")
            )
            else "NULL"
        )
        # Count published keys, not history rows. Read the latest audience separately
        # because a new draft can retain an older published version. Never read bodies.
        rows = db.execute(
            f"""
            SELECT {identifier} AS artifact_id, kind, natural_key, conn_id, version,
                json_extract(payload,'$._lifecycle.state') AS state,
                json_extract(payload,'$._lifecycle.by') AS actor,
                json_extract(payload,'$.published_by') AS publisher,
                json_extract(payload,'$.publication_owner') AS owner,
                json_array_length(payload,'$.published_to') AS audience,
                json_extract(payload,'$.retired') AS retired,
                json_extract(payload,'$.schedule_owner') AS schedule_owner,
                json_extract(payload,'$._body.created_by') AS maker,
                json_extract(payload,'$._lifecycle.note') =
                    'the declarations in force when releases were turned on' AS is_initial
            FROM artifacts WHERE org_id=? AND (
                kind IN ('cockpit','briefing','briefing_guide','briefing_delivery','agent_metric_publication','ontology_release')
                OR json_type(payload,'$._lifecycle')='object')
            ORDER BY kind, natural_key, version DESC
        """,
            (org,),
        )
        totals = {}

        def count(group, label):
            counts = totals.setdefault(group, {})
            counts[label] = counts.get(label, 0) + 1

        def reconcile(group, principal):
            if rbac is not None:
                count(group + "_accounts", account_state(db, org, principal))

        seen = set()
        heads = {}
        for row in rows:
            kind, key = row["kind"], row["natural_key"]
            pair = kind, key
            head = heads.setdefault(pair, row)
            if kind == "briefing_delivery":
                count(
                    "delivery_records_by_schedule_owner",
                    identity(row["schedule_owner"]),
                )
                count("delivery_records_by_edition_owner", identity(row["owner"]))
            elif kind == "briefing":
                count("edition_versions_by_owner", identity(row["owner"]))
            elif kind == "agent_metric_publication":
                if head is row:
                    count("sealed_agent_publications", "unverified")
            elif pair in seen:
                continue
            elif kind == "cockpit":
                prefix = f"cockpit:person:{head['conn_id']}:"
                if (
                    not key.startswith(prefix)
                    or head["retired"]
                    or not head["audience"]
                ):
                    continue
                if row["state"] != "published" and (
                    row["state"] or row["retired"] or not row["audience"]
                ):
                    continue
                home = key[len(prefix) :].rpartition(":")[0]
                owner = row["owner"] or (
                    row["publisher"] if home == "default" else home
                )
                count("shared_dashboard_and_app_keys", identity(owner))
                reconcile("dashboard_or_app_owner", owner)
                if head is not row:
                    count("shared_keys_with_newer_draft", "retained_release")
                seen.add(pair)
            elif kind == "ontology_declaration":
                if head is row:
                    count(
                        "declaration_heads",
                        row["state"]
                        if row["state"] in ("published", "draft", "archived")
                        else "unknown",
                    )
                    if row["state"] == "published":
                        count(
                            "published_declaration_heads_by_actor",
                            identity(row["actor"]),
                        )
            elif kind == "ontology_release" and head is not row:
                # Approvals are specific to the release in force. A previous
                # version must never cover an unpublished replacement.
                continue
            elif row["state"] == "archived":
                count("archived_keys", "sheet" if kind == "sheet" else "other")
                seen.add(pair)
            elif row["state"] == "published" and kind == "sheet":
                count("published_sheets_by_creator", identity(row["maker"]))
                reconcile("sheet_creator", row["maker"])
                seen.add(pair)
            elif row["state"] == "published" and kind == "ontology_release":
                label = (
                    "initial_unattributed"
                    if row["version"] == 1 and row["is_initial"] and not row["actor"]
                    else identity(row["actor"])
                )
                count("ontology_releases_by_actor", label)
                status, principal = appointment(db, org, row)
                count("current_ontology_appointments", status)
                if principal:
                    reconcile("ontology_owner", principal)
                seen.add(pair)
            elif row["state"] == "published":
                if kind == "briefing_guide":
                    reconcile("guide_publisher", row["actor"])
                count(
                    "published_guides"
                    if kind == "briefing_guide"
                    else "other_published_lifecycle_keys",
                    identity(row["actor"]),
                )
                seen.add(pair)
        for pair, row in heads.items():
            if (
                pair[0] == "cockpit"
                and pair[1].startswith(f"cockpit:person:{row['conn_id']}:")
                and not row["retired"]
                and row["audience"]
                and pair not in seen
            ):
                count("shared_dashboard_and_app_keys", "missing_release")
        for row in db.execute(
            """
            SELECT json_extract(value,'$.publication_owner') AS owner,
                   json_extract(value,'$.schedule_approved_by') AS approved
            FROM kv WHERE store=?
        """,
            ("workspace_briefing_issues:" + org,),
        ):
            count(
                "in_app_issues",
                "matching_stamp"
                if row["owner"] and row["owner"] == row["approved"]
                else "unverified",
            )

        # The schedule namespace and event log are installation-wide. Never assign
        # their totals to an organization. Report only when requested separately.
        for group in (
            "published_sheets_by_creator",
            "ontology_releases_by_actor",
            "current_ontology_appointments",
            "shared_dashboard_and_app_keys",
            "published_guides",
            "other_published_lifecycle_keys",
            "sealed_agent_publications",
            "edition_versions_by_owner",
            "delivery_records_by_schedule_owner",
            "delivery_records_by_edition_owner",
            "in_app_issues",
        ):
            totals.setdefault(group, {})
        return {
            name: {"count": sum(counts.values()), **counts}
            for name, counts in totals.items()
        }


def installation(path):
    with closing(
        sqlite3.connect(
            path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=2
        )
    ) as db:
        db.execute("PRAGMA query_only = ON")
        db.execute("BEGIN")
        stores = db.execute(
            "SELECT count(DISTINCT store) FROM kv WHERE store GLOB '*brief_subscriptions.json'"
        ).fetchone()[0]
        result = {
            "subscription_namespaces_with_records": stores,
            "collab_share_events": db.execute(
                "SELECT count(*) FROM events WHERE kind='collab.shared'"
            ).fetchone()[0],
        }
        if stores != 1:
            return result
        rows = db.execute("""
            SELECT coalesce(json_extract(value,'$.enabled'),1),
                   json_extract(value,'$.content'), json_extract(value,'$.scheduled_by'),
                   json_extract(value,'$.approval_record'), json_extract(value,'$.id')
            FROM kv WHERE store GLOB '*brief_subscriptions.json'
        """)
        for enabled, kind, creator, record, identifier in rows:
            if not enabled:
                label = "disabled"
            elif kind != "briefing":
                label = "other_enabled_schedules"
            else:
                approval = json.loads(record) if record else {}
                if (
                    identifier
                    and not (creator or "").strip()
                    and (
                        record is None
                        or (
                            set(approval) == {"legacy_scope"}
                            and approval["legacy_scope"]
                        )
                    )
                ):
                    label = "legacy_candidates_requiring_scope_check"
                elif (
                    approval.get("owner_id")
                    and approval.get("approved_by") == approval["owner_id"]
                    and approval.get("approved_scope")
                ):
                    label = "recorded_approval_requiring_scope_check"
                else:
                    label = "no_matching_approval"
            result[label] = result.get(label, 0) + 1
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--org", required=True)
    parser.add_argument(
        "--rbac",
        type=Path,
        help="Optional matching RBAC store for aggregate local account checks",
    )
    parser.add_argument("--installation-counts", action="store_true")
    args = parser.parse_args()
    report = {
        "at": datetime.now(timezone.utc).isoformat(),
        "organization": inspect(args.database, args.org, rbac=args.rbac),
    }
    if args.installation_counts:
        report["installation"] = installation(args.database)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
