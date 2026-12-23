"""Permission checks and passage evidence for Discover. Nothing here survives a request."""
from __future__ import annotations

import re
from collections import defaultdict

from pramanyx.discover.items import TITLES, Found, Item, Scope
from pramanyx.kernel.errors import tolerate


def _securables(item: Item):
    from pramanyx.govern.retrieval_trim import tables_of_sql
    from pramanyx.metastore.models import artifact_securable, catalog_securable, schema_securable, table_securable

    conn = item.connection_id
    yield artifact_securable("automation" if item.kind == "schedule" else item.kind, item.id)
    if conn:
        yield catalog_securable(conn)
    refs = list(item.backing)
    if item.kind == "table":
        refs.append((conn, item.detail.get("schema") or "", item.name))
    elif item.kind == "trusted_query":
        refs.extend((conn, "", t) for t in item.tables)
    elif item.kind in ("metric", "saved_query"):
        sql = item.body if item.kind == "saved_query" else item.detail.get("formula")
        refs.extend((conn, "", t) for t in tables_of_sql(sql or ""))
    for source, schema, ref in refs:
        yield catalog_securable(source)
        parts = ref.split(".")
        if len(parts) > 1:
            schema = parts[-2]
        if schema:
            yield schema_securable(source, schema)
        if ref:
            yield table_securable(source, schema, parts[-1])
            yield table_securable(source, "", parts[-1])


def apply_clearances(scope: Scope, found: dict[str, Found]) -> None:
    """Apply the same gates to a name match as to a graph hit, before ranking, counting or citing.

    Read just the two gating keys in bulk. A truncated policy list must never be used to grant access.
    A bare SQL reference cannot distinguish schemas, so protect it if any matching table is restricted.
    """
    from pramanyx.govern.retrieval_trim import caller_clearances
    from pramanyx.govern.tag_store import list_tags
    from pramanyx.govern.tags import GATING_KEYS, evaluate
    from pramanyx.metastore.models import securable_table, table_securable

    held = caller_clearances()
    tags = defaultdict(list)
    for key in GATING_KEYS:
        limit = 5000
        rows = list_tags(key=key, limit=limit)
        while len(rows) == limit:
            limit *= 2
            rows = list_tags(key=key, limit=limit)
        for tag in rows:
            tags[tag.securable].append(tag)
    blocked = set()
    for ref, rules in tags.items():
        if not evaluate(ref, rules, held).allowed:
            blocked.add(ref.casefold())
            table = securable_table(ref)
            if table:
                blocked.add(table_securable(table[0], "", table[2]).casefold())
    for kind, group in found.items():
        kept = []
        restricted = 0
        for item in group.items:
            if any(c not in scope.connections for c, _, _ in item.backing):
                restricted += 1
            elif blocked and any(ref.casefold() in blocked for ref in _securables(item)):
                restricted += 1
            else:
                kept.append(item)
        if restricted:
            group.withheld += restricted
            group.said.append(f"{TITLES[kind]}: {restricted} withheld by scope or clearance.")
        group.items = kept


def excerpt(text: str, words: list[str]) -> str:
    """Quote a bounded, plain-text window around the first match, without rendering source markup."""
    text = " ".join(text.split())
    if len(text) <= 260:
        return text
    match = re.search(r"(?<![^\W_])(?:" + "|".join(map(re.escape, words)) + ")", text, re.I)
    start = max(0, min(len(text) - 260, match.start() - 72)) if match else 0
    end = start + 260
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def passages(items: list[Item], words: list[str], said: list[str]) -> dict[str, dict]:
    """Rank only passages of already-authorized documents. Never accept a title or link from an index hit."""
    from pramanyx.knowledge.indexer import DOCS_COLLECTION, WORDS_POOL, is_generated
    from pramanyx.semantic.lexical import bm25_scores
    from pramanyx.semantic.vector_store import scroll_points

    allowed = {i.id: i.updated_at for i in items if i.kind == "document" and not i.detail.get("page_id")
               and not is_generated(i.id)
               and (i.certification or {}).get("status") != "deprecated"}
    if not allowed or not words:
        return {}
    try:
        points = scroll_points(DOCS_COLLECTION, limit=WORDS_POOL, strict=True)
        if len(points) == WORDS_POOL:
            said.append("Document search reached its passage limit. Some matches may be missing.")
        pool = []
        for point in points:
            p = point.get("payload") or {}
            # Re-sync can leave old tail chunks, or write new text before the new audience is stored.
            doc = p.get("doc_id")
            if (doc in allowed and (p.get("uploaded_at") or "") == allowed[doc]
                    and not p.get("fqn") and p.get("text")):
                pool.append(p)
        if len({p["doc_id"] for p in pool}) < len(allowed):
            said.append("Some documents have no current passages in the search index. Their titles are still included.")
        scores = bm25_scores(" ".join(words), [p["text"].replace("_", " ") for p in pool])
        best = {}
        for p, score in sorted(zip(pool, scores), key=lambda pair: -pair[1]):
            if score <= 0 or p["doc_id"] in best:
                continue
            best[p["doc_id"]] = {"excerpt": excerpt(p["text"], words), "chunk_index": p.get("chunk_index")}
        return best
    except Exception as exc:  # noqa: BLE001 — a store failure leaves the authorized titles searchable
        tolerate(exc, "discover: document passages unavailable", counter="discover.passages")
        said.append("Document passages could not be searched. Titles are still included.")
        return {}
