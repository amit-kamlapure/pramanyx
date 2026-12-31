"""Shared checks for category flows, independent of currency and entity names."""
import re
from decimal import Decimal, InvalidOperation


def balanced_counts(columns, rows):
    """Every moved record must leave once and arrive once, including zero-value moves."""
    if len(columns) not in (18, 26) or not rows or len(rows) < 2:
        return False
    match = re.fullmatch(r"eligible_([a-z_]+)_count", columns[9])
    if not match:
        return False
    entity = match[1]
    if (list(columns[6:9]) != [f"{kind}_{entity}_count" for kind in ("incoming", "outgoing", "net")]
            or columns[10] != f"moved_{entity}_count"
            or any(len(row) != len(columns) for row in rows) or rows[-1][0] != "Total"):
        return False
    try:
        counts = [tuple(Decimal(str(x)) for x in row[6:9]) for row in rows]
        eligible, moved = (Decimal(str(x)) for x in rows[-1][9:11])
        if any(not x.is_finite() or abs(x) >= 10**20 or x != x.to_integral_value()
               for x in (eligible, moved, *(v for row in counts for v in row))):
            return False
        return (0 <= moved <= eligible and counts[-1] == (moved, moved, 0)
                and all(a >= 0 and b >= 0 and a+b <= moved and a-b == net for a, b, net in counts[:-1])
                and tuple(map(sum, zip(*counts[:-1]))) == counts[-1])
    except (InvalidOperation, ValueError):
        return False
