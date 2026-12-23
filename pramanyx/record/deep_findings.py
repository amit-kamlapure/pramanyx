"""A deep analysis's findings, read from the Record and reviewed there (2026-11-30: the evidence store folded in).

Until 2026-11-30 a deep analysis's findings were staged in a store of their own (`evidence_ledger.db`) and booked into
the Record when the report's receipt was written; the Evidence layer read the staging rows and a review UPDATEd one in
place, with nobody named. Now the receipt books them straight into the Record (`record/writers.book_deep_findings`),
and this module is the Evidence layer's one door onto them:

- **read** — every finding one analysis booked shares a key prefix (`writers.finding_key`:
  ``claim:finding:deep:<conn>:<inv>:<finding>``), read by a range on the ledger's key index
  (`Ledger.artifacts_by_key_prefix`), and handed back in the shape the web has always read (`EvidenceClaim`'s JSON);
- **review** — a person's mark is a new VERSION, never an update, and names the person: *validated* confirms a
  measured finding (`claims.confirm`, tier ``approved``); *disputed* marks it wrong (`claims.mark_wrong` — a finding
  takes the corrected wording, a hypothesis the reason it is false); *needs context* restates it with the person's
  attestation and the review in ``extra`` (`claims.needs_context`, quiet);
- **the review queue** — the findings no person has reviewed, counted from the Record for the alert summary.
"""
from __future__ import annotations

from typing import Optional

from pramanyx.record import claims as _claims
from pramanyx.record.writers import finding_key

#: The marks a person gives a finding, as the web sends them.
FEEDBACK = ("validated", "disputed", "needs_context")
#: The tiers at which a person already stands behind a claim.
_A_PERSONS = ("approved", "declared")


def key_prefix(connection_id: str, investigation_id: str = "") -> str:
    """The prefix every deep finding of one connection — or of one analysis on it — is booked under."""
    parts = ["finding", "deep", connection_id] + ([investigation_id] if investigation_id else [])
    return _claims.claim_key(*parts) + ":"


def _ledger():
    from pramanyx.kernel.ledger import Ledger
    return Ledger.default()


def _a_run_note(c: _claims.Claim) -> bool:
    """An analysis's own notes, booked as hypotheses before 2026-10-14 (`evidence/linker._a_run_note`): its spec or a
    skipped phase, with no query behind it. Kept in the Record; never read as a finding."""
    text = c.statement.text or ""
    return not finding_sql(c) and (text.startswith("Investigation Specification:") or text.startswith("Skipped:"))


def _current(prefix: str) -> list[_claims.Claim]:
    out = []
    for art in _ledger().artifacts_by_key_prefix(prefix, kind=_claims.KIND):
        try:
            c = _claims.from_artifact(art)
        except Exception:  # noqa: BLE001 — one unreadable version is skipped, the rest still read
            continue
        if c.kind in ("finding", "hypothesis") and not _a_run_note(c):
            out.append(c)
    return out


def found_at(c: _claims.Claim) -> str:
    """When the analysis found it: the time its finding carried, else when it was first booked."""
    return str(c.extra.get("found_at") or c.recorded_at or "")


def of_investigation(connection_id: str, investigation_id: str) -> list[_claims.Claim]:
    """Every finding one analysis booked, as it now stands, in the order the analysis found them."""
    if not (connection_id and investigation_id):
        return []
    found = _current(key_prefix(connection_id, investigation_id))
    return sorted(found, key=lambda c: (found_at(c), int(c.extra.get("position") or 0), c.key))


def recent(connection_id: str, investigation_ids: list[str], limit: int = 50) -> list[_claims.Claim]:
    """The newest findings across these analyses (newest first, as the caller lists them), at most ``limit``: read one
    analysis at a time until enough are in hand. Most runs have no deep findings.
    Check those in batches instead of queuing behind the ledger lock for every run."""
    if not connection_id or not investigation_ids or limit <= 0:
        return []
    out: list[_claims.Claim] = []
    for start in range(0, len(investigation_ids), 64):
        batch = investigation_ids[start:start + 64]
        prefixes = [key_prefix(connection_id, inv) for inv in batch]
        populated = _ledger().populated_prefixes(prefixes, kind=_claims.KIND) if len(batch) > 1 else set(prefixes)
        for inv, prefix in zip(batch, prefixes, strict=True):
            if prefix in populated:
                out.extend(of_investigation(connection_id, inv))
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return sorted(out, key=found_at, reverse=True)[:max(0, int(limit))]


def finding_sql(c: _claims.Claim) -> str:
    """The whole query behind a finding: kept in ``extra`` when it was booked; before that, the run warrant's
    first 400 characters, which is all a warrant keeps."""
    return str(c.extra.get("sql") or next((w.detail for w in c.warrants if w.kind == "run"), "") or "")


def feedback_of(c: _claims.Claim) -> tuple[Optional[str], Optional[str]]:
    """The mark a person last gave a finding, and their words — read from the version that stands."""
    if c.kind == "hypothesis" and c.state == "refuted":
        return "disputed", str(c.extra.get("evidence") or "") or None
    cause = c.extra.get("cause")
    if cause == "marked_wrong":
        return "disputed", str(c.extra.get("marked_wrong_why") or "") or None
    if cause == "confirmed" and c.tier == "approved":
        why = next((w.detail for w in reversed(c.warrants) if w.kind == "attestation"), "")
        return "validated", (why or None) if not why.startswith("confirmed by ") else None
    if cause == "needs_context":
        return "needs_context", str(c.extra.get("review_note") or "") or None
    legacy = c.extra.get("legacy_feedback")
    if legacy in FEEDBACK:
        return legacy, str(c.extra.get("legacy_feedback_note") or "") or None
    return None, None


def awaiting_review(c: _claims.Claim) -> bool:
    """No person has reviewed it: not at a person's tier, not refuted, no review recorded on it."""
    return (c.tier not in _A_PERSONS and c.state != "refuted" and not c.extra.get("review")
            and feedback_of(c)[0] is None)


def as_evidence(c: _claims.Claim) -> dict:
    """The finding in the shape the Evidence layer has always read (`EvidenceClaim`), plus what kind of claim it is.
    ``id`` is the version that stands; a review sent with an earlier one still reaches it (each door reads the latest
    version under the key)."""
    from pramanyx.evidence.models import EvidenceClaim
    feedback, note = feedback_of(c)
    shaped = EvidenceClaim(
        id=c.id, investigation_id=str(c.extra.get("investigation_id") or ""),
        hypothesis_id=str(c.extra.get("phase") or "") or None, claim_text=c.statement.text,
        sql_source=finding_sql(c) or None, metric_used=c.statement.metric or None,
        data_freshness=str(c.extra.get("data_freshness") or "") or None, confidence=None,
        created_at=found_at(c), owner_feedback=feedback, feedback_note=note,
    ).model_dump()
    shaped["claim_kind"] = c.kind
    shaped["tier"] = c.tier
    return shaped


def resolve(connection_id: str, investigation_id: str, claim_id: str) -> Optional[_claims.Claim]:
    """The finding a review names, as it stands: by the claim's id (any version of it), or by the id the finding had
    when it was found (the evidence id its key ends in). Only a finding of this analysis on this connection."""
    prefix = key_prefix(connection_id, investigation_id)
    asked = _claims.get(claim_id)
    if asked is None or not asked.key.startswith(prefix):
        asked = _claims.latest(finding_key(connection_id, investigation_id, claim_id))
    if asked is None or not asked.key.startswith(prefix):
        return None
    return _claims.latest(asked.key) or asked


def review(c: _claims.Claim, feedback: str, *, by: str, note: str = "", corrected: str = "") -> _claims.Claim:
    """A person's mark on a finding, as a new version naming them. Raises ``ClaimRefused`` with the reason a mark
    cannot be given — a hypothesis is not validated (a run that tests it supports it), a disputed finding takes the
    corrected wording. The same mark again, with nothing new said, changes nothing."""
    note, corrected = (note or "").strip(), (corrected or "").strip()
    if feedback not in FEEDBACK:
        raise _claims.ClaimRefused(f"a review is one of {', '.join(FEEDBACK)}")
    if feedback_of(c)[0] == feedback and not (note or corrected):
        return c
    if feedback == "validated":
        if c.kind == "hypothesis":
            raise _claims.ClaimRefused(
                "this is a hypothesis — the analysis stated it without a query of its own behind it, so it is "
                "supported by a run that tests it, not validated; mark it disputed, or say it needs context")
        out = _claims.confirm(c.id, by=by, why=note)
    elif feedback == "disputed":
        if c.kind == "hypothesis":
            if not (note or corrected):
                raise _claims.ClaimRefused("disputing a hypothesis says why — what shows it is false")
            out = _claims.mark_wrong(c.id, by=by, why=note or corrected)
        else:
            if not corrected:
                raise _claims.ClaimRefused("disputing a finding takes the corrected wording — what is true instead")
            out = _claims.mark_wrong(c.id, by=by, corrected=corrected, why=note)
    else:
        out = _claims.needs_context(c.id, by=by, note=note)
    got = _claims.get(out["claim_id"])
    if got is None:
        raise _claims.ClaimRefused("the review was booked but could not be read back")
    return got


def count_awaiting_review(connection_id: str) -> int:
    """How many of a connection's deep findings no person has reviewed — the alert summary's review queue."""
    if not connection_id:
        return 0
    return sum(1 for c in _current(key_prefix(connection_id)) if awaiting_review(c))
