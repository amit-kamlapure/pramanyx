"""Assemble the UI evidence from local retail drills. Never upgrade a calendar result."""

import argparse
import csv
import hashlib
import json
import os
import shutil
from collections import Counter
from html import escape
from pathlib import Path

from year_one.analytics import EMBARGO_IMAGES
from year_one.identity import ROLES, slug
from year_one.rolling import snapshots
from year_one.lifecycle import CHECKS, EVIDENCE, verify_receipt


RECEIPTS = {"Northwind-receipt", "theLook-receipt"}
SUPPORT = {
    "D00": {"system", "rights", "empty"},
    "W02": {"northwind", "thelook", "rejection"},
    "W04": RECEIPTS | {"Northwind-book", "theLook-book"},
    "W09": {"rejection", "checkpoint"},
    "W13": RECEIPTS,
    "W20": {"eight", "unavailable"},
    "W21": {"published", "restated"},
    "W26": RECEIPTS | {"review", "bridge"},
    "W37": set(EMBARGO_IMAGES) | {"identity-owner", "identity-finance"},
    "W39": RECEIPTS | {"review"},
    "W42": {"peak"},
    "W51": RECEIPTS | {"review", "bridge"},
    "D365": RECEIPTS | {"review", "decision", "expired"},
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("calendar", "ledger", "identity", "out"):
        ap.add_argument("--" + name, type=Path, required=True)
    args = ap.parse_args()
    os.umask(0o077)
    out = args.out
    if Path(str(out) + ".zip").exists():
        ap.error("Choose a new output path")
    run = json.loads((args.calendar / "results.json").read_text())
    results = run["results"]
    codes = ["D00", *(f"W{i:02}" for i in range(1, 53)), "D365"]
    if (
        not run["finished"]
        or run["selected"] != codes
        or [r["code"] for r in results] != codes
    ):
        ap.error("A single complete calendar is required")
    integrity = "Start fingerprint only"
    if "end_build" in run:
        changed = run["end_build"] != run["build"]
        if changed != run.get("build_changed") or (
            changed and (run["gate"] != "hold" or run["regression_gate"] != "hold")
        ):
            ap.error("Build evidence disagrees with gate status")
        if changed:
            integrity = "Source or suite changed during this run"
        elif "unknown" in run["build"].values():
            integrity = "Source fingerprint incomplete"
        else:
            integrity = (
                "Local source and suite fingerprints matched at start and finish"
            )
    if run["gate"] == "eligible" and (
        not run.get("end_build")
        or not run.get("lifecycle")
        or any(row["status"] != "pass" for row in results)
    ):
        ap.error("Local acceptance requires 54 passes and signed lifecycle evidence")
    rows = json.loads((args.ledger / "weekly.json").read_text())
    if len(rows) != 52 or len({r["table"] for r in rows}) != 1:
        ap.error("Expected one table and all 52 ledger closes")
    if (args.identity / "permission-mismatch.png").exists():
        ap.error("Investigate the mismatched permissions first")
    files = []

    def include(folder, filename, checksum=None):
        path = getattr(args, folder) / filename
        if (
            not path.is_file()
            or path.is_symlink()
            or (checksum and digest(path) != checksum)
        ):
            raise ValueError("Missing or changed evidence " + str(path))
        files.append((path, folder + "/" + filename))

    for name in ("index.html", "results.json", "junit.xml"):
        include("calendar", name)
    for code, result in zip(codes, results, strict=True):
        if result.get("image") != code + ".png" or not result.get("sha256"):
            raise ValueError("Incomplete evidence " + code)
        include("calendar", code + ".png", result["sha256"])
        attachments = result.get("attachments", {})
        expected = {f"{code}-{key}.png" for key in SUPPORT.get(code, set())}
        allowed = expected.copy()
        if code == "W37":
            allowed.update(
                {
                    "W37-owner-failure.png",
                    "W37-reader-failure.png",
                    "W37-signin-failed.png",
                }
            )
        if not set(attachments).issubset(allowed) or (
            result["status"] == "pass" and set(attachments) != expected
        ):
            raise ValueError("Unexpected or incomplete attachments for " + code)
        for name, checksum in attachments.items():
            if not checksum:
                raise ValueError("Missing screenshot checksum for " + name)
            include("calendar", name, checksum)
    signed = ""
    if run.get("lifecycle"):
        receipt = verify_receipt(args.calendar / "lifecycle")
        if receipt != run["lifecycle"]:
            ap.error("Signed evidence does not match this calendar")
        include("calendar", "lifecycle/receipt.json")
        links = []
        for key, title in EVIDENCE.items():
            include("calendar", f"lifecycle/{key}.png", receipt["images"][key])
            links.append(f'<a href="calendar/lifecycle/{key}.png">{escape(title)}</a>')
        signed = (
            "<section><details><summary>Signed access and ownership changes</summary><nav>"
            + "".join(links)
            + "</nav></details></section>"
        )
    for row in results:
        week = int(row["code"][1:])
        if week in CHECKS and row["status"] == "pass":
            if not signed or row.get("signed_images") != list(CHECKS[week]):
                ap.error("Missing signed evidence for " + row["code"])
    include("ledger", "weekly.json")
    lines = []
    for week, (row, (data, controls)) in enumerate(
        zip(rows, snapshots(), strict=True), 1
    ):
        if (
            row["week"] != week
            or not row.get("sha256")
            or row["values"] != controls
            or hashlib.sha256(data.encode()).hexdigest() != row["input_sha256"]
        ):
            raise ValueError(f"Input or control mismatch in week {week}")
        include("ledger", f"W{week:02}.png", row["sha256"])
        _, imported, duplicates, late, refunds, net = controls
        lines.append(
            f'<tr><th><a href="ledger/W{week:02}.png">W{week:02}</a></th><td>{imported}</td><td>{duplicates}</td><td>{late}</td><td>{refunds / 100:,.2f}</td><td>{net / 100:,.2f}</td></tr>'
        )
    quarters = []
    for q in range(1, 5):
        include("ledger", f"Q{q}.png")
        quarters.append(
            f'<a href="ledger/Q{q}.png">Q{q} · {rows[q * 13 - 1]["values"][-1] / 100:,.2f}</a>'
        )
    for item in [
        "identity-directory",
        "identity-neighbor",
        "second-org",
        "intern-signout",
        "intern-search",
    ]:
        include("identity", item + ".png")
    roles = []
    for persona, grant in ROLES.items():
        name = slug(persona)
        include("identity", "identity-" + name + ".png")
        link = ""
        if name != "owner":
            include("identity", "permissions-" + name + ".png")
            link = f'<a href="identity/permissions-{name}.png">Profile</a>'
        roles.append(
            f'<tr><th><a href="identity/identity-{name}.png">{persona}</a></th><td>{grant}</td><td>{link}</td></tr>'
        )
    out.mkdir(parents=True, exist_ok=False)
    for path, target in files:
        (out / target).parent.mkdir(exist_ok=True)
        shutil.copyfile(path, out / target)
    counts = Counter(r["status"] for r in results)
    unresolved = [r for r in results if r["status"] != "pass"]
    with (out / "open.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        fields = [
            "priority",
            "code",
            "role",
            "event",
            "status",
            "task",
            "acceptance",
            "note",
        ]
        writer.writerow([*fields, "screenshot", "assigned to", "next review"])
        for r in sorted(
            unresolved,
            key=lambda entry: (entry["priority"], entry["status"] == "partial"),
        ):
            cells = [str(r[k]) for k in fields]
            # Keep error text inert when the CSV is opened in a spreadsheet.
            writer.writerow(
                [
                    *[
                        "'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v
                        for v in cells
                    ],
                    "calendar/" + r["code"] + ".png",
                    "",
                    "",
                ]
            )

    def progress(tier):
        cases = [r for r in results if r["priority"] == tier]
        closed = sum(
            r["status"] == "pass"
            and r.get("previous") in {"partial", "blocked", "fail"}
            for r in cases
        )
        outstanding = sum(r["status"] != "pass" for r in cases)
        detail = f" · {closed} resolved" if closed else ""
        return f"<div><strong>{tier}</strong>{detail} · {outstanding} open</div>"

    priorities = "".join(progress(tier) for tier in ("P0", "P1", "P2"))

    def event_link(row):
        return f'<a href="calendar/index.html#{row["code"]}">{row["code"]} · {escape(row["event"])}</a>'

    risk = "".join(
        f"<li>{event_link(r)} &nbsp; {escape(r['note'])}</li>"
        for r in results
        if r["status"] in ("blocked", "fail")
    )
    pending = []
    for tier in ("P0", "P1", "P2"):
        items = [r for r in unresolved if r["priority"] == tier]
        if not items:
            continue
        body = "".join(
            f"<li>{event_link(r)} · {escape(r['role'])}<br>{escape(r['acceptance'])}"
            f"<br><span>{escape(r['note'])}</span></li>"
            for r in items
        )
        pending.append(
            f"<details><summary>{tier} · {len(items)} open</summary><ul>{body}</ul></details>"
        )
    changes = [r for r in results if r.get("previous") and r["previous"] != r["status"]]
    comparison = ""
    if changes:
        links = "".join(
            f"<li>{event_link(r)} &nbsp; {escape(r['previous'])} → {escape(r['status'])}</li>"
            for r in changes
        )
        comparison = (
            f"<section><details><summary>{len(changes)} changes since baseline</summary><ul>"
            + links
            + "</ul></details></section>"
        )
    if comparison and any(r.get("previous") in {"blocked", "fail"} for r in results):
        comparison = comparison.replace(
            "<ul>",
            "<p>The prior calendar had blocked or failed scenarios. It can show changes but cannot qualify as a regression baseline.</p><ul>",
            1,
        )
    observations = "".join(
        f"<li>{event_link(r)}<br>{escape(r['note'])}</li>"
        for r in results
        if r["code"] in {"W34", "W35", "W40", "W42"} and r["status"] == "pass"
    )
    if observations:
        observations = (
            "<section><details><summary>Model, budget and performance observations</summary><ul>"
            + observations
            + "</ul></details></section>"
        )
    files_panel = ""
    if "W09-checkpoint.png" in run["results"][9].get("attachments", {}):
        files_panel = """<section><h2>Workspace imports</h2><nav>
        <a href="calendar/W09-rejection.png">Rejected file</a>
        <a href="calendar/W09-checkpoint.png">Checkpoint after correction and deletion</a>
        <a href="calendar/W09.png">theLook replay</a></nav></section>"""
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Harbour Retail · Evidence review</title><style>
body{{margin:auto;max-width:1020px;background:#f5f7fa;color:#172f42;font:16px/1.5 system-ui;padding:3vw}}
header,section{{background:white;border:1px solid #dbe4ee;border-radius:14px;margin-bottom:18px;padding:22px}}
header{{background:#122838;color:white}}header a{{color:#83ece5}}a{{color:#065e75;text-underline-offset:4px}}
small{{letter-spacing:2px}}h1,h2,p{{margin:6px 0 12px}}h1{{font-size:clamp(26px,4vw,42px)}}h2{{font-size:21px}}
ul{{padding-left:20px}}li{{margin:10px 0;overflow-wrap:anywhere}}span{{color:#506270;font-size:14px}}.delta{{display:inline-block;margin-left:4px;font-variant-numeric:tabular-nums}}nav{{display:flex;flex-wrap:wrap;gap:16px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:16px}}
table{{width:100%;border-collapse:collapse;font-size:14px;text-align:right;font-variant-numeric:tabular-nums}}
th,td{{padding:8px;border-bottom:1px solid #dde6eb}}th:first-child{{text-align:left}}
summary{{cursor:pointer;font-weight:600}}details{{overflow:auto}}nav+details{{margin-top:16px}}.grid>*{{min-width:0}}
</style><header><small>PRAMANYX &nbsp; / &nbsp; HARBOUR RETAIL</small>
<h1>Year one · Local acceptance {
        "passed" if run["gate"] == "eligible" else "on hold"
    }</h1>
<p>54 checkpoints · {counts["pass"]} passed · {counts["partial"]} partial · {
        counts["blocked"]
    } blocked · {counts["fail"]} failed</p>
<p style="font-size:14px;color:#d0dfe8">{integrity}</p>
<nav><a href="calendar/index.html">Review calendar</a><a href="open.csv">Open work (CSV)</a><a href="calendar/results.json">Results</a><a href="calendar/junit.xml">JUnit</a></nav>
</header>{comparison}<div class="grid"><section><h2>52 weekly closes</h2>
<p>Synthetic ledger · {imported} rows, {duplicates} duplicates and {
        late
    } late refunds. Net after refunds and reversals in currency units.</p>
<nav>{
        "".join(quarters)
    }</nav><details><summary>Weekly controls</summary><table><tr><th>Week</th><th>Rows</th><th>Copies</th><th>Late</th><th>Refunds</th><th>Net</th></tr>{
        "".join(lines)
    }</table></details></section>
<section><h2>15 signed personas</h2><p>Disposable local identities across two directories. The calendar used one local operator in separate browser contexts.</p>
<nav><a href="identity/intern-search.png">Intern search</a><a href="identity/intern-signout.png">Sign-out</a><a href="identity/second-org.png">Second directory</a></nav>
<details><summary>Role evidence</summary><table>{
        "".join(roles)
    }</table></details></section></div>
<section><h2>Scenario coverage</h2><div class="grid">{priorities}</div><ul>{risk}</ul>{
        "".join(pending)
    }</section>
{observations}{signed}{files_panel}<section><h2>Inside the workspace</h2><nav>
<a href="calendar/W10.png">Freight joins</a><a href="calendar/W32.png">Channel replay</a><a href="calendar/W33.png">Approval change</a><a href="calendar/W35.png">Budget stop</a>
{
        "".join(
            f'<a href="calendar/{filename}">{title}</a>'
            for filename, title in (
                ("W20-eight.png", "Eight replays"),
                ("W37-cached.png", "Access withdrawn"),
                ("W39-review.png", "Decision review"),
                ("W51-bridge.png", "Mobile margin bridge"),
                ("D365-expired.png", "Expired session"),
            )
            if any(filename in r.get("attachments", {}) for r in results)
        )
    }
<a href="calendar/W48.png">Recovery</a><a href="calendar/W49.png">Profile cleanup</a>
<a href="calendar/W52.png">Coworker</a><a href="calendar/D365.png">Decision history</a></nav></section><section><h2>Scope</h2><p>Local retail simulation with frozen samples, synthetic ledger entries, a loopback identity provider and browser-only channel and budget controls. Production traffic, paid model billing, external deliveries and cloud recovery require separate acceptance.</p></section></html>"""
    (out / "index.html").write_text(page, encoding="utf8")
    manifest = "".join(
        f"{digest(path)}  {path.relative_to(out)}\n"
        for path in sorted(out.rglob("*"))
        if path.is_file()
    )
    (out / "SHA256SUMS").write_text(manifest)
    shutil.make_archive(str(out), "zip", root_dir=out)
    print(out / "index.html", counts)


if __name__ == "__main__":
    main()
