"""A dashboard's spec, kept as versions (Arc CT, CT-3; the home moved to a person in CT-7).

**No new store.** The Ledger already keeps versioned artifacts — ``artifact_write`` writes the
next version for a natural key and stamps ``superseded_by`` on the one before, with lineage
and a tenant — and BR-6 keeps every Briefing that way. A dashboard's spec is the same shape, so
it is an artifact of kind ``cockpit``, one natural key per person's dashboard
(``pramanyx/dashboards/home.py``). A person's dashboards are the current artifacts under their prefix.

**Keeping is an act of approval, and it can be refused.** That is the difference from a
Briefing's history, which is written in passing and must never break the page it records.
Here a person approved something, so every outcome is SAID: ``kept``, ``unchanged``,
``refused`` (the validator's sentences), ``not_checked`` (the validator could not run — and
then nothing is kept), or ``failed`` (the write itself went wrong).

**Provenance is required.** A spec is kept with the name of the person who approved it and
where it came from. Without both it is refused.

**Supersede, never delete.** An edit is the next version. Going back is the next version too:
``restore`` keeps an earlier spec again, checked against the cards as they are today. Retiring
a dashboard is a version that says so, and its history stays readable.

**A version is a change of the spec**, not an act of approving: approving the same spec twice
writes nothing, by the same reasoning that keeps a Briefing from versioning on every visit.

A dashboard that lived in a Data Canvas before the home moved is read here by its old key, and
retired when it moves (``canvas_*``); nothing new is kept under a canvas.

**An App publishes one version** (Arc ED, ED-4; the user, 2026-10-24: readers see the last published version). Each
version says where it stands on the platform's one publication axis (``kernel/lifecycle.py``): a keep is a *draft*, a
publish *published*, an unpublish or a retire *archived*. Who a dashboard reaches is still its newest version's
audience — an edit carries it, an unpublish clears it at once — but what its readers read is the version last
published, until the owner publishes again.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from pramanyx.cards.models import StoredCard
from pramanyx.dashboards import validate as _validate
from pramanyx.dashboards.home import NOBODY_IN_PARTICULAR, Home, owner_of, prefix
from pramanyx.kernel import lifecycle
from pramanyx.kernel.errors import tolerate

#: The artifact kind, for a person's dashboard and a canvas's alike — and, since Arc CA (2026-12-02), a custom app.
KIND = "cockpit"

#: What an app in the Apps area is (Arc CA): a dashboard (a spec of cards and pieces) or a custom app (one HTML page a
#: model wrote whole, `pramanyx/apps`). A version that says neither is a dashboard: every one kept before CA is.
DASHBOARD = "dashboard"
CUSTOM_APP = "custom_app"


def kind_of(payload: Optional[dict]) -> str:
    return CUSTOM_APP if (payload or {}).get("kind") == CUSTOM_APP else DASHBOARD

KEPT = "kept"
UNCHANGED = "unchanged"
REFUSED = "refused"
NOT_CHECKED = "not_checked"
FAILED = "failed"


@dataclass(frozen=True)
class Kept:
    """What happened when a spec was offered for keeping. ``kept`` is True only when a new
    version was written."""
    status: str
    version: Optional[int] = None
    artifact_id: str = ""
    sentences: tuple[str, ...] = ()

    @property
    def kept(self) -> bool:
        return self.status == KEPT

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "kept": self.kept, "version": self.version,
                "artifact_id": self.artifact_id, "sentences": list(self.sentences)}


def publication_of(payload: dict) -> lifecycle.PublicationState:
    """Where a version stands on the publication axis. A version kept before an App had versions of its own records
    no state; its audience read it the moment it was kept, so it projects as published when it reached anyone — what
    they read then is what they keep reading."""
    recorded = lifecycle.state_of(payload)
    if recorded:
        return recorded
    if payload.get("retired"):
        return "archived"
    return "published" if payload.get("published_to") else "draft"


def _stamped(payload: dict, state: lifecycle.PublicationState, by: str) -> dict:
    """The payload with its publication state — never a stamp copied forward from the version before."""
    from pramanyx.util.time import now_iso_z
    out = {k: v for k, v in payload.items() if k != "_lifecycle"}
    out["_lifecycle"] = lifecycle.stamp(state, by=by.strip(),
                                        published_at=now_iso_z() if state == "published" else "")
    return out


def nothing_to_publish(published_to: Any, state: str, targets: list) -> bool:
    """Whether publishing to ``targets`` would change nothing a reader reads: the same audience as now and nothing kept
    since the version they read."""
    same = list(targets) == list(published_to or [])
    if not same or not targets:
        return same
    return state == "published"


def canvas_key(canvas_id: str) -> str:
    """Where a canvas's dashboard was kept, before the home moved."""
    return f"cockpit:{canvas_id}"


def _canonical(spec: Any) -> str:
    return json.dumps(spec, sort_keys=True, separators=(",", ":"), default=str)


def changes(before: Optional[dict], after: Optional[dict]) -> dict[str, list[str]]:
    """Which elements a version added, removed or changed, by their keys. What a history
    shows beside a version, so a reader need not compare two specs by eye."""
    b = (before or {}).get("elements") or {}
    a = (after or {}).get("elements") or {}
    return {
        "added": sorted(k for k in a if k not in b),
        "removed": sorted(k for k in b if k not in a),
        "changed": sorted(k for k in a if k in b and a[k] != b[k]),
    }


def _mine(row: Optional[dict]) -> Optional[dict]:
    """The row, if it is this tenant's dashboard. The Ledger reads a natural key across
    tenants; a key is not a secret, so the tenant is checked here."""
    from pramanyx.org.context import current_org_id
    if not row or row.get("kind") != KIND:
        return None
    if (row.get("org_id") or "default") != current_org_id():
        return None
    return row if isinstance(row.get("payload"), dict) else None


def is_mine(row: Optional[dict]) -> bool:
    """Whether a Ledger row is a dashboard version of this tenant's — the read every lister makes."""
    return _mine(row) is not None


def title_of(spec: Any) -> str:
    try:
        return str(spec["elements"][spec["root"]]["props"]["title"])
    except (KeyError, TypeError):
        return ""


def _app_said(app: Optional[dict], *, with_html: bool) -> Optional[dict]:
    """A custom app's own fields as a reader takes them — its page only when it is asked for."""
    if not isinstance(app, dict):
        return None
    out = {k: app.get(k) for k in ("title", "description", "prompt", "built_by", "hash", "bytes", "test", "noted")
           if app.get(k) is not None}
    if with_html:
        out["html"] = app.get("html") or ""
    return out


def publication_owner(owner: str, published_by: str) -> str:
    """Use the signed owner's home or, for the local default home, the original publisher.
    A worker or a later editor cannot supply missing historical attribution."""
    name = owner.strip()
    if name == NOBODY_IN_PARTICULAR:
        name = published_by.strip().removeprefix("user:").strip()
        if name in ("person", "local operator", NOBODY_IN_PARTICULAR):
            return ""
    return "" if name == "anonymous" else name


def _recorded_owner(row: dict) -> str:
    p = row["payload"]
    if p.get("publication_owner") or not p.get("published_to"):
        return p.get("publication_owner") or ""
    # Earlier versions already carried the home key and the publisher's stamp.
    owner = owner_of(row["natural_key"], row["conn_id"])
    return publication_owner(owner, p.get("published_by") or "")


def _entry(row: dict, *, with_spec: bool) -> dict[str, Any]:
    p = row["payload"]
    out = {
        "kind": kind_of(p),
        "version": row.get("version"),
        "artifact_id": row.get("id") or "",
        "kept_at": row.get("created_at") or "",
        "current": row.get("superseded_by") is None,
        "retired": bool(p.get("retired")),
        "approved_by": p.get("approved_by") or "",
        "source": p.get("source") or "",
        "note": p.get("note") or "",
        "vocabulary_version": p.get("vocabulary_version") or 0,
        "written_by_model": bool(p.get("written_by_model", True)),
        "cards": list(p.get("cards") or []),
        "changes": p.get("changes") or {"added": [], "removed": [], "changed": []},
        # Who this version reaches beyond its owner, and who published it (the canvas, B5).
        "published_to": list(p.get("published_to") or []),
        "published_by": p.get("published_by") or "",
        "publication_owner": _recorded_owner(row),
        # Arc OC-4 — the ontology release a version holding pieces was composed against.
        **({"ontology_release": p["ontology_release"]} if p.get("ontology_release") else {}),
        # Arc ED-4 — draft, published or archived: whether this version is one an App's readers read.
        "state": publication_of(p),
    }
    if with_spec:
        out["spec"] = p.get("spec")
    if out["kind"] == CUSTOM_APP:
        out["app"] = _app_said(p.get("app"), with_html=with_spec)
    return out


def title_of_payload(payload: Optional[dict]) -> str:
    """What an app is called: a custom app by its own title, a dashboard by its root's, a retired one as it was."""
    p = payload or {}
    if kind_of(p) == CUSTOM_APP:
        return str(((p.get("app") or {}).get("title")) or p.get("title") or "")
    return title_of(p.get("spec")) or str(p.get("title") or "")


def _latest_row(key: str) -> Optional[dict]:
    from pramanyx.kernel.ledger import Ledger
    return _mine(Ledger.default().artifact_latest(key))


def latest(home: Home) -> Optional[dict]:
    """The newest version, with its spec — or None when this person has no such dashboard.
    A retired dashboard is returned, with ``retired`` True and no spec: that it was retired,
    when and by whom is something a reader is owed. It also says which version the App's
    readers read (``published_version``), None while it reaches nobody."""
    row = _latest_row(home.key)
    if not row:
        return None
    out = _entry(row, with_spec=True)
    reached = not out["retired"] and bool(out["published_to"])
    read = published(home.key) if reached else None
    out["published_version"] = read["version"] if read else None
    out["published_title"] = title_of_payload(read) if read else ""
    return out


def published(key: str) -> Optional[dict]:
    """The version an App's readers read, by the dashboard's natural key (``Home.key``), with its spec: the newest one
    published — or None when none is. Who it reaches is the newest version's audience, which the caller checks first
    (:func:`latest`)."""
    from pramanyx.kernel.ledger import Ledger
    for row in Ledger.default().artifact_versions(key, limit=1000):
        if _mine(row) and publication_of(row["payload"]) == "published":
            return _entry(row, with_spec=True)
    return None


def _card_titles(specs) -> dict:
    """The title of every card the specs place, by card id — History names a card by what it is called, never its id."""
    from pramanyx.cards.store import get_card
    ids = {str((el.get("props") or {}).get("card") or "") for spec in specs if isinstance(spec, dict)
           for el in (spec.get("elements") or {}).values() if isinstance(el, dict) and el.get("type") == "Card"}
    out = {}
    for card_id in sorted(i for i in ids if i):
        card = get_card(card_id)
        if card is not None and card.title:
            out[card_id] = card.title
    return out


def history(home: Home, *, limit: int = 50) -> list[dict]:
    """Every version, newest first, without the specs — each saying in words what it changed of the one before it
    (Arc AP-6, `changelog`), read from the two specs the ledger keeps."""
    from pramanyx.dashboards import changelog
    from pramanyx.kernel.ledger import Ledger
    rows = [r for r in Ledger.default().artifact_versions(home.key, limit=limit + 1) if _mine(r)]
    titles = _card_titles(r["payload"].get("spec") for r in rows)
    out = []
    for i, row in enumerate(rows[:limit]):
        entry = _entry(row, with_spec=False)
        payload = row["payload"]
        before = rows[i + 1]["payload"] if i + 1 < len(rows) else {}
        if kind_of(payload) == CUSTOM_APP or kind_of(before) == CUSTOM_APP:
            entry["said"] = _custom_app_said(before, payload)
        elif payload.get("retired"):
            entry["said"] = ["Retired the dashboard"]
        elif before.get("retired"):
            entry["said"] = ["Brought the dashboard back"]
        elif before and _canonical(before.get("spec")) == _canonical(payload.get("spec")):
            entry["said"] = []                  # published, unpublished or re-pinned: its source says which
        else:
            entry["said"] = changelog.said(before.get("spec"), payload.get("spec"), titles)
        out.append(entry)
    return out


def _app_hash(payload: Optional[dict]) -> str:
    return str(((payload or {}).get("app") or {}).get("hash") or "")


def _custom_app_said(before: dict, after: dict) -> list[str]:
    """What a custom app's version changed of the one before, in words."""
    if after.get("retired"):
        return ["Retired the app"]
    if not before:
        return ["Wrote the app"]
    if before.get("retired"):
        return ["Brought the app back"]
    if _app_hash(before) != _app_hash(after):
        return ["Rewrote the page"]
    words = lambda p: [((p.get("app") or {}).get(k) or "") for k in ("title", "description", "prompt")]  # noqa: E731
    if words(before) != words(after):
        return ["Changed its name or description"]
    return []                                   # published, unpublished or tested: its source says which


def version(home: Home, number: int) -> Optional[dict]:
    """One version, with its spec."""
    from pramanyx.kernel.ledger import Ledger
    for row in Ledger.default().artifact_versions(home.key, limit=1000):
        if row.get("version") == number and _mine(row):
            return _entry(row, with_spec=True)
    return None


#: The most pieces a dashboard's miniature on the dashboards home draws.
MAX_OUTLINE = 32
#: What a miniature leaves out: a filter column and a drawer sit beside the page, not on it.
_NOT_ON_THE_PAGE = {"ObjectFilters", "QueryFilters", "GlobalFilters", "GlobalFilter", "Drawer"}


def outline_of(spec: Any, *, cards: bool = False) -> list[dict]:
    """What a dashboard opens on, piece by piece in reading order: each piece's kind and the room it says it takes.
    The dashboards home draws its miniature from this. Layout only: no title, no figure, nothing a card read. With
    ``cards``, every tab is walked and each card's piece names the card it places, for the person a draft is being made for."""
    elements = spec.get("elements") if isinstance(spec, dict) else None
    if not isinstance(elements, dict):
        return []
    out: list[dict] = []

    def walk(key: Any, depth: int) -> None:
        element = elements.get(key)
        if not isinstance(element, dict) or depth > 8 or len(out) >= MAX_OUTLINE:
            return
        kind, children = element.get("type"), element.get("children") or []
        if kind == "Tabs" and not cards:                    # the tab it opens on
            seeded = (spec.get("state") or {}).get("tab") if isinstance(spec.get("state"), dict) else None
            named = [c for c in children if ((elements.get(c) or {}).get("props") or {}).get("name") == seeded]
            for child in (named or children)[:1]:
                walk(child, depth + 1)
        elif kind in ("Cockpit", "Tabs", "Tab", "Section"):
            for child in children:
                walk(child, depth + 1)
        elif kind not in _NOT_ON_THE_PAGE:
            props = element.get("props") or {}
            out.append({"kind": kind, **{k: props[k] for k in ("size", "w", "h") if props.get(k) is not None},
                        **({"card": props.get("card")} if cards and kind == "Card" else {})})

    walk(spec.get("root"), 0)
    return out


def of_person(connection_id: str, owner: str, *, summary: bool = False) -> list[dict]:
    """This person's dashboards on this connection, as they stand now — retired ones included,
    and said to be — oldest first, so the strip keeps its order as dashboards are added.
    Discover sorts current versions itself. Its summaries need neither the outline nor
    a history read for each dashboard's original creation date."""
    from pramanyx.kernel.ledger import Ledger
    mine = prefix(connection_id, owner)
    rows = [r for r in Ledger.default().artifacts_of_kind(KIND, conn_id=connection_id, limit=1000)
            if str(r.get("natural_key") or "").startswith(mine) and _mine(r)]
    out = []
    for row in rows:
        entry = _entry(row, with_spec=False)
        # the dashboard's id twice: under the name the home strip has always read, and under the word new code says
        dashboard_id = row["natural_key"][len(mine):]
        entry.update(cockpit_id=dashboard_id, dashboard_id=dashboard_id, title=title_of_payload(row["payload"]))
        if not summary:
            entry.update(started_at=_first_kept(row["natural_key"]), outline=outline_of(row["payload"].get("spec")))
        out.append(entry)
    if summary:
        return out
    return sorted(out, key=lambda c: (c["started_at"], c["cockpit_id"]))


def _first_kept(key: str) -> str:
    from pramanyx.kernel.ledger import Ledger
    rows = Ledger.default().artifact_versions(key, limit=1000)
    return str(rows[-1].get("created_at") or "") if rows else ""


def _provenance_missing(approved_by: str, source: str) -> Optional[Kept]:
    if not (approved_by or "").strip():
        return Kept(REFUSED, sentences=(
            "A dashboard is kept with the name of the person who approved it. None was given.",))
    if not (source or "").strip():
        return Kept(REFUSED, sentences=(
            "A dashboard is kept with where it came from — a proposal, or a person's own hand. "
            "Nothing was given.",))
    return None


def _write(key: str, connection_id: Optional[str], payload: dict, prior: Optional[dict], why: str,
           *, canvas_id: Optional[str] = None, also: Iterable[tuple[str, str, str]] = (),
           expected_versions: Optional[dict[str, int]] = None, new_card: Optional[StoredCard] = None) -> Kept:
    from pramanyx.kernel.ledger import ArtifactChanged, Ledger
    # Keep attribution through edits and withdrawal, independently of the live audience.
    if (prior and not canvas_id and "publication_owner" not in payload
            and (payload.get("published_to") or publication_of(payload) == "archived")):
        payload = {**payload, "publication_owner": _recorded_owner(prior)}
    try:
        companion = {}
        if new_card is not None:
            from pramanyx.cards.store import insert_with_dashboard
            companion["create_with"] = lambda conn: insert_with_dashboard(conn, new_card)
        art_id = Ledger.default().artifact_write(
            KIND, key, payload, conn_id=connection_id or None, canvas_id=canvas_id,
            expected_versions=expected_versions, **companion,
            lineage=[*([("supersedes", prior["id"], why)] if prior else []), *also] or None)
    except ArtifactChanged:
        if new_card is not None:
            return Kept(REFUSED, sentences=("That dashboard already exists. Start a new dashboard.",))
        return Kept(REFUSED, sentences=("The app or a linked sheet changed. Review the current link before publishing.",))
    except Exception as exc:
        tolerate(exc, f"a dashboard's version ({key}) could not be written; the caller is told it FAILED",
                 counter="cockpit.version.write", conn_id=connection_id or None, canvas_id=canvas_id)
        if new_card is not None:
            return Kept(FAILED, sentences=("Could not save the private chart and dashboard. Check your drafts before retrying.",))
        if expected_versions:
            return Kept(FAILED, sentences=("The app release could not be verified. Refresh before publishing.",))
        return Kept(FAILED, sentences=(
            f"The dashboard could not be kept: {type(exc).__name__}: {exc}. Nothing was changed.",))
    return Kept(KEPT, version=int((prior or {}).get("version") or 0) + 1, artifact_id=art_id)


def twin_cards(placed: Iterable[str], before: Iterable[str] = ()) -> list[str]:
    """A sentence for each card this keep places a second time under another id — the same metric or
    the same query (the user, 2026-10-08: the Executive Dashboard showed Revenue and Gross Margin Rate
    twice and the return rate three times). Only copies this keep ADDS are refused: a dashboard kept
    with copies before can still be kept, and is told nothing new."""
    from pramanyx.dashboards.cards import same_card_key
    from pramanyx.cards.store import get_card

    def groups(ids: Iterable[str]) -> dict[str, list]:
        out: dict[str, list] = {}
        for card_id in dict.fromkeys(str(i) for i in ids):
            card = get_card(card_id)
            key = same_card_key(card) if card is not None else ""
            if key:
                out.setdefault(key, []).append(card)
        return out

    was = {k: len(v) for k, v in groups(before).items()}
    said = []
    for key, cards in groups(placed).items():
        if len(cards) > 1 and len(cards) > was.get(key, 0):
            title = cards[0].title or cards[0].id
            said.append(f'"{title}" would be on this dashboard {len(cards)} times — cards '
                        f'{", ".join(c.id for c in cards)} measure the same thing. Keep one.')
    return said


def stamp_notes(spec: Any, before: Any, approved_by: str, *, now: Optional[str] = None,
                stamps_are_ours: bool = False) -> Any:
    """A note's author and date are the server's to write (the canvas, 2026-10-08): whatever a
    client sent in their place is replaced. A note whose words are the version before's keeps
    that version's stamps; one that is new, or whose words changed, is stamped with the person
    keeping it, now. ``stamps_are_ours`` is for a restore, whose spec was read back from the
    Ledger with stamps this server wrote: they are carried as they are."""
    if not isinstance(spec, dict) or not isinstance(spec.get("elements"), dict):
        return spec
    from pramanyx.util.time import now_iso_z
    stamp = now or now_iso_z()
    prior = before.get("elements") if isinstance(before, dict) and isinstance(before.get("elements"), dict) else {}
    out = copy.deepcopy(spec)
    for key, el in out["elements"].items():
        if not isinstance(el, dict) or el.get("type") != "Note" or not isinstance(el.get("props"), dict):
            continue
        props = el["props"]
        was = prior.get(key) if isinstance(prior.get(key), dict) else None
        kept = (was is not None and was.get("type") == "Note" and isinstance(was.get("props"), dict)
                and was["props"].get("text") == props.get("text") and was["props"].get("author"))
        if kept:
            props["author"] = str(was["props"]["author"])
            props["written_at"] = str(was["props"].get("written_at") or stamp)
        elif stamps_are_ours and props.get("author"):
            props["written_at"] = str(props.get("written_at") or stamp)
        else:
            props["author"] = approved_by.strip()
            props["written_at"] = stamp
    return out


def keep(home: Home, spec: Any, *, approved_by: str, source: str, note: str = "",
         also_known: Iterable[str] = (), written_by_model: bool = True,
         came_from: Iterable[tuple[str, str, str]] = (), stamps_are_ours: bool = False,
         repin: bool = False, new_card: Optional[StoredCard] = None) -> Kept:
    """Keep ``spec`` as this person's dashboard: the next version, or nothing at all.

    ``approved_by`` is the person who approved it; ``source`` is where it came from.
    ``also_known`` names cards the same approval has just created. ``written_by_model`` says
    whose words its titles are; it defaults to True, the strict reading, and is kept with the
    version so that going back to it holds it to the rule it was first held to.
    ``came_from`` is lineage beyond the version before — where a dashboard moved from.
    ``repin`` (Arc OC-4) pins a dashboard holding pieces to the ontology release in force now — a person read what
    changed since the release it was composed against, and keeps it; the spec may be unchanged.
    """
    missing = _provenance_missing(approved_by, source)
    if missing:
        return missing

    prior = _latest_row(home.key)
    before = (prior or {}).get("payload") or {}
    if new_card is not None:
        if prior:
            return Kept(REFUSED, sentences=("That dashboard already exists. Start a new dashboard.",))
        if not new_card.id or (new_card.connection_id, new_card.scope, new_card.scope_ref) != (
                home.connection_id, "user", home.owner):
            return Kept(REFUSED, sentences=("The chart must be your own on this connection.",))
        also_known = (new_card.id,)
    if kind_of(before) == CUSTOM_APP and not before.get("retired"):
        return Kept(REFUSED, sentences=("This is a custom app, not a dashboard: a dashboard's spec does not replace its "
                                        "page. Start a dashboard under an id of its own.",))
    spec = stamp_notes(spec, before.get("spec"), approved_by, stamps_are_ours=stamps_are_ours)

    verdict = _validate.check_spec_for_home(spec, home, also_known=also_known,
                                            model_written=written_by_model)
    if verdict.status == _validate.NOT_CHECKED:
        return Kept(NOT_CHECKED, sentences=verdict.sentences)
    if not verdict.accepted:
        return Kept(REFUSED, sentences=verdict.sentences)
    if new_card is not None and tuple(verdict.cards) != (new_card.id,):
        return Kept(REFUSED, sentences=("The new dashboard must contain the new chart.",))

    from pramanyx.dashboards import images
    not_held = images.not_held(home.connection_id, spec)
    if not_held:
        return Kept(REFUSED, sentences=tuple(not_held))
    from pramanyx.dashboards import pieces, questions, variables, wiring
    # Arc AP-2 — what each set reads, as the web reads it, once: the pieces that read a set are probed over it
    wired = wiring.read(spec)
    unresolved = pieces.apps_not_held(home.connection_id, home.owner, spec) + pieces.queries_not_resolved(spec) \
        + pieces.not_resolved(home.connection_id, spec, wiring=wired) \
        + wiring.not_resolved(home.connection_id, spec, wiring=wired) \
        + variables.not_resolved(home.connection_id, spec, wiring=wired) + variables.unheld(spec, verdict.cards, new_card=new_card) \
        + questions.not_resolved(home.connection_id, spec) \
        + (variables.unread(spec, verdict.cards) if written_by_model else [])
    if unresolved:
        return Kept(REFUSED, sentences=tuple(unresolved))
    copies = [] if new_card is not None else twin_cards(verdict.cards, before.get("cards") or [])
    if copies:
        return Kept(REFUSED, sentences=tuple(copies))
    pin = pieces.pin_for(home.connection_id, before, spec, repin=repin)
    if prior and not before.get("retired") and _canonical(before.get("spec")) == _canonical(spec) \
            and pin == str(before.get("ontology_release") or ""):
        return Kept(UNCHANGED, version=prior.get("version"), artifact_id=prior.get("id") or "")

    vocab = _validate.vocabulary() or {}
    payload = {
        "spec": spec, "retired": False,
        "approved_by": approved_by.strip(), "source": source.strip(), "note": note.strip(),
        "vocabulary_version": int(vocab.get("version") or 0),
        "written_by_model": bool(written_by_model),
        "cards": list(verdict.cards),
        "changes": changes(before.get("spec"), spec),
        # An edit does not unpublish: who the dashboard reaches carries to the next version. With App versions on
        # it is a draft, and they read the version last published until it is published.
        "published_to": list(before.get("published_to") or []) if not before.get("retired") else [],
        "published_by": (before.get("published_by") or "") if not before.get("retired") else "",
        **({"ontology_release": pin} if pin else {}),
    }
    payload = _stamped(payload, "draft", approved_by)
    kept = _write(home.key, home.connection_id, payload, prior, "the spec changed", also=came_from, new_card=new_card)
    if kept.status == KEPT:
        # PENDING 54 — a question taken off stops being asked; one put back (or kept again after a retire) is asked again
        from pramanyx.dashboards import questions
        questions.follow(None if before.get("retired") else before.get("spec"), spec)
    return kept


def publish(home: Home, to: list[dict], *, approved_by: str) -> Kept:
    """Publish the dashboard as it stands to ``to`` — groups and roles, each ``{"kind", "id", "name"}``
    as :mod:`pramanyx.dashboards.sharing` resolved them — or, with an empty ``to``, unpublish it.
    Either is a version: the spec is the same, and who it reaches changed."""
    missing = _provenance_missing(approved_by, "published")
    if missing:
        return missing
    prior = _latest_row(home.key)
    if prior is None:
        return Kept(REFUSED, sentences=("There is no such dashboard to publish.",))
    before = prior["payload"]
    custom = kind_of(before) == CUSTOM_APP
    if before.get("retired") or not (before.get("app") if custom else before.get("spec")):
        return Kept(REFUSED, sentences=("A retired app is not published. Bring it back first.",))
    targets = [{"kind": str(t["kind"]), "id": str(t["id"]), "name": str(t.get("name") or t["id"])} for t in to]
    owner = publication_owner(home.owner, approved_by)
    if targets and not owner:
        return Kept(REFUSED, sentences=("Publishing requires a named dashboard owner.",))
    if nothing_to_publish(before.get("published_to"), publication_of(before), targets) and (
        not targets or _recorded_owner(prior)
    ):
        return Kept(UNCHANGED, version=prior.get("version"), artifact_id=prior.get("id") or "")
    checked: dict[str, int] = {}
    if targets and custom:
        # Arc CA — a page reaches its readers only once it was tested as it stands, and passed (the user, 2026-12-02:
        # "provided we test it first")
        unproven = untested(before.get("app") or {})
        if unproven:
            return Kept(REFUSED, sentences=(unproven,))
        # The page hash covers the link, but its sheet can change or disappear
        # after a passing test. Resolve it again as the publishing actor.
        from pramanyx.apps.release import sheet_check
        finding = sheet_check(before["app"]["html"], expected_versions=checked)["finding"]
        if finding:
            return Kept(REFUSED, sentences=(finding,))
        if checked:
            checked[home.key] = prior["version"]
    elif targets:
        # a control its readers would move to no effect does not reach them; unpublishing is never refused
        from pramanyx.dashboards import variables
        unread = variables.unread(before["spec"], before.get("cards") or ())
        if unread:
            return Kept(REFUSED, sentences=tuple(unread))
    names = ", ".join(t["name"] for t in targets)
    payload = {
        **before,
        "approved_by": approved_by.strip(),
        "source": f"published to {names}" if targets else "unpublished",
        "note": "",
        "changes": {"added": [], "removed": [], "changed": []},
        "published_to": targets,
        "published_by": approved_by.strip() if targets else "",
        "publication_owner": owner if targets else _recorded_owner(prior),
    }
    # Arc ED-4 — publishing makes the dashboard as it stands what its readers read; unpublishing reaches nobody
    payload = _stamped(payload, "published" if targets else "archived", approved_by)
    return _write(home.key, home.connection_id, payload, prior, "published" if targets else "unpublished",
                  expected_versions=checked or None)


def restore(home: Home, number: int, *, approved_by: str) -> Kept:
    """Go back to an earlier version by keeping its spec AGAIN, as the newest. It is checked
    against the cards as they are today: a card removed since then makes the restore a
    refusal, which is the honest answer."""
    earlier = version(home, number)
    if earlier is None:
        return Kept(REFUSED, sentences=(f"This dashboard has no version {number}.",))
    if earlier.get("kind") == CUSTOM_APP:
        app = earlier.get("app") or {}
        if earlier["retired"] or not app.get("html"):
            return Kept(REFUSED, sentences=(f"Version {number} is the one that retired the app; it holds no page.",))
        return keep_app(home, app, approved_by=approved_by, source=f"restored from version {number}")
    if earlier["retired"] or earlier.get("spec") is None:
        return Kept(REFUSED, sentences=(
            f"Version {number} is the one that retired the dashboard; it holds no spec to go back to.",))
    return keep(home, earlier["spec"], approved_by=approved_by,
                source=f"restored from version {number}",
                written_by_model=earlier["written_by_model"], stamps_are_ours=True)


def _retired_payload(before: dict, approved_by: str, note: str) -> dict:
    return _stamped(_retired_fields(before, approved_by, note), "archived", approved_by)


def _retired_fields(before: dict, approved_by: str, note: str) -> dict:
    return {
        **({"kind": CUSTOM_APP, "app": None} if kind_of(before) == CUSTOM_APP else {}),
        "spec": None, "retired": True, "title": title_of_payload(before),
        "approved_by": approved_by.strip(), "source": "retired", "note": note.strip(),
        "vocabulary_version": before.get("vocabulary_version") or 0,
        "written_by_model": False,
        "cards": [],
        "changes": changes(before.get("spec"), None),
        # A retired dashboard reaches nobody.
        "published_to": [],
        "published_by": "",
    }


def retire(home: Home, *, approved_by: str, note: str = "") -> Kept:
    """Retire this dashboard. Written as a version that says so: the history stays, and a later
    ``keep`` or ``restore`` brings it back as the version after it."""
    missing = _provenance_missing(approved_by, "retired")
    if missing:
        return missing
    prior = _latest_row(home.key)
    if prior is None:
        return Kept(REFUSED, sentences=("There is no such dashboard to retire.",))
    before = prior["payload"]
    if before.get("retired"):
        return Kept(UNCHANGED, version=prior.get("version"), artifact_id=prior.get("id") or "")
    kept = _write(home.key, home.connection_id, _retired_payload(before, approved_by, note), prior,
                  "the dashboard was retired")
    if kept.status == KEPT:
        from pramanyx.dashboards import questions
        questions.follow(before.get("spec"), None)       # a retired dashboard's questions stop being asked
    return kept


# ── a custom app (Arc CA) ────────────────────────────────────────────────────────────────────────

#: The fields of a custom app a caller gives; the rest (its hash, its size, what reading it noted) are worked out here.
APP_FIELDS = ("html", "title", "description", "prompt", "built_by", "test")


def untested(app: dict) -> str:
    """Why this page may not reach readers yet, or "" when it was tested as it stands and passed."""
    test = app.get("test") or {}
    if not test:
        return "The app's page has not been tested. Test it before it is published."
    if test.get("hash") != app.get("hash"):
        return "The app's page changed since it was tested. Test it again before it is published."
    if test.get("status") != "passed":
        found = "; ".join(str(f) for f in (test.get("findings") or [])[:3])
        return "The app's page did not pass its test" + (f": {found}" if found else "") + ". Fix it and test it again."
    return ""


def _keep_preview(home: Home, picture: str) -> None:
    """The keeper's picture of the page their test opened, kept as their preview of the app. A picture that cannot be
    kept leaves the card drawing its layout — the version is kept all the same."""
    import base64
    import binascii
    from pramanyx.dashboards import previews
    try:
        previews.put(*home.as_params().values(), base64.b64decode(picture))  # its connection, keeper and id
    except (previews.Refused, ValueError, OSError, binascii.Error):
        return


def keep_app(home: Home, app: dict, *, approved_by: str, source: str, note: str = "") -> Kept:
    """Keep ``app`` — a custom app's page and what it is — as the next version of this app, or nothing at all.

    The page is read first (`apps.page.read`) and refused with every reason at once. A test's verdict is kept with it
    only when it was a verdict on exactly this page; otherwise the version says it is untested. Keeping the same page
    with the same words writes nothing."""
    from pramanyx.apps import page as _page
    missing = _provenance_missing(approved_by, source)
    if missing:
        return missing
    html = str(app.get("html") or "")
    title = " ".join(str(app.get("title") or "").split())[:120]
    if not title:
        return Kept(REFUSED, sentences=("A custom app is kept with a name. None was given.",))
    seen = _page.read(html)
    if not seen.accepted:
        return Kept(REFUSED, sentences=seen.refused)
    prior = _latest_row(home.key)
    before = (prior or {}).get("payload") or {}
    if prior and kind_of(before) != CUSTOM_APP and not before.get("retired"):
        return Kept(REFUSED, sentences=("This id is a dashboard. A custom app takes an id of its own.",))
    fingerprint = _page.page_hash(html)
    test = app.get("test") if isinstance(app.get("test"), dict) else None
    # the test's picture of the page is the keeper's preview (`previews.py`), never part of the version itself
    picture = test.get("preview") if test else None
    if test is not None and "preview" in test:
        test = {k: v for k, v in test.items() if k != "preview"}
    if isinstance(picture, str) and picture and test is not None and test.get("hash") == fingerprint:
        _keep_preview(home, picture)
    earlier = before.get("app") or {}
    if test is None and earlier.get("hash") == fingerprint:
        test = earlier.get("test")                   # the page did not change: its last verdict still describes it
    if test is not None and test.get("hash") != fingerprint:
        test = None                                  # a verdict on another page says nothing about this one
    kept_app = {
        "html": html, "title": title,
        "description": " ".join(str(app.get("description") or "").split())[:400],
        "prompt": str(app.get("prompt") or "")[:20_000],
        "built_by": app.get("built_by") if isinstance(app.get("built_by"), dict) else {},
        "hash": fingerprint, "bytes": len(html.encode("utf-8")),
        "noted": list(seen.noted),
        **({"test": test} if test else {}),
    }
    if prior and not before.get("retired") and _canonical(earlier) == _canonical(kept_app):
        return Kept(UNCHANGED, version=prior.get("version"), artifact_id=prior.get("id") or "")
    payload = {
        "kind": CUSTOM_APP, "app": kept_app, "spec": None, "retired": False,
        "approved_by": approved_by.strip(), "source": source.strip(), "note": note.strip(),
        "written_by_model": True, "cards": [],
        "changes": {"added": [], "removed": [], "changed": [] if earlier.get("hash") == fingerprint else ["page"]},
        "published_to": list(before.get("published_to") or []) if not before.get("retired") else [],
        "published_by": (before.get("published_by") or "") if not before.get("retired") else "",
    }
    payload = _stamped(payload, "draft", approved_by)
    return _write(home.key, home.connection_id, payload, prior,
                  "the page changed" if earlier.get("hash") != fingerprint else "its words changed")


# ── a dashboard that lived in a canvas ────────────────────────────────────────────────────────

def canvas_latest(canvas_id: str) -> Optional[dict]:
    """A canvas's dashboard as it was left, with its spec — or None."""
    row = _latest_row(canvas_key(canvas_id))
    return _entry(row, with_spec=True) if row else None


def canvas_dashboards(connection_id: str) -> list[dict]:
    """The canvas dashboards on this connection that still stand — each one waiting to be moved
    to a person's Briefing. A retired one is not listed: it has moved, or was let go."""
    from pramanyx.kernel.ledger import Ledger
    out = []
    for row in Ledger.default().artifacts_of_kind(KIND, conn_id=connection_id, limit=1000):
        key = str(row.get("natural_key") or "")
        if key.startswith("cockpit:person:") or not _mine(row) or row["payload"].get("retired"):
            continue
        out.append({"canvas_id": row.get("canvas_id") or key[len("cockpit:"):],
                    "title": title_of(row["payload"].get("spec")), **_entry(row, with_spec=False)})
    return out


def retire_canvas(canvas_id: str, *, approved_by: str, note: str) -> Kept:
    """Retire a canvas's dashboard — the last version it will have under the canvas."""
    prior = _latest_row(canvas_key(canvas_id))
    if prior is None:
        return Kept(REFUSED, sentences=("This canvas has no dashboard.",))
    before = prior["payload"]
    if before.get("retired"):
        return Kept(UNCHANGED, version=prior.get("version"), artifact_id=prior.get("id") or "")
    return _write(canvas_key(canvas_id), prior.get("conn_id"), _retired_payload(before, approved_by, note),
                  prior, "the dashboard moved", canvas_id=canvas_id)
