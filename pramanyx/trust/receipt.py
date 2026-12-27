"""The public Trust Receipt (WP-10) — one signed, inspectable contract for any answer.

Per-mode receipt routes (`/answer/{conn}/{inv}/receipt`, `/chat/{conn}/{turn}/receipt`)
each returned the raw ledger artifact in its own shape. WP-10 introduces ONE receipt id (the
kernel ledger artifact id) and one `GET /receipt/{receipt_id}` that projects the raw ledger
receipt — artifact + lineage edges + the job that computed it — into a stable, signed public
contract, so every answer surface can open the same "why this number" object.

`build_public_receipt` is a pure projection (no I/O). `sign` / `verify` HMAC the canonical JSON
with a per-install server secret — this proves *the server issued this receipt* (and detects
tampering), NOT third-party non-repudiation (the secret is server-side).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from typing import Optional

from pramanyx.trust.lineage_edges import columns_from_lineage as _columns_from_lineage
from pramanyx.trust.warehouse_receipt import public_warehouse_execution

#: Bumped to 2 in Wave S2: additive only (`resolved_readings`, `learning`, `activations`).
#: The projection is rebuilt and re-signed on every read, so existing artifacts gain the new
#: fields rather than failing verification — but a consumer that pinned v1 should know the
#: shape grew.
PUBLIC_RECEIPT_VERSION = 2

# ledger artifact `kind` → the user-facing mode on the receipt. An unmapped kind falls
# through to the raw string, which the UI renders verbatim — so every kind that is
# actually WRITTEN must appear here. `finding` is what the explorer writes
# (`explorer/agent.py`, `explorer/dossier.py`); `insight` is kept only because older
# installs may hold artifacts under that kind, and the projection is rebuilt on read.
_MODE = {
    "chat_answer": "quick", "chat": "quick",
    "ada_report": "deep", "ada": "deep", "answer": "deep",
    "finding": "explore", "insight": "explore", "builder": "builder",
    "monitor": "monitor", "brief": "brief",
}


def _mode(kind: str) -> str:
    return _MODE.get(kind or "", kind or "answer")


_SECRET_CACHE: Optional[bytes] = None
_SECRET_LOCK = threading.Lock()


def _server_secret() -> bytes:
    """The HMAC secret. Prefer the operator-set env (checked every call, so a rotation takes
    effect at once); else a stable per-install secret generated once and persisted in the
    ledger kv, then MEMOIZED for the process. Server-side only — never sent to a client."""
    global _SECRET_CACHE
    env = os.getenv("PRAMANYX_RECEIPT_SECRET", "").strip()
    if env:
        return env.encode("utf-8")
    if _SECRET_CACHE is not None:
        return _SECRET_CACHE
    with _SECRET_LOCK:
        if _SECRET_CACHE is not None:                 # another thread generated it while we waited
            return _SECRET_CACHE
        try:
            from pramanyx.kernel.ledger import Ledger
            led = Ledger.default()
            sec = led.kv_get("receipt", "hmac_secret", None)
            if not sec:
                import secrets
                led.kv_put("receipt", "hmac_secret", secrets.token_hex(32))
                # Re-read so we adopt whatever actually persisted (accept-first) rather than a
                # value a concurrent process may have clobbered — the two converge on one secret.
                sec = led.kv_get("receipt", "hmac_secret", None)
            if sec:
                _SECRET_CACHE = str(sec).encode("utf-8")
                return _SECRET_CACHE
        except Exception as exc:
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "receipt HMAC secret unavailable from the ledger; using the process dev "
                          "fallback (signatures valid within this process only — set "
                          "PRAMANYX_RECEIPT_SECRET in production)", counter="trust.receipt_secret")
    # Last resort (no ledger, e.g. a pure unit test). NOT memoized: keep trying the ledger on
    # the next call so a transient outage doesn't pin the process to the dev secret.
    return b"pramanyx-dev-receipt-secret"


def _canonical(receipt: dict) -> bytes:
    """Deterministic bytes for signing — the receipt minus its own signature, sorted keys."""
    body = {k: v for k, v in receipt.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def sign_text(text: str) -> str:
    """HMAC-SHA256 (hex) over a short text, under this install's own secret — for a confirmation a door hands out and
    takes back (`routers/learning`: forget-everything), where the receipt's canonical body is not the thing signed."""
    return hmac.new(_server_secret(), text.encode("utf-8"), hashlib.sha256).hexdigest()


def sign(receipt: dict) -> str:
    """HMAC-SHA256 (hex) over the canonical receipt body."""
    return hmac.new(_server_secret(), _canonical(receipt), hashlib.sha256).hexdigest()


def verify(receipt: dict) -> bool:
    """True iff `receipt['signature']` matches a fresh HMAC of its body (constant-time)."""
    sig = receipt.get("signature") or ""
    if not isinstance(sig, str) or not sig:
        return False
    return hmac.compare_digest(sig, sign(receipt))


#: Lineage relations that belong on the receipt even though their ref is not a `guard:`.
#: `trusted` names the QUERY it reused, so it is written as `query:<question>` — matching on
#: the ref prefix alone silently dropped every one of them (see below).
#: `example` names the ANSWER whose query the writer was shown — one a person said was right — as `answer:<id>`.
_NON_GUARD_RELATIONS = ("trusted", "example")


def _guards_from_lineage(lineage: list) -> list[dict]:
    """Guard edges → guard rows for the receipt.

    A guard is on the receipt only because it FIRED, so `fired` is True; `action` is what it
    did (repaired vs merely flagged) and `caveat` is its human note.

    Matched on the RELATION as well as the ref prefix. Matching on `guard:` alone was a silent
    data-loss bug: the chat path writes its trusted-query provenance as
    ``("trusted", "query:<question>", note)``, so every trusted edge ever written was dropped
    here — and the frontend branch that renders it (`WhyThisNumber.tsx`, `action === "trusted"`)
    could never fire. The evidence existed at both ends and only the middle was missing.

    The `caveat` carried through is the promoter's authored warrant sentence, verbatim — e.g.
    "Consistency-verified (reproduces this connection's prior answer), NOT independently
    checked for correctness." That distinction is the whole point of surfacing this at all, so
    it is never paraphrased or shortened here.
    """
    out: list[dict] = []
    for e in lineage:
        ref = e.get("ref") or ""
        relation = e.get("relation") or ""
        if ref.startswith("guard:"):
            name = ref.split("guard:", 1)[1]
        elif relation in _NON_GUARD_RELATIONS:
            name = ref.split(":", 1)[1] if ":" in ref else ref
        else:
            continue
        out.append({
            "name": name,
            "fired": True,
            "action": relation,
            "caveat": e.get("detail") or "",
        })
    return out


def _metrics_from_lineage(lineage: list) -> dict:
    """The governed-metric enforcement view (B-7): which registered metrics were USED vs the
    answer DRIFTED from, which were available, which the question named but nothing governs."""
    used, drifted, available, proposed = [], [], [], []
    for e in lineage:
        rel, ref, detail = e.get("relation"), (e.get("ref") or ""), e.get("detail")
        name = ref.split("metric:", 1)[1] if ref.startswith("metric:") else ref
        if rel == "metric_used":
            used.append(name)
        elif rel == "metric_drift":
            drifted.append({"metric": name, "detail": detail})
        elif rel == "metric_available":
            available.append(name)
        elif rel == "metric_proposed":
            proposed.append({"metric": name, "detail": detail})
    return {"used": used, "drifted": drifted, "available": available, "proposed": proposed}


def _given_of(payload: dict, lineage: list) -> dict:
    """What the answer was given, by kind — the writer's summary when it kept one, else the ``given`` lineage rows."""
    if isinstance(payload.get("given"), dict) and payload["given"]:
        return {str(k): list(v) for k, v in payload["given"].items()}
    out: dict[str, list] = {}
    for e in lineage:
        if e.get("relation") != "given":
            continue
        ref = str(e.get("ref") or "")
        kind, _, rest = ref.partition(":")
        out.setdefault(kind or "item", []).append(e.get("detail") or rest or ref)
    return out


def build_public_receipt(raw: dict, *, connection: Optional[dict] = None,
                         signed: bool = True,
                         health_caveats: Optional[list] = None,
                         record: Optional[dict] = None) -> Optional[dict]:
    """Project a raw ledger receipt (`{artifact, lineage, job, cost}`) into the public
    contract. Pure — no I/O. Absent fields are honestly null/empty, never fabricated. When
    `signed`, an HMAC `signature` over the canonical body is attached.

    ``health_caveats`` are Wave Q4's data-quality caveats for the tables this answer read.
    They arrive as DATA rather than being fetched here, because this function's purity is
    a contract other callers rely on — reading the quality store from inside it would make
    a documented pure projection do I/O, and the caller already has the connection and the
    permission to read. The caller computes them with
    :func:`pramanyx.quality.caveats.caveats_for_answer`.

    ``record`` (phase 1 of the 2027 study) is the Record's two lines for this answer — the counted
    confidence of its class, with n, and who else was told — computed by the caller from the
    claim ledger and the departures ledger (`pramanyx/record/receipt_lines.py`) for the same reason
    the caveats are: this projection stays pure. Null when the caller had none to give.
    """
    if not raw or not raw.get("artifact"):
        return None
    art = raw["artifact"]
    payload = art.get("payload") if isinstance(art.get("payload"), dict) else {}
    lineage = raw.get("lineage") or []

    executed_sql = [
        {"sql": e.get("detail") or "", "label": f"query {i + 1}",
         "duration_ms": None, "row_count": None}
        for i, e in enumerate(lineage) if e.get("relation") == "source_sql" and e.get("detail")
    ]
    if not executed_sql and payload.get("sql"):
        executed_sql = [{"sql": payload["sql"], "label": "query 1",
                         "duration_ms": None, "row_count": None}]

    input_tables = [
        (e.get("ref") or "").split("table:", 1)[1]
        for e in lineage if e.get("relation") == "input" and (e.get("ref") or "").startswith("table:")
    ] or list(payload.get("tables") or [])

    guards = _guards_from_lineage(lineage)
    # Caveats: any explicit caveat stored on the answer, every FLAGGED guard's note, and
    # Wave Q4's data-quality caveats for the tables read.
    #
    # Assembled through `quality.caveats.assemble` rather than a local de-dup, because Q4's
    # rule is ONE caveat path: O6's declaration violations, trust_checks' result critiques,
    # the guard notes here and the health results all describe concerns to the same reader,
    # and a concern rendered twice in different words is one people stop reading. Two
    # de-dup implementations would be the first step back to that.
    guard_caveats = [g["caveat"] for g in guards
                     if g["action"] == "flagged" and g["caveat"]]
    from pramanyx.quality.caveats import assemble

    caveats = assemble(
        declaration_caveats=list(payload.get("caveats") or []) + guard_caveats,
        trust_caveats=list(health_caveats or []))

    conf = payload.get("confidence")
    confidence = {"level": (conf if isinstance(conf, str) else payload.get("confidence_level")),
                  "capped_by": payload.get("confidence_capped_by")}
    data_trust = {"window": payload.get("data_window"),
                  "coverage_notes": payload.get("coverage_notes")}
    model = dict(payload.get("model") or {"role": "coder", "id": None})
    # the one sentence that names it, for a receipt written before the sentence rode the payload too — and for one
    # that recorded only the CONFIGURED model, said as that and never as the model that answered
    if model.get("id") and not model.get("said"):
        from pramanyx.kernel.metering import answered_by_said
        model["said"] = (f"Model set for this install: {model['id']} — the receipt did not record which model answered."
                         if model.get("configured") or "backend" not in model else answered_by_said(model))

    receipt = {
        "receipt_version": PUBLIC_RECEIPT_VERSION,
        "id": art.get("id"),
        "created_at": art.get("created_at"),
        "mode": _mode(art.get("kind")),
        "question": payload.get("question") or "",
        "headline": payload.get("headline") or "",
        "connection": connection or {"id": art.get("conn_id"), "name": None, "dialect": None},
        "executed_sql": executed_sql,
        "input_tables": input_tables,
        # DE-4: the columns the statement read, each with how it was resolved (certain, likely,
        # possible) and its roles; `level` says whether columns were traced at all, so a
        # receipt written before DE-4 reads as "not traced", never as "read none".
        "columns": _columns_from_lineage(lineage),
        "guards": guards,
        "caveats": caveats,
        "metrics": _metrics_from_lineage(lineage),
        "confidence": confidence,
        "data_trust": data_trust,
        "model": model,
        # the dates the question's relative period was read as, on the person's clock; null when it named none
        "period": payload.get("period") or None,
        # Wave H2: the user-defined persona this answer ran as, or null when it ran unbound.
        # Null is the honest answer for an anonymous ask — the alternative, an empty agent
        # object, would render as a nameless agent on every receipt ever issued.
        "agent": payload.get("agent") or None,
        # Wave S2 — three things only the older per-mode panel could show, so the unified
        # receipt could not replace it without losing them. Rare but real: measured over 835
        # answer receipts, `learning` appears on 27, `activations` on 2, and there are 26
        # `resolved_ambiguity` edges. Rare is the reason to carry them, not to drop them —
        # they are exactly the runs where the loop did something worth seeing.
        "resolved_readings": [
            {"reading": (e.get("ref") or "").split("reading:", 1)[-1],
             "note": e.get("detail") or ""}
            for e in lineage if e.get("relation") == "resolved_ambiguity"
        ],
        "learning": payload.get("learning") or None,
        "activations": list(payload.get("activations") or []),
        # Wave P1 — the connection-graph nodes the planner was shown before writing this
        # SQL. Ids only: the labels and warrants are resolved against the LIVE graph by
        # `answer_trace`, so a node deleted since the answer is reported as gone rather
        # than rendered from a stale copy of itself.
        "grounded_in_graph": [
            e.get("ref") for e in lineage
            if e.get("relation") == "grounded_in_graph" and e.get("ref")
        ],
        # The plan of record (2026-11-27) — what the answer was GIVEN (Definitions, trusted queries, documents, findings, by
        # kind) and the PATH it took (the question's kind, depth, engine, why). Both were recorded and neither was on the
        # public receipt: "what touched what" could not be read for any answer.
        "given": _given_of(payload, lineage),
        "path": payload.get("path") or None,
        "cost": raw.get("cost"),
        # Phase 1 of the 2027 study — line two: how often answers of this kind held, COUNTED
        # with n (never the model's own estimate, which is `confidence` above as a word), and
        # who else was told. Live as of this read; null when the caller gave none.
        "record": record or None,
    }
    warehouse = public_warehouse_execution(art, payload, executed_sql)
    if warehouse is not None:
        receipt["warehouse_execution"] = warehouse
    if signed:
        receipt["signature"] = sign(receipt)
    return receipt
