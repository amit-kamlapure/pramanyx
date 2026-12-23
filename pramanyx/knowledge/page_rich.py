"""Rich page revisions. Derive searchable prose from visible text, never client metadata."""
from __future__ import annotations

import json
import re

_BLOCKS = {"paragraph", "heading", "blockquote", "codeBlock", "horizontalRule", "bulletList",
           "orderedList", "taskList", "table"}
_CHILDREN = {
    "doc": _BLOCKS, "blockquote": _BLOCKS, "orderedList": {"listItem"}, "bulletList": {"listItem"},
    "listItem": _BLOCKS, "taskList": {"taskItem"}, "taskItem": _BLOCKS, "codeBlock": {"text"},
    "table": {"tableRow"}, "tableRow": {"tableHeader", "tableCell"},
    "tableHeader": _BLOCKS - {"table"}, "tableCell": _BLOCKS - {"table"},
    "paragraph": {"text", "hardBreak", "pageCitation", "image"}, "heading": {"text", "hardBreak", "pageCitation", "image"},
}
_MARKS = {"bold", "italic", "code", "strike", "underline", "link", "highlight", "textStyle",
          "subscript", "superscript"}


def page_text(raw: str) -> str:
    """Bound the tree before accepting it. The index cannot disagree with the displayed document."""
    try:
        root = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid page document") from exc
    count = 0

    def visit(node, allowed, depth=0):
        nonlocal count
        count += 1
        if depth > 40 or count > 50000 or not isinstance(node, dict):
            raise ValueError("Invalid or too complex page")
        kind = node.get("type")
        if not isinstance(kind, str) or kind not in allowed:
            raise ValueError("Unsupported page element")
        if "text" in node and kind != "text":
            raise ValueError("Unexpected page text")
        attrs = node.get("attrs", {})
        children = node.get("content", [])
        marks = node.get("marks", [])
        if (not isinstance(attrs, dict) or not isinstance(children, list) or not isinstance(marks, list)
                or len(marks) > 16 or any(not isinstance(m, dict) or not isinstance(m.get("type"), str)
                                         or m["type"] not in _MARKS or not isinstance(m.get("attrs", {}), dict)
                                         for m in marks)):
            raise ValueError("Invalid page format")
        if kind in ("table", "tableRow", "tableHeader", "tableCell", "doc", "listItem", "taskItem",
                    "orderedList", "bulletList", "taskList", "blockquote") and not children:
            raise ValueError("Incomplete page block")
        if kind in ("tableHeader", "tableCell"):
            for key in ("colspan", "rowspan"):
                span = attrs.get(key, 1)
                if type(span) is not int or not 1 <= span <= 500:
                    raise ValueError("Invalid table dimensions")
            widths = attrs.get("colwidth")
            if widths is not None and (
                not isinstance(widths, list) or len(widths) != attrs.get("colspan", 1)
                or any(type(width) not in (int, float) or not 0 <= width <= 4096 for width in widths)
            ):
                raise ValueError("Invalid column widths")
        if kind == "pageCitation":
            if (set(attrs) != {"token"} or not isinstance(attrs["token"], str)
                    or not re.fullmatch("[0-9a-f]{32}", attrs["token"])):
                raise ValueError("Invalid citation")
        parts = [visit(c, _CHILDREN.get(kind, set()), depth+1) for c in children]
        if kind == "text":
            if not isinstance(node.get("text"), str) or not node["text"]:
                raise ValueError("Invalid page text")
            return node["text"]
        if kind == "hardBreak":
            return "\n"
        if kind in ("paragraph", "heading", "codeBlock"):
            return "".join(parts)
        return (" | " if kind == "tableRow" else "\n").join(parts)

    text = visit(root, {"doc"})
    if len(text) > 1_000_000:
        raise ValueError("Page text is too long")
    return text
