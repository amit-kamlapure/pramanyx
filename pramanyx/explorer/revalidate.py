"""Re-validate STORED explorer findings against the current guards.

Generation-time guards (agent.has_fabricated_dimension, clamp_novelty,
_is_degenerate_result) only protect NEW findings. Anything written before a guard
existed sits in the store untouched. This pass re-checks stored findings and either:

  - QUARANTINES it (sets ``invalid=True`` + ``invalid_reason``) for fabricated-
    dimension / no-data findings. The finding is HIDDEN from intel surfaces (the
    store read path filters ``invalid``) but KEPT in the store for inspection —
    never deleted. Reversible: clearing ``invalid`` un-quarantines it.
  - REPAIRS it in place (clamps a runaway novelty + recomputes confidence) when the
    finding itself is real and only its score is wrong — so a good insight is fixed,
    not hidden.

Apply is opt-in: callers dry-run first (``apply=False``) so stored repros are never
silently mutated. See scripts/revalidate_findings.py and store.get_insights'
``include_invalid`` escape hatch.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from pramanyx.explorer.verify import has_fabricated_dimension, clamp_novelty, _NO_DATA_RE


def validate_insight(ins: dict, col_types: Optional[dict[str, str]] = None) -> Optional[tuple[str, str]]:
    """Return (action, reason) for a problem finding, where action is 'quarantine'
    or 'repair'; None when the finding is fine (or already quarantined).

    `col_types` (bare + qualified column → declared dtype) enables the aggregate↔type
    half of the plausibility check; omit it and that half simply no-ops."""
    if ins.get("invalid"):
        return None
    sql = ins.get("sql") or ""
    if has_fabricated_dimension(sql):
        return ("quarantine", "fabricated dimension (constant grouping key)")
    finding = ins.get("finding") or ""
    if finding and _NO_DATA_RE.search(finding):
        return ("quarantine", "no-data interpretation")
    # The SAME deterministic plausibility gate the explorer applies at EMISSION
    # (verify.py) — but findings written before that gate existed sit in the store
    # untouched, and every brief since has re-triaged them into its "held back by the
    # trust gate" strip. That strip is the audit trail of a decision already made; it
    # was reporting the same 14 stale rejects forever (luxexperience, all generated
    # 2026-06-30) while nothing was still producing them. Quarantining retires the
    # reject once instead of re-deriving it on every read. 'confound' is deliberately
    # NOT quarantined — an inverse relationship can be a real finding, and stays a soft
    # demotion at synthesis. Fail-open: a check that can't run keeps the finding.
    try:
        from pramanyx.knowledge.triage import plausibility
        v = plausibility(finding, sql, col_types or {})
        if v.severity == "implausible":
            return ("quarantine", v.reason)
    except Exception as _exc:
        from pramanyx.kernel.errors import tolerate
        tolerate(_exc, "revalidate: plausibility gate unavailable; the stored finding is KEPT "
                       "(fail-open — a gate bug must never quarantine a real finding)",
                 counter="revalidate.plausibility_failed")
    nv = ins.get("novelty")
    if isinstance(nv, (int, float)) and not isinstance(nv, bool) and not (1 <= nv <= 5):
        return ("repair", f"novelty {nv} out of range")
    return None


def revalidate_finding(dossier: dict, conn) -> dict:
    """Re-run a finding's stored SQL against LIVE data (ONE query, no LLM) and check
    whether its claim still holds. The finding's magnitudes are re-grounded against
    the fresh result cells:

      - ``confirmed``  — every magnitude in the finding text still appears in the data;
      - ``drifted``    — at least one no longer does (the number moved);
      - ``error``      — the query no longer runs (schema/data changed underneath it).

    A dossier snapshots cells at emit time; this is how a *living* dossier knows the
    snapshot is still true rather than silently serving a stale number. Cheap enough
    to run on a drawer click; no synthesis, no agent."""
    from pramanyx.explorer.grounding import verify_finding, numeric_cells_block
    sql = (dossier.get("sql") or "").strip()
    finding = dossier.get("finding") or ""
    stored_cells = dossier.get("result_cells") or ""
    if not sql:
        return {"status": "error", "error": "no SQL recorded for this finding"}
    from pramanyx.ontology.security_sql import policy_said
    denied = {"status": "error", "evidence": "withheld", "reproduced": None,
              "error": "Current access does not permit comparing this historical result."}
    try:
        res = conn.execute("__revalidate__", sql)
    except PermissionError:
        return denied
    if policy_said(res)[0] or isinstance(res.error, PermissionError):
        return denied
    if res.error:
        return {"status": "error", "error": res.error}
    rows = res.rows or []
    fresh_cells = numeric_cells_block(rows)
    g = verify_finding(finding, rows)
    from pramanyx.explorer.dossier import row_digest
    original = dossier.get("row_digest")
    cells_changed = fresh_cells != stored_cells or bool(original and row_digest(rows) != original)
    # The prose guard skips small counts. A change from 30 to 60 used to
    # produce a green confirmation because zero numbers were checked.
    status = "drifted" if cells_changed or not g.grounded else "confirmed"

    # Current-data validation and historical reproduction are independent.
    pinned_version = dossier.get("data_version")
    current_version = None
    data_moved = None
    reproduced = None
    evidence = "unavailable"
    if pinned_version:
        try:
            from pramanyx.db.snapshot import (
                data_version, execute_as_of, native_version_id, snapshot_status,
            )
            from pramanyx.explorer.scope import tables_in_sql
            tables = tables_in_sql(sql)
            current_version = data_version(conn, tables)
            if current_version and current_version.partition(":")[0] == pinned_version.partition(":")[0]:
                data_moved = current_version != pinned_version
            vid = native_version_id(pinned_version)
            if vid is not None:
                evidence = snapshot_status(conn, pinned_version, tables)
                if evidence == "pinned":
                    repro = execute_as_of(conn, sql, vid)
                    if repro is None:
                        evidence = "unavailable"
                    elif policy_said(repro)[0] or isinstance(repro.error, PermissionError):
                        return denied
                    elif repro.error:
                        evidence = "unavailable"
                    elif original:
                        replay = row_digest(repro.rows or [])
                        reproduced = replay == original if replay else None
                        if not replay:
                            evidence = "unavailable"
                    elif stored_cells and stored_cells != "(no numeric values in the result)":
                        reproduced = numeric_cells_block(repro.rows or []) == stored_cells
                    else:
                        evidence = "unavailable"
            elif pinned_version.startswith("mixed:"):
                evidence = "mixed"
            elif pinned_version.startswith("fp:"):
                evidence = "fingerprint"
        except PermissionError:
            return denied
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "snapshot data-version comparison is best-effort", counter="snapshot.revalidate")

    if evidence == "expired":
        interpretation = "The original snapshot expired or was removed. Only current data was checked."
    elif evidence == "mixed":
        interpretation = "The snapshot does not cover every input. Only current data was checked."
    elif reproduced is True:
        interpretation = ("The original snapshot reproduced the recorded rows." if original else
                          "CONFIRMED correct for the recorded numeric cells at the original snapshot.")
    elif reproduced is False:
        interpretation = "The recorded evidence does NOT reproduce at its original snapshot."
    elif not cells_changed:
        interpretation = "The recorded numbers are stable on current data."
    elif data_moved is True:
        interpretation = "The data has moved since this finding was computed. The original result was not reproduced."
    elif data_moved is False and evidence == "fingerprint":
        interpretation = (
            "The fingerprint still matches. An in-place edit can change values without changing "
            "row counts, so this check cannot tell whether the result was mis-derived."
        )
    elif evidence == "unavailable" and current_version:
        interpretation = "Historical replay was unavailable. Only current data was checked."
    elif pinned_version:
        interpretation = "The current version could not be read, so whether the data moved is unknown."
    else:
        interpretation = "The numbers changed. There was no data-version pin to check."

    return {
        "status": status,
        "grounded": g.grounded,
        "checked": g.checked,
        "ungrounded": g.ungrounded,
        "stored_cells": stored_cells,
        "fresh_cells": fresh_cells,
        "cells_changed": cells_changed,
        "row_count": res.row_count,
        # snapshot-pinned attribution (None when the finding predates pinning / was off)
        "pinned_version": pinned_version,
        "current_version": current_version,
        "data_moved": data_moved,
        "reproduced": reproduced,
        "evidence": evidence,
        "interpretation": interpretation,
    }


def revalidate_state(state: dict, *, apply: bool = False,
                     col_types: Optional[dict[str, str]] = None) -> dict:
    """Scan a store state's insights. Returns a report. Mutates state only if apply."""
    quarantined: list[dict] = []
    repaired: list[dict] = []
    for ins in state.get("insights", []):
        verdict = validate_insight(ins, col_types)
        if not verdict:
            continue
        action, reason = verdict
        rec = {"id": ins.get("id"), "reason": reason, "finding": (ins.get("finding") or "")[:120]}
        if action == "quarantine":
            quarantined.append(rec)
            if apply:
                ins["invalid"] = True
                ins["invalid_reason"] = reason
        else:
            nv = ins.get("novelty")
            new = clamp_novelty(nv)
            conf = min(0.95, 0.4 + new * 0.1)
            rec["fix"] = f"novelty {nv}→{new}, confidence→{conf}"
            repaired.append(rec)
            if apply:
                ins["novelty"] = new
                ins["confidence"] = conf
    return {"quarantined": quarantined, "repaired": repaired}


def revalidate_file(path, *, apply: bool = False,
                    col_types: Optional[dict[str, str]] = None) -> dict:
    """Load an exploration store JSON, revalidate, optionally write back. Works for
    both connection and canvas stores (identical on-disk shape).

    `col_types` is optional so the pass stays runnable OFFLINE (no connection needed):
    without it the type-free checks still fire, with it the aggregate↔type check does too."""
    p = Path(path)
    state = json.loads(p.read_text())
    report = revalidate_state(state, apply=apply, col_types=col_types)
    if apply and (report["quarantined"] or report["repaired"]):
        p.write_text(json.dumps(state, indent=2, default=str))
    report["file"] = str(p)
    return report
