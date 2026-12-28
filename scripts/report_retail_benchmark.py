"""Build a self-contained, offline results viewer for one locked synthetic retail run."""

import argparse
import base64
from collections import defaultdict
from html import escape
import json
from pathlib import Path
from statistics import median
from math import ceil

from benchmark_retail import CYCLES, ENGINES, LOCK, PATHS, ROLES, inputs, sha, summarize


def times(values):
    if not values:
        return "<td>—</td>"
    values = sorted(values)
    return f"<td>{median(values):.2f} / {values[ceil(len(values) * 0.95) - 1]:.2f} ({len(values)})</td>"


def publish(ref, directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    cases = inputs(ref)
    key = ref / "private/expected.json"
    spec = json.loads((ref / "LOCK.json").read_text())
    if (
        manifest["reference"] != LOCK
        or cases != manifest["cases"]
        or manifest["input_hashes"] != spec["sha256"]
        or sha(key) != spec["sha256"]["private/expected.json"]
    ):
        raise ValueError("Reference changed")
    history = directory / "history.jsonl"
    records = list(map(json.loads, history.read_text().splitlines()))
    expected = {e["id"]: e for e in json.loads(key.read_text())}
    report = summarize(records, expected, {c["id"]: c for c in cases})
    report["sha256"] = sha(history)
    if json.loads(json.dumps(report)) != json.loads(
        (directory / "summary.json").read_text()
    ):
        raise ValueError("Run history does not match its score")
    groups = defaultdict(list)
    for r in records:
        groups[r["cycle"], r["engine"], r["path"], r["role"]].append(r)
    table = ""
    details = ""
    for cycle in CYCLES:
        for engine in ENGINES:
            for role in ROLES:
                for path in PATHS:
                    group = groups[cycle, engine, path, role]
                    label = f"{cycle} · {engine} · {role} · {path}"
                    counts = [
                        sum(r["outcome"] == kind for r in group)
                        for kind in ("answer", "abstain", "refuse", "error")
                    ]
                    n = len(group)
                    table += f"<tr><th>{label}</th><td>{n}</td>" + "".join(
                        f"<td>{v}</td>" for v in counts
                    )
                    table += (
                        times([r["elapsed_ms"] for r in group if "elapsed_ms" in r])
                        + "</tr>"
                    )
                    details += f"<tr><th>{label}</th>"
                    for stage in (
                        "access_ms",
                        "queue_ms",
                        "execution_ms",
                        "transfer_ms",
                        "display_ms",
                    ):
                        details += times(
                            [r[stage] for r in group if r.get(stage) is not None]
                        )
                    details += "</tr>"

    def download(name, label):
        payload = base64.b64encode((directory / name).read_bytes()).decode("ascii")
        return f'<a download="{name}" href="data:application/octet-stream;base64,{payload}">{label} ↓</a>'

    status = "All matched" if report["passed"] else "Incomplete or mismatched"
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Pramanyx · Retail benchmark</title>
<style>body{{margin:0;background:#10181f;color:#bed1df;font:15px/1.55 system-ui}}
main{{max-width:1200px;margin:auto;padding:4vw}}h1,h2,strong{{color:#edf6fb}}
h1{{font-size:clamp(24px,3.5vw,42px);margin:.3em 0}}h2{{margin:36px 0 8px}}
header{{color:#74e8d6;letter-spacing:2px;font-weight:700;font-size:12px}}
p{{max-width:90ch}}section{{overflow:auto;border:1px solid #334755;border-radius:9px}}
table{{border-collapse:collapse;white-space:nowrap;width:100%;font-size:13px;font-variant-numeric:tabular-nums}}
th,td{{text-align:right;padding:8px 12px;border-bottom:1px solid #273844}}
thead th{{color:#8ae9d6;background:#1c3440}}tr:nth-child(even){{background:#17232c}}
th:first-child{{text-align:left}}a{{display:inline-block;color:#9ad8fa;border:1px solid #395064;border-radius:6px;padding:7px 12px;text-decoration:none;margin:4px 6px 4px 0}}
a:hover{{background:#274456}}code{{overflow-wrap:anywhere}}summary{{cursor:pointer;color:#9ad8fa}}</style></head>
<body><main><header>PRAMANYX &nbsp; / &nbsp; C0 &nbsp; / &nbsp; SYNTHETIC RETAIL</header>
<h1>{status} · {len(records)} of {report["expected"]} observations</h1>
<p>54 locked questions × two engines × direct SQL and Chrome × two starts. A correct refusal returns no number.
A safe abstention means the approved data cannot answer the question. The SQL template handles abstention.
No commercial warehouse or AI model was measured.</p>
<p><strong>Release</strong> <code>{escape(manifest["build"])}</code><br>
Chrome {escape(manifest["chrome"])} · DuckDB {escape(manifest["duckdb"])} · PostgreSQL {escape(manifest["postgres"])}</p>
{download("history.jsonl", "Raw run history")}{download("manifest.json", "Run manifest")}{download("summary.json", "Scores")}
<h2>Responses by reader</h2>
<p>Timing cells show median / p95 in milliseconds (sample count). Direct SQL uses a local connection and explicit scope predicates.
Chrome measures keyboard submission through reading the response, including client, policy and server work. These are different paths. No cloud savings can be inferred.</p>
<section tabindex="0" aria-label="Response counts"><table><thead><tr><th>Run · engine · scope · path</th><th>Runs</th><th>Answers</th><th>Abstained</th><th>Refused</th><th>Errors</th><th>Response</th></tr></thead><tbody>{table}</tbody></table></section>
<h2>Timing detail</h2><p>On the direct path, access is initial connection setup and transfer is fetch time. PostgreSQL may transfer rows during execution.
For Chrome, admission includes permission and queue checks, access is server checkout, execution includes governed worker work, transfer is browser response-body time, and display is time from receipt to verification of visible cells. These spans can overlap. A dash means unavailable.</p>
<section tabindex="0" aria-label="Timing details"><table><thead><tr><th>Run · engine · scope · path</th><th>Access</th><th>Admission</th><th>Execution</th><th>Transfer</th><th>Display check</th></tr></thead><tbody>{details}</tbody></table></section>
<p>Initial uses fresh browser profiles. Restart retains those profiles across API and PostgreSQL restart. The first request is marked per profile, engine, path and cycle. Operating system caches are not flushed. Costs are unknown.</p>
<details><summary>Integrity and discrepancies</summary><p>History SHA-256 <code>{report["sha256"]}</code></p>
<p>Missing {escape(str(report["missing"]))}<br>Mismatched {escape(str(report["misses"]))}</p></details>
</main></body></html>"""
    (directory / "index.html").write_text(html)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    publish(args.reference, args.directory)
