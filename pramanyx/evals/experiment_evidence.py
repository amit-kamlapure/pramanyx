"""Private evidence for AI Factory's held-out ranking trials.

Both calls require a fresh reader from the existing reliability access gate.
A receipt identifies evidence, never grants access or approves a release.
The sealed plan -> fit -> evaluation chain remains the only source of truth.
"""
from __future__ import annotations

import re

from fastapi import HTTPException

from pramanyx.evals import benchmark_history, cohort, reliability

_RUN = re.compile(re.escape(reliability.PREFIX) + r"[0-9a-f]{64}")
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")


def _unavailable():
    return HTTPException(409, "Experiment evidence unavailable, changed or vetoed.")


def _resolve(reader, key, *, claim=None, expected=None):
    if reader.traces is not True or reader.scope[3].startswith("rp-blocked:"):
        raise HTTPException(403, "Private experiment access required.")
    if not isinstance(key, str) or not _RUN.fullmatch(key):
        raise _unavailable()
    try:
        evaluation = reliability._read(reader, key)
        if not evaluation:
            raise _unavailable()
        # The final evaluation pins the complete fit, which pins the plan.
        fingerprint = cohort.fingerprint(["experiment-v1", reader.scope, evaluation])
        if expected is not None and expected != fingerprint:
            raise _unavailable()
        if claim is None:
            claim = reliability.Claim(run_id=key, score=evaluation["score"])
        audited = reliability.verify(reader, claim)
        if not audited["verified"] or audited["keep_current"]:
            raise _unavailable()
        registration = audited["receipt"]
        plan = registration["plan"]
        fit = reliability._read(reader, key + "-fit")
        if (not fit or evaluation["pin"] != cohort.fingerprint(fit)
                or fit["model"] != audited["model"] or evaluation["predictions"] != audited["predictions"]
                or evaluation["run"]["at"] != audited["executed"] or evaluation["ms"] != audited["ms"]
                or evaluation["score"] != audited["score"] or plan["authorized"] is not True
                or registration["owner"] != reader.scope[2]):
            raise _unavailable()

        candidate = audited["results"]["candidate"]
        receipt = dict(
            receipt_id=key + "." + fingerprint, evaluation_id=key, fit_id=fit["run"]["id"],
            trace_id=evaluation.get("trace_id"), dataset_revision=registration["revision"],
            splits_sha256=registration["splits"], test_sha256=registration["test"],
            code_sha256=registration["code"], python=registration["python"],
            artifact_sha256=cohort.fingerprint(fit["model"]), predictions_sha256=audited["prediction_hash"],
            metric=plan["metric"], score=audited["score"], cases=len(audited["predictions"]),
            reviewed=candidate["reviewed"], hits=candidate["hits"], weeks=audited["weeks"],
            gain_lower_bounds=audited["lower"],
        )
        return receipt, fit["model"]
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError) as exc:
        raise _unavailable() from exc


def receipt(reader: benchmark_history.Access, claim: reliability.Claim) -> dict:
    """Return only identities and aggregate evidence for a verified candidate."""
    return _resolve(reader, claim.run_id, claim=claim)[0]


def retrieve(reader: benchmark_history.Access, receipt_id: str) -> dict:
    """Re-audit and return the exact fitted parameters without disclosing row inputs."""
    if not isinstance(receipt_id, str):
        raise _unavailable()
    key, _, fingerprint = receipt_id.partition(".")
    if not _FINGERPRINT.fullmatch(fingerprint):
        raise _unavailable()
    evidence, model = _resolve(reader, key, expected=fingerprint)
    return dict(evidence=evidence, artifact=model)
