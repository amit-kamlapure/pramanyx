"""Point-in-time checks for a private CSV cohort. No fitting or storage here."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

HEADER = "id,entity,linked,segment,split,predict,known,label_at,label,current,signal"
SPLITS = ("train", "tune", "test")


class Cohort(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    csv_text: str = Field(min_length=1, max_length=500_000)
    as_of: date
    max_age: int = Field(ge=0, le=3650)


class Trial(Cohort):
    purpose: str = Field(min_length=1, max_length=240)
    authorized: Literal[True]
    metric: Literal["recall", "precision"]
    capacity: int = Field(ge=1, le=5000)
    false_cost: float = Field(ge=0, le=1e9)
    min_gain: float = Field(ge=0, le=1)
    max_cost: float = Field(ge=0, le=1e12)
    max_ms: float = Field(gt=0, le=1e6)
    min_segment: float = Field(ge=0, le=1)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def inspect(body: Cohort):
    errors, excluded = [], []
    parts = {s: [] for s in SPLITS}
    report = dict(errors=errors, excluded=excluded, windows=[], revision=fingerprint(body.csv_text))
    try:
        reader = csv.reader(io.StringIO(body.csv_text.strip().lstrip("\ufeff")), strict=True)
        keys = [k.strip() for k in next(reader)]
        if (len(keys) != len(set(keys)) or not set(HEADER.split(",")) <= set(keys)
                or len(keys) > 32 or any(not k or len(k) > 48 for k in keys)):
            raise ValueError
        rows = []
        for cells in reader:
            if not cells:
                continue
            if len(cells) != len(keys) or any(len(c) > 128 for c in cells) or len(rows) >= 5000:
                raise ValueError
            rows.append(dict(zip(keys, (c.strip() for c in cells))))
    except (StopIteration, csv.Error, ValueError):
        errors.append(f"Use {HEADER} with up to 5,000 rows, 32 unique columns and 128 characters per value.")
        return report, parts

    if body.as_of > datetime.now(timezone.utc).date():
        errors.append("The evidence cutoff is in the future.")
    extra = [k for k in keys if k not in HEADER.split(",") and not k.endswith("_at")]
    features = ["current", "signal", *extra]
    report["features"] = features
    for k in set(keys) - set(HEADER.split(",")):
        if k.endswith("_at") and k[:-3] not in extra:
            errors.append(f"{k} has no matching feature.")
    for k in features:
        # Catch both literal copies and recodings (including inverted binary flags).
        observed = [set(), set()]
        for r in rows:
            if r["label"] in ("0", "1"):
                try:
                    value = Decimal(r[k])
                    observed[int(r["label"])].add(value if value.is_finite() else r[k])
                except InvalidOperation:
                    observed[int(r["label"])].add(r[k])
        if all(len(v) == 1 for v in observed) and observed[0] != observed[1]:
            errors.append(f"Label proxy in {k}: perfectly encodes the outcome.")
    parents = {}

    def root(key):
        while parents.setdefault(key, key) != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    seen, copies = {}, {}
    valid = []
    for line, r in enumerate(rows, 2):
        name = f"Row {line} ({r['split']}, {r['id']})"
        if r["linked"]:
            a, b = root(r["entity"]), root(r["linked"])
            parents[max(a, b)] = min(a, b)
        row_contents = tuple(r[k] for k in keys if k not in ("id", "split"))
        prior = seen.get(r["id"]) or copies.get(row_contents)
        if prior:
            errors.append(f"{name} duplicates {prior}.")
        seen[r["id"]] = copies[row_contents] = name
        if not all(r[k] for k in ("id", "entity", "segment")) or r["split"] not in parts:
            errors.append(f"{name} needs id, entity, segment and train, tune or test.")
            continue
        try:
            predict = date.fromisoformat(r["predict"])
            end = date.fromisoformat(r["label_at"])
        except ValueError:
            errors.append(f"{name} needs predict and label_at dates.")
            continue
        if end <= predict or predict > body.as_of:
            errors.append(f"{name} has an invalid prediction or outcome window.")
        values = []
        for k in features:
            when = "known" if k in ("current", "signal") else f"{k}_at"
            try:
                age = (predict - date.fromisoformat(r.get(when, ""))).days
                if age < 0:
                    errors.append(f"{name} uses future field {k} ({when}).")
                if age > body.max_age:
                    errors.append(f"{name} uses stale {k} ({age} days).")
            except ValueError:
                errors.append(f"{name} needs a date in {when} for {k}.")
            try:
                value = float(r[k])
                if not math.isfinite(value) or abs(value) > 1e12:
                    raise ValueError
                values.append(value)
            except ValueError:
                errors.append(f"{name} needs a finite number within ±1 trillion in {k}.")
        valid.append((predict, r["id"], end, line, r, values))

    starts = {s: min((p for p, _, _, _, r, _ in valid if r["split"] == s), default=body.as_of)
              for s in SPLITS}
    cutoffs = dict(train=starts["tune"], tune=starts["test"], test=body.as_of)
    assigned = {}
    for predict, key, end, line, r, values in sorted(valid, key=lambda t: t[:4]):
        s, group = r["split"], root(r["entity"])
        cutoff = cutoffs[s]
        if s != "test" and predict >= cutoff:
            errors.append(f"Row {line} overlaps the next prediction window.")
        if end > cutoff or (s != "test" and end == cutoff):
            excluded.append(f"{key} · {s} label incomplete at {cutoff} (due {end}).")
            continue
        if r["label"] not in ("0", "1"):
            errors.append(f"Row {line} ({key}) missing or invalid label. Use 0 or 1.")
            continue
        if group in assigned:
            excluded.append(f"{key} · {r['entity']} linked to {group}, already in {assigned[group]}.")
            continue
        assigned[group] = s
        parts[s].append(dict(id=key, group=group, entity=r["entity"], segment=r["segment"],
                             predict=str(predict), week=predict.strftime("%G-W%V"),
                             label=int(r["label"]), x=values))
    segments = {r["segment"] for part in parts.values() for r in part}
    for s, part in parts.items():
        counts = Counter(r["segment"] for r in part)
        positives = sum(r["label"] for r in part)
        if min(positives, len(part)-positives) < 2:
            errors.append(f"{s} has rare or insufficient outcomes. Need at least two of each label.")
        for segment in sorted(segments):
            if counts[segment] < 2:
                errors.append(f"{s} underrepresents {segment} ({counts[segment]} customers, need two).")
        report["windows"].append(dict(split=s, start=str(starts[s]), cutoff=str(cutoffs[s]),
                                      groups=[r["group"] for r in part], positives=positives, segments=counts))
    report["error_count"] = len(errors)
    report["errors"] = errors[:80]
    return report, parts
