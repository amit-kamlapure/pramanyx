"""Custom instructions — user-authored steering text, per connection and per Canvas.

Two levels, two stores (deliberately separate since Sprint 53): connection-level
instructions apply to every question on the connection; Canvas-level instructions
let two Canvases scoped to the same connection carry distinct business rules.
Written via ``PUT /connections/{id}/instructions`` and ``PUT /canvases/{id}/
instructions`` (the Canvas Configure panel's Instructions tab is the live editor).

Consumed by the ``instructions`` grounding block (``pramanyx/agent/grounding.py``)
— the free-text steering lever a data team reaches for before it has structured
KB entries: "fiscal year starts in February", "exclude test accounts", "revenue
means net_revenue". Unlike the connection KB, nothing here is question-matched;
what the user wrote is injected verbatim on every ask against the scope.

Storage: ``data/instructions.json`` / ``data/canvas_instructions.json``, keyed by
connection / canvas id. Paths are resolved PER CALL (not captured at import) so
the conftest's ``PRAMANYX_INSTRUCTIONS_FILE`` / ``PRAMANYX_CANVAS_INSTRUCTIONS_FILE``
overrides — and a test's ``monkeypatch.setenv`` — always win without a module
reload.
"""
from __future__ import annotations

import json
from pathlib import Path

from pramanyx.db.sqlite_util import resolve_db_path

_CONN_DEFAULT = Path(__file__).parent.parent.parent / "data" / "instructions.json"
_CANVAS_DEFAULT = Path(__file__).parent.parent.parent / "data" / "canvas_instructions.json"


def _conn_file() -> Path:
    return resolve_db_path("PRAMANYX_INSTRUCTIONS_FILE", _CONN_DEFAULT)


def _canvas_file() -> Path:
    return resolve_db_path("PRAMANYX_CANVAS_INSTRUCTIONS_FILE", _CANVAS_DEFAULT)


def _load(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            return {}
    return {}


def _save(path: Path, key: str, text: str) -> None:
    data = _load(path)
    data.setdefault(key, {})["text"] = text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def connection_instructions(conn_id: str) -> str:
    return _load(_conn_file()).get(conn_id, {}).get("text", "")


def set_connection_instructions(conn_id: str, text: str) -> None:
    _save(_conn_file(), conn_id, text)


def canvas_instructions(canvas_id: str) -> str:
    return _load(_canvas_file()).get(canvas_id, {}).get("text", "")


def set_canvas_instructions(canvas_id: str, text: str) -> None:
    _save(_canvas_file(), canvas_id, text)


def remove_canvas_instructions(canvas_id: str) -> bool:
    """Take a removed canvas's instructions with it — removal takes everything but the audit (2026-10-11). Before this
    a deleted canvas's instructions stayed readable at ``GET /canvases/{id}/instructions`` (audit 2026-12-08, R7a).
    True when there were some."""
    path = _canvas_file()
    data = _load(path)
    if canvas_id not in data:
        return False
    del data[canvas_id]
    path.write_text(json.dumps(data, indent=2))
    return True


def organisation_instructions() -> str:
    """What the organisation wrote for every question on every connection (punch list 94, 2026-11-18): Settings ▸
    Organization ▸ Instructions for every answer, saved with the organisation settings. '' when nothing is written, or
    when the settings cannot be read — a connection's own instructions still apply then."""
    try:
        from pramanyx.orgsettings.store import load_org_settings
        return (load_org_settings().instructions or "").strip()
    except Exception as exc:  # noqa: BLE001 — said, and the connection's own instructions still render
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "the organisation's instructions could not be read; the connection's own still apply",
                 counter="instructions.organisation_read")
        return ""


def build_instructions_block(connection_id: str, canvas_id: str = "") -> str:
    """The prompt block for one (connection, canvas) — '' when nothing is stored,
    so the prompt stays byte-identical for everyone who never wrote instructions.

    The organisation's text (punch list 94) leads, for every connection; the
    connection's follows and is labelled as taking precedence, being the narrower
    scope. With no organisation text the block is what it always was.

    Canvas text renders AFTER connection text and is labelled as taking precedence:
    the Canvas is the narrower scope, and Sprint 53 split the stores precisely so a
    Canvas could sharpen (or contradict) the connection-wide rules.
    """
    org_text = organisation_instructions()
    conn_text = connection_instructions(connection_id).strip() if connection_id else ""
    canvas_text = canvas_instructions(canvas_id).strip() if canvas_id else ""
    if not org_text and not conn_text and not canvas_text:
        return ""
    lines = ["CUSTOM INSTRUCTIONS (user-authored; follow them when writing SQL and presenting results):"]
    if org_text:
        lines.append("For the whole organisation:")
        lines.append(org_text)
    if conn_text:
        if org_text:
            lines.append("")
            lines.append("For this connection (takes precedence on conflict):")
        lines.append(conn_text)
    if canvas_text:
        if conn_text or org_text:
            lines.append("")
            lines.append("For this Canvas specifically (takes precedence on conflict):")
        lines.append(canvas_text)
    return "\n".join(lines) + "\n\n"
