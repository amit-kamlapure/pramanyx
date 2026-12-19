"""Offline evidence viewer. Preserve incomplete and interrupted runs as holds."""

from collections import Counter
from html import escape
import json
from pathlib import Path
from xml.etree import ElementTree as ET


def write(path, data):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(data, encoding="utf8")
    temp.replace(path)


def save(out: Path, run: dict):
    results = run["results"]
    counts = Counter(r["status"] for r in results)
    changed = run.get("build_changed", False)
    complete = (
        run["finished"]
        and not changed
        and run["selected"] == [r["code"] for r in results]
    )
    run["gate"] = (
        "eligible"
        if (
            complete
            and len(results) == 54
            and counts["pass"] == 54
            and all(r.get("sha256") for r in results)
        )
        else "hold"
    )
    rank = {"pass": 3, "partial": 2, "blocked": 1, "fail": 0}
    run["regressions"] = [
        r["code"] for r in results if rank[r["status"]] < rank.get(r.get("previous"), 0)
    ]
    run["regression_gate"] = (
        "stable"
        if (
            complete
            and not run["regressions"]
            and results
            and all(
                r.get("previous") in ("pass", "partial") and r.get("sha256")
                for r in results
            )
        )
        else "hold"
    )
    run["open"] = {
        tier: [
            r["code"]
            for r in results
            if r["priority"] == tier and r["status"] != "pass"
        ]
        for tier in ("P0", "P1", "P2")
    }
    write(out / "results.json", json.dumps(run, indent=2, ensure_ascii=False) + "\n")
    regression = run.get("mode") == "regression"

    def failed(row):
        if regression:
            return (
                row.get("status") not in ("pass", "partial")
                or row["code"] in run["regressions"]
            )
        return row.get("status") != "pass"

    suite = ET.Element(
        "testsuite",
        name="Retail year " + run["mode"],
        tests=str(len(run["selected"]) + int(changed)),
        failures=str(
            len(run["selected"])
            - len(results)
            + sum(map(failed, results))
            + int(changed)
        ),
    )
    if changed:
        case = ET.SubElement(
            suite, "testcase", name="Build stability", classname="integrity"
        )
        ET.SubElement(
            case, "failure", type="changed"
        ).text = "Source or suite changed during the run."
    lookup = {r["code"]: r for r in results}
    for code in run["selected"]:
        row = lookup.get(code, {})
        case = ET.SubElement(
            suite,
            "testcase",
            name=code,
            classname=row.get("module", "unrun"),
            time=str(row.get("seconds", 0)),
        )
        ET.SubElement(case, "system-out").text = (
            row.get("status", "unrun") + " · " + row.get("note", "")
        )
        if failed(row):
            ET.SubElement(
                case, "failure", type=row.get("status", "unrun")
            ).text = row.get("note", "No evidence")
    write(out / "junit.xml", ET.tostring(suite, encoding="unicode"))
    cards = []
    for r in results:
        before = r.get("previous")
        change = (
            f" · previously {escape(before)}"
            if before and before != r["status"]
            else ""
        )
        shot = (
            f'<a href="{r["image"]}"><img loading="lazy" src="{r["image"]}" alt="{r["code"]} screenshot"></a>'
            if "image" in r
            else "<small>No screenshot</small>"
        )
        signed = ""
        if r.get("signed_images"):
            from .lifecycle import EVIDENCE

            links = "".join(
                f'<a href="lifecycle/{key}.png">{escape(EVIDENCE[key])}</a>'
                for key in r["signed_images"]
            )
            signed = f'<nav aria-label="Signed evidence">{links}</nav>'
        for name in r.get("attachments", {}):
            title = name.removeprefix(r["code"] + "-").removesuffix(".png").capitalize()
            signed += f'<a href="{escape(name)}">{escape(title)}</a> '
        cards.append(f"""<article data-tier="{r["priority"]}" data-state="{r["status"]}" id="{r["code"]}"><div>
        <small>{r["code"]} · {r["priority"]} &nbsp; {escape(r["role"])} &nbsp; · &nbsp; {r["seconds"]} s</small>
        <b class="{r["status"]}">{r["status"]}{change}</b>
        <h3>{escape(r["event"])}</h3><p>{escape(r["note"])}</p>{signed}
        <details><summary>Task and acceptance criteria</summary><p>{escape(r["task"])}</p>
        <p>{escape(r["acceptance"])}</p></details></div>{shot}</article>""")
    stats = "".join(
        f"<span>{counts[k]} {k}</span>" for k in ("pass", "partial", "blocked", "fail")
    )
    risks = " · ".join(
        f"{tier} open {len(items)}" for tier, items in run["open"].items()
    )
    doc = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Pramanyx · Retail simulation</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;color:#152f40;background:#f4f7f9;font:15px/1.55 system-ui}}
main,header>div{{max-width:1100px;margin:auto;padding:24px}}header{{background:#112a3c;color:white}}
h1{{font-size:clamp(24px,4vw,38px);letter-spacing:-.03em;margin:8px 0}}h3,p{{margin:6px 0}}
header small,header a{{color:#9fe5d9}}nav{{display:flex;gap:12px;flex-wrap:wrap;align-items:center}}
span{{font-size:17px;border-left:2px solid #66bca9;padding-left:10px}}
article{{display:grid;grid-template-columns:1fr 250px;gap:20px;background:white;margin:14px 0;padding:20px;border:1px solid #dbe5ed;border-radius:12px;overflow-wrap:anywhere}}
article[hidden]{{display:none}}summary{{cursor:pointer;color:#1a607e}}small{{color:#516676}}b{{padding-left:12px;color:#985411}}
.pass{{color:#006947}}.fail,.blocked{{color:#b22a37}}img{{display:block;width:100%;max-height:175px;object-fit:contain;background:#101e28;border-radius:6px}}
select,input{{font:inherit;padding:7px;border-radius:6px;border:1px solid #adbecb;max-width:100%}}
@media(max-width:740px){{article{{grid-template-columns:1fr}}article img{{max-height:260px}}main{{padding:12px}}}}
</style><header><div><small>PRAMANYX &nbsp; / &nbsp; HARBOUR RETAIL &nbsp; / &nbsp; {run["started"][:10]}</small>
<h1>Year one · Release {run["gate"]}</h1>
{"<p>Source or suite changed during this run. Both gates are held.</p>" if changed else ""}
<nav>{stats}<span>{len(results)} / {len(run["selected"])} checkpoints</span></nav>
<p>{len(set(r["role"] for r in results))} simulated roles · One local operator · Training workspace replay</p>
<p>{risks}</p>
<p>Partial means the business task still has open criteria. Fail includes browser and selector errors.
Only a complete passing calendar is eligible. Production acceptance requires separate identity, model and infrastructure checks.</p>
<a href="results.json">Raw results</a> &nbsp; · &nbsp; <a href="junit.xml">CI report</a> &nbsp; · &nbsp; {run["mode"].capitalize()} run · Status regressions &nbsp; {", ".join(run["regressions"]) or "—"}
</div></header><main><nav><input aria-label="Find an event" placeholder="Week, person, event" type="search">
<select aria-label="Result"><option value="">All results</option><option>pass</option><option>partial</option><option>blocked</option><option>fail</option></select>
<select aria-label="Priority"><option value="">All priorities</option><option>P0</option><option>P1</option><option>P2</option></select>
<output aria-live="polite"></output></nav>{"".join(cards)}</main>
<script>
const query=document.querySelector('input'), filter=document.querySelector('select')
const tier=document.querySelector('[aria-label=Priority]')
function update(){{
let n=0
for(const card of document.querySelectorAll('article')){{
card.hidden=!!((tier.value&&card.dataset.tier!==tier.value)||(filter.value&&card.dataset.state!==filter.value)||!card.textContent.toLowerCase().includes(query.value.toLowerCase()))
if(!card.hidden)n++
}}
document.querySelector('output').textContent=n+' results'
}}
query.oninput=filter.onchange=tier.onchange=update
update()
</script></html>"""
    write(out / "index.html", doc)
