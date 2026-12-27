"""Live sheet checks for an app test and its owner's release comparison.

Only a generic finding travels with a test. Sheet metadata and impact are read
again as the person inspecting the app, never embedded in a published page.
"""
from __future__ import annotations

from pramanyx.apps import edits


def sheet_check(html: str, *, actor: str = "", person: str = "",
                expected_versions: dict[str, int] | None = None) -> dict:
    """Check the saved field IDs exactly as LiveRecords does. No cell reads.

    A test runs as the current actor. Inspect also supplies the dashboard owner
    from the request for Sheets' existing, owner-only list of affected apps.
    Publication collects the versions it checked separately from the public result.
    """
    binding = edits.of(html).get("binding", {})
    if not binding.get("sheet"):
        return {"status": "none", "finding": ""}
    from pramanyx.org.context import current_org_id
    from pramanyx.sheets import model, sharing
    from pramanyx.sheets.dependents import bound_apps, field_sources

    unavailable = {"status": "unavailable", "finding": "Linked sheet unavailable. Choose a sheet in Edit."}
    try:
        sheet = model.get(binding["sheet"], with_removed=True)
        if sheet is None:
            return unavailable
        access = sharing.require(sheet, actor or sharing.acting())
        if sheet.state == "archived":
            result = unavailable
        else:
            visible = {c.id for c in sheet.columns if not c.hidden}
            if not visible.issuperset(binding["fields"]):
                result = {"status": "missing_fields",
                          "finding": "A linked sheet field is missing or hidden. Review the link in Edit."}
            else:
                result = {"status": "linked", "finding": ""}
                checked = {model.natural_key(sheet.id, current_org_id()): sheet.version}
                sources = field_sources(sheet)
                for source_id in {sources[f] for f in binding["fields"] if f in sources} - {sheet.id}:
                    source = model.get(source_id)
                    if source is None:
                        result = {"status": "missing_source",
                                  "finding": "A linked field depends on a removed sheet. Review the field in Spreadsheets."}
                        break
                    checked[model.natural_key(source_id, current_org_id())] = source.version
                if expected_versions is not None and not result["finding"]:
                    expected_versions.update(checked)
            if actor:
                result.update(name=sheet.name, owner=sharing.person_name(sheet.owner), version=sheet.version,
                              fields=[c.name for c in sheet.columns if not c.hidden and c.id in binding["fields"]])
    except sharing.NotShared:
        return {"status": "withheld", "finding": "Linked sheet access withheld. Check access or relink in Edit."}
    except Exception:  # noqa: BLE001 — never turn an unreadable definition into a passing test
        return {"status": "unchecked", "finding": "The linked sheet could not be checked. Try again before publishing."}
    if person and access.level == sharing.OWN:
        # Even after removal the owner can trace references to the old ID.
        # Never return another owner's title or a removed sheet's contents.
        result["affected"] = bound_apps(sheet, person)
    return result


def changes(earlier: dict, current: dict) -> list[str]:
    """Describe what changed between the two actual pages, without exposing values."""
    before, after = earlier["app"], current["app"]
    old, new = edits.of(before["html"]), edits.of(after["html"])
    a, b = old.get("binding", {}), new.get("binding", {})
    out = []
    if a.get("sheet", "") != b.get("sheet", ""):
        if a.get("sheet") and b.get("sheet"):
            out.append("Changed sheet")
        else:
            out.append("Linked a sheet" if b.get("sheet") else "Unlinked the sheet")
    if a.get("fields", []) != b.get("fields", []):
        out.append("Changed linked fields")
    if a.get("settings", {}) != b.get("settings", {}):
        out.append("Changed input links")
    if a.get("action", "") != b.get("action", ""):
        out.append("Changed action")
    for key, label in (("queries", "queries"), ("settings", "settings"), ("charts", "charts"), ("added", "parts")):
        if old[key] != new[key]:
            out.append(f"Changed {label}")
    if edits.without(before["html"]) != edits.without(after["html"]):
        out.append("Changed page code")
    for key in ("title", "description", "prompt"):
        if before.get(key) != after.get(key):
            out.append(f"Changed {key}")
    if (before.get("test") or {}).get("status") != (after.get("test") or {}).get("status"):
        out.append("Changed test result")
    return out
