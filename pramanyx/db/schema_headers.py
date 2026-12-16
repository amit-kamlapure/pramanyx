"""Shared TABLE header grammar for discovery, policy filters and model context."""
import re

# A name ends at the row count or inline column list, never at its first space.
# Keep the name as the only capture for callers using findall across a schema.
_NAME = r"([^\r\n]+?)"
_ROWS = r"\(([\d,?]*)[ \t]*rows?\)"
TABLE_HEADER = re.compile(
    r"^TABLE:[ \t]+" + _NAME + r"(?=[ \t]*(?:\(row count withheld for |\([\d,?]*[ \t]*rows?\)|\[|$))", re.M
)
COUNTED_TABLE = re.compile(r"^TABLE:[ \t]+" + _NAME + r"[ \t]*" + _ROWS)
