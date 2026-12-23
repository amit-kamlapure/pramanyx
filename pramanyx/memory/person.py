"""A person's own memory — what they asked the coworker to remember about how they ask — behind one door.

Audit R10b (2026-12-09), a TRIAL: Hindsight (hindsightai/hindsight, MIT) as that memory. Two backends answer the same
five questions — remember, list, forget one, forget everything, and the person's preferences read into their
questions — and the ORGANISATION decides which one keeps it (`coworker_memory_hindsight`, off by default, an
admin's choice: what is remembered is sent to the Hindsight service and to the model it extracts facts with).

* `LedgerMemory` — the platform's own: rows of the person's in the ambiguity ledger (`remember_for`, punch list 90).
  The default, and byte-identical to before.
* `HindsightMemory` — one Hindsight bank per person (`pramanyx-<person>`), one document per remembered sentence, and a
  "preferences" mental model the service keeps up to date in the background. Reading it is a database read in the
  service, never a model call. When the setting is on it REPLACES the ledger for memories (one store per concept):
  the ledger's memory rows are neither written nor read while it is on, and the readers say how many they left out.

What never goes to Hindsight: anything but the sentence the person asked to be remembered. Metric definitions,
corrections, the meanings a person picked for a word, the ambiguity ledger's shared readings and the ontology stay in
the platform's own stores — Hindsight's facts are model-authored, and the provenance rule keeps those out of governed
stores (`tests/unit/test_person_memory_backends.py` holds this). Memories are not tied to a connection (a person's
memory is read on every connection), so removing a connection has none of them to take.

What the trial does not do: keep a replaced or withdrawn memory as history in the bank. Hindsight keeps no
superseded state, so replacing or withdrawing ERASES the old one there, and each door that does it says so.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

#: The organisation setting that hands a person's memory to Hindsight (`orgsettings/allows.py`).
SETTING = "coworker_memory_hindsight"
#: The mental model each bank keeps, read into each of the person's questions without a model call.
PREFERENCES_MODEL = "preferences"
_PREFERENCES_QUERY = ("How does this person want answers shown and worded — currency, rounding, units, periods, "
                      "regions they look after, charts — and what do their own words mean? Only what they asked to be "
                      "remembered; the newest wins where two disagree.")
#: The context a remembered sentence is retained with, so extraction reads it as the person's standing preference.
_RETAIN_CONTEXT = "a standing preference this person asked their analytics coworker to remember about how they ask"


class MemoryUnavailable(RuntimeError):
    """The backend that keeps memories did not answer; nothing was remembered, read or forgotten. Said, not hidden."""


class MemoryNotTheirs(LookupError):
    """``replaces`` (or a forget) named no current memory of the person's."""


@dataclass
class Memory:
    id: str
    text: str
    at: str = ""
    #: When it was replaced, and why — the ledger keeps these; the Hindsight bank keeps no replaced memory.
    replaced_at: str = ""
    why: str = ""


@dataclass
class Preferences:
    """What is read into the person's question: the lines, where they came from, and what was left out."""
    lines: list[str] = field(default_factory=list)
    source: str = ""
    left_out: str = ""


class PersonMemory(Protocol):
    name: str

    def list(self, who: str, org: str, *, include_replaced: bool = False) -> list[Memory]: ...
    def remember(self, who: str, text: str, org: str, *, replaces: str = "") -> tuple[Memory, Optional[Memory]]: ...
    def forget(self, who: str, memory_id: str, org: str) -> bool: ...
    def forget_everything(self, who: str, org: str) -> dict[str, Any]: ...
    def preferences(self, who: str, org: str) -> Preferences: ...
    def recall(self, who: str, about: str, org: str, *, k: int = 5) -> list[Memory]: ...


# ── the platform's own ─────────────────────────────────────────────────────────────────────────────────────────────


class LedgerMemory:
    """The person's rows in the ambiguity ledger — the platform's own memory, and the default."""
    name = "platform"

    def list(self, who: str, org: str, *, include_replaced: bool = False) -> list[Memory]:
        from pramanyx.semantic.ambiguity_ledger import memories_of
        return [Memory(m.id, m.resolved_reading, m.created_at, m.superseded_at or "", m.superseded_why or "")
                for m in memories_of(who, org_id=org, include_replaced=include_replaced)]

    def remember(self, who: str, text: str, org: str, *, replaces: str = "") -> tuple[Memory, Optional[Memory]]:
        from pramanyx.semantic import ambiguity_ledger as L
        old = next((m for m in self.list(who, org) if m.id == replaces), None) if replaces else None
        try:
            kept = L.remember_for(who, text, org_id=org, replaces=replaces)
        except L.MemoryNotTheirs:
            raise MemoryNotTheirs(replaces) from None
        if kept is None:
            raise ValueError("nothing to remember")
        return Memory(kept.id, kept.resolved_reading, kept.created_at), (old if old and old.id != kept.id else None)

    def forget(self, who: str, memory_id: str, org: str) -> bool:
        from pramanyx.semantic.ambiguity_ledger import forget_own
        return forget_own(memory_id, who, org_id=org)

    def forget_everything(self, who: str, org: str) -> dict[str, Any]:
        # The ledger's own forget-everything (every row of the person's) runs at the route, whichever backend is on.
        return {"backend": self.name, "memories": 0, "left": 0}

    def preferences(self, who: str, org: str) -> Preferences:
        from pramanyx.semantic.ambiguity_ledger import READ_INTO_EACH_QUESTION
        mine = self.list(who, org)
        if org == "default":  # pre-tenant records belong only to the install's original org
            mine = sorted(mine + self.list(who, ""), key=lambda m: m.at, reverse=True)
        left = len(mine) - READ_INTO_EACH_QUESTION
        return Preferences([m.text for m in mine[:READ_INTO_EACH_QUESTION]], "the platform's memory",
                           (f"{left} older memor{'y' if left == 1 else 'ies'} of theirs not read into this question: "
                            "only the newest are.") if left > 0 else "")

    def recall(self, who: str, about: str, org: str, *, k: int = 5) -> list[Memory]:
        # Build a disposable lexical index from live rows only. No copies survive
        # erasure and a withdrawn version can never supply a search hit.
        from pramanyx.semantic.lexical import bm25_scores
        live = self.list(who, org)
        scores = bm25_scores(about, [m.text for m in live])
        return [m for score, m in sorted(zip(scores, live), key=lambda pair: -pair[0]) if score > 0][:k]


# ── Hindsight ──────────────────────────────────────────────────────────────────────────────────────────────────────


def bank_of(who: str, org: str = "") -> str:
    """The person's bank: ``pramanyx-<person>`` (``pramanyx-<org>-<person>`` in an organisation other than the
    install's own ``default``), safe as a bank id."""
    def clean(s: str) -> str:
        return re.sub(r"[^a-z0-9@._+-]+", "-", (s or "").strip().lower())[:120]
    return "pramanyx-" + (f"{clean(org)}-" if org and org != "default" else "") + (clean(who) or "install")


class HindsightMemory:
    """One Hindsight bank per person. Every call to the service goes through `_send` — the one seam."""
    name = "hindsight"

    def __init__(self, url: str, *, timeout_s: float = 180.0) -> None:
        self.url = (url or "").rstrip("/")
        self.timeout_s = timeout_s

    def _send(self, method: str, path: str, *, json: Optional[dict] = None, params: Optional[dict] = None,
              timeout_s: Optional[float] = None) -> tuple[int, Any]:
        import httpx
        try:
            r = httpx.request(method, f"{self.url}{path}", json=json, params=params,
                              timeout=timeout_s or self.timeout_s)
        except httpx.HTTPError as exc:
            raise MemoryUnavailable(f"the memory service at {self.url} did not answer ({type(exc).__name__})") from exc
        try:
            body = r.json()
        except ValueError:
            body = r.text
        if r.status_code >= 500:
            raise MemoryUnavailable(f"the memory service at {self.url} failed ({r.status_code}): {str(body)[:200]}")
        return r.status_code, body

    def _bank(self, who: str, org: str) -> str:
        return f"/v1/default/banks/{bank_of(who, org)}"

    def _ensure(self, who: str, org: str) -> None:
        """The bank and its preferences mental model, made on the first memory. Making the model asks the service's
        model once (its first refresh); after that it refreshes in the background after each consolidation."""
        bank = self._bank(who, org)
        status, _ = self._send("GET", f"{bank}/mental-models/{PREFERENCES_MODEL}", timeout_s=15)
        if status == 200:
            return
        self._send("PUT", bank, json={"name": f"Pramanyx coworker memory of {who or 'this install'}"}, timeout_s=15)
        self._send("POST", f"{bank}/mental-models", timeout_s=15, json={
            "id": PREFERENCES_MODEL, "name": "Preferences", "source_query": _PREFERENCES_QUERY, "max_tokens": 1024,
            "trigger": {"refresh_after_consolidation": True}})

    def list(self, who: str, org: str, *, include_replaced: bool = False) -> list[Memory]:
        status, body = self._send("GET", f"{self._bank(who, org)}/documents", params={"limit": 1000}, timeout_s=15)
        if status == 404:
            return []
        rows = (body or {}).get("items") or [] if isinstance(body, dict) else []
        out = [Memory(str(r.get("id")), str((r.get("document_metadata") or {}).get("said") or ""),
                      str(r.get("created_at") or "")) for r in rows]
        return sorted(out, key=lambda m: m.at, reverse=True)

    def remember(self, who: str, text: str, org: str, *, replaces: str = "") -> tuple[Memory, Optional[Memory]]:
        from datetime import datetime, timezone
        said = " ".join((text or "").split())[:500]
        if not (who and said):
            raise ValueError("nothing to remember")
        old = None
        if replaces:
            old = next((m for m in self.list(who, org) if m.id == replaces), None)
            if old is None:
                raise MemoryNotTheirs(replaces)
        self._ensure(who, org)
        mid = f"mem-{uuid.uuid4().hex[:16]}"
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        status, body = self._send("POST", f"{self._bank(who, org)}/memories", json={"async": False, "items": [{
            "content": said, "context": _RETAIN_CONTEXT, "document_id": mid, "timestamp": at,
            "metadata": {"said": said, "by": "its person", "via": "pramanyx"}}]})
        if status >= 400:
            raise MemoryUnavailable(f"the memory service refused it ({status}): {str(body)[:200]}")
        if old is not None:
            # Hindsight keeps no replaced memory: the old one is erased from the bank, and the door says so.
            self._send("DELETE", f"{self._bank(who, org)}/documents/{old.id}", timeout_s=30)
            old.why = "erased from the memory service: it keeps no replaced memory"
        return Memory(mid, said, at), old

    def forget(self, who: str, memory_id: str, org: str) -> bool:
        if not re.fullmatch(r"mem-[0-9a-f]{16}", memory_id or ""):
            return False
        status, _ = self._send("DELETE", f"{self._bank(who, org)}/documents/{memory_id}", timeout_s=30)
        return status < 300

    def forget_everything(self, who: str, org: str) -> dict[str, Any]:
        """The person's bank, deleted — and read again to be sure it is gone."""
        n = len(self.list(who, org))
        status, _ = self._send("DELETE", self._bank(who, org), timeout_s=60)
        left = len(self.list(who, org))
        return {"backend": self.name, "bank": bank_of(who, org), "memories": n, "left": left,
                "deleted": status < 300 or status == 404}

    def preferences(self, who: str, org: str) -> Preferences:
        """The preferences mental model — a database read in the service, no model call. While the model has not been
        written yet (its first refresh runs in the background), the remembered sentences themselves are read."""
        status, body = self._send("GET", f"{self._bank(who, org)}/mental-models/{PREFERENCES_MODEL}", timeout_s=10)
        content = str((body or {}).get("content") or "").strip() if status == 200 and isinstance(body, dict) else ""
        if content:
            return Preferences([ln.strip(" -•*") for ln in content.splitlines() if ln.strip(" -•*")],
                               "the preferences Hindsight keeps for them")
        said = [m.text for m in self.list(who, org) if m.text]
        return Preferences(said, "what they asked Hindsight to remember (its preferences summary is not written yet)"
                           if said else "")

    def recall(self, who: str, about: str, org: str, *, k: int = 5) -> list[Memory]:
        """Hindsight's own recall — four ways (meaning, words, links, time) re-ranked on this machine; no model call."""
        status, body = self._send("POST", f"{self._bank(who, org)}/memories/recall", timeout_s=30,
                                  json={"query": about, "budget": "low", "max_tokens": 2048})
        if status == 404 or not isinstance(body, dict):
            return []
        said = {m.id: m.text for m in self.list(who, org)}
        out: list[Memory] = []
        for r in body.get("results") or []:
            doc = str(r.get("document_id") or "")
            text = said.get(doc) or str(r.get("text") or "")
            if any(m.id == (doc or r.get("id")) for m in out):
                continue
            out.append(Memory(doc or str(r.get("id")), text, str(r.get("mentioned_at") or "")))
            if len(out) >= k:
                break
        return out


def backend() -> PersonMemory:
    """The backend the organisation chose: Hindsight when an admin allowed it, else the platform's own."""
    from pramanyx.orgsettings.allows import allows
    if allows(SETTING):
        from pramanyx.orgsettings.store import load_org_settings
        return HindsightMemory(getattr(load_org_settings(), "hindsight_url", "") or "http://127.0.0.1:8888")
    return LedgerMemory()
