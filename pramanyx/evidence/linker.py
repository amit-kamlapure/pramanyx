"""Evidence Linker — extract EvidenceClaims from a completed investigation.

Parses the agent's output (AnalysisReport + query_history + deep-analysis phases) and
produces a list of EvidenceClaim objects for the deep report's receipt to book into the Record.

Design rules:
  - Every key_finding in AnalysisReport becomes one claim.
  - SQL is linked by matching hypothesis_id → query_history.
  - No confidence is written. The linker used to copy the Finding model's number, or stamp 0.8
    / 0.5 by ``is_significant``; both were a model's or a constant's say-so printed as a figure.
    Phase 1 of the 2027 study removed them — confidence is counted or absent.
  - data_freshness is set to the investigation's completion timestamp (proxy for
    "how fresh the data was when the claim was made").
  - metric_used is left None unless the claim_text references a known metric
    keyword (a future enrichment step can improve this).
  - A claim's id is DERIVED, never drawn: a uuid5 over the investigation, the phase and the finding's
    own id (or its place when it has none) — so the Record's booking key for a finding
    (`record/writers.finding_key`) is the same however many times the same run is receipted, with
    no stored row to remember it by (2026-11-30: the evidence store folded into the Record).
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Optional

from pramanyx.evidence.models import EvidenceClaim
from pramanyx.util.prose import first_sentence


# ── Helpers ───────────────────────────────────────────────────────────────────

#: The namespace every derived claim id is drawn in. Fixed: changing it would re-key every finding booked since.
_CLAIM_NAMESPACE = uuid.UUID("6f1d2b0e-5b0c-4c55-9f0e-0c1a2e3d4f50")


def claim_id(investigation_id: str, phase_id: Optional[str], finding: str) -> str:
    """The id of one finding of one run: the same inputs give the same id, in every process."""
    return str(uuid.uuid5(_CLAIM_NAMESPACE, f"{investigation_id}\x1f{phase_id or ''}\x1f{finding}"))


def _distinct(seen: dict[str, int], name: str) -> str:
    """``name`` the first time it is seen in a phase, then ``name#2``, ``name#3`` — two findings that share an id
    in one phase stay two claims."""
    seen[name] = seen.get(name, 0) + 1
    return name if seen[name] == 1 else f"{name}#{seen[name]}"

def _find_sql_for_hypothesis(
    hypothesis_id: Optional[str],
    query_history: list[dict],
) -> Optional[str]:
    """Return the most recent SQL for a given hypothesis_id from query_history."""
    if not hypothesis_id or not query_history:
        return None
    for qr in reversed(query_history):
        h = qr.get("hypothesis_id") or qr.get("id") or ""
        if h == hypothesis_id and qr.get("sql"):
            return qr["sql"]
    return None


_METRIC_KEYWORDS = re.compile(
    r'\b(revenue|churn|refund|conversion|mrr|arr|ltv|nps|cac|gmv|aov|retention)\b',
    re.IGNORECASE,
)

def _guess_metric(text: str) -> Optional[str]:
    m = _METRIC_KEYWORDS.search(text)
    return m.group(0).lower() if m else None


# ── Public API ────────────────────────────────────────────────────────────────

def extract_claims_from_report(
    investigation_id: str,
    report: Any,                          # AnalysisReport pydantic model
    query_history: list[dict] | None = None,
    completed_at: Optional[str] = None,
) -> list[EvidenceClaim]:
    """Extract evidence claims from a completed investigation report.

    Args:
        investigation_id: the investigation this report belongs to.
        report:           an AnalysisReport instance (has .key_findings list).
        query_history:    list of QueryResult-like dicts with 'hypothesis_id'
                          and 'sql' fields, used to link SQL provenance.
        completed_at:     ISO timestamp used as data_freshness proxy.

    Returns:
        list of EvidenceClaim objects, not booked: the deep report's receipt books them into the Record
        (`record/writers.book_deep_findings`).
    """
    if report is None:
        return []

    findings = getattr(report, "key_findings", None) or []
    qh = query_history or []
    claims: list[EvidenceClaim] = []

    seen: dict[str, int] = {}
    for index, finding in enumerate(findings):
        # Finding can be a pydantic model or a dict
        if isinstance(finding, dict):
            claim_text   = finding.get("claim") or finding.get("claim_text") or ""
            hypothesis_id = finding.get("hypothesis_id")
        else:
            claim_text   = getattr(finding, "claim", "") or getattr(finding, "claim_text", "")
            hypothesis_id = getattr(finding, "hypothesis_id", None)

        if not claim_text.strip():
            continue

        claims.append(EvidenceClaim(
            id=claim_id(investigation_id, hypothesis_id, _distinct(seen, f"finding:{index}")),
            investigation_id=investigation_id,
            hypothesis_id=hypothesis_id,
            claim_text=claim_text.strip(),
            sql_source=_find_sql_for_hypothesis(hypothesis_id, qh),
            metric_used=_guess_metric(claim_text),
            data_freshness=completed_at,
        ))

    return claims


def _a_run_note(finding: dict) -> bool:
    """The investigation's own notes ride in its phases as findings: the intake's specification (`intake_spec` — the
    metric, the window, the table) and a phase that was skipped (`<phase>_skip`). Neither says anything about the
    data. Taken as claims they were 134 of theLook's last 500, each titled "Investigation Specification" or
    "Skipped", and the Record booked them as open hypotheses (2026-10-14)."""
    fid = str(finding.get("finding_id") or "")
    return fid == "intake_spec" or (fid.endswith("_skip") and not finding.get("sql"))


def extract_claims_from_ada_phases(
    investigation_id: str,
    phases: list[dict],
    completed_at: Optional[str] = None,
) -> list[EvidenceClaim]:
    """Extract claims directly from deep-analysis phases (richer provenance).

    Each phase finding with an interpretation becomes a claim.  The SQL is
    taken directly from the finding dict (not inferred from hypothesis_id).
    """
    claims: list[EvidenceClaim] = []
    for phase in phases:
        phase_id = phase.get("phase_id") or ""
        seen: dict[str, int] = {}
        for index, finding in enumerate(phase.get("findings") or []):
            interp = finding.get("interpretation") or ""
            if not interp or finding.get("error") or _a_run_note(finding):
                continue

            sql = finding.get("sql") or None

            # A concise claim: the title and the interpretation's first sentence — cut where the sentence ends,
            # never at a decimal point (`split(".")` cut 69 of theLook's latest 80 claims mid-number, 2026-11-10).
            title = finding.get("title") or ""
            lead = first_sentence(interp)
            claim_text = f"{title}: {lead}" if title else lead

            claims.append(EvidenceClaim(
                id=claim_id(investigation_id, phase_id,
                            _distinct(seen, str(finding.get("finding_id") or f"finding:{index}"))),
                investigation_id=investigation_id,
                hypothesis_id=phase_id,
                claim_text=claim_text[:500],
                sql_source=sql,
                metric_used=_guess_metric(claim_text),
                data_freshness=completed_at,
            ))

    return claims
