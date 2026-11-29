"""Build the Answer Pairs page from two kinds-eval runs, read over HTTP from a running API.

    python scripts/answer_pairs.py <theLook run> <LuxExperience run> <out.html> [commit] [verdicts.json] [recheck.json]

Every door's answer to each question beside the plain model's, with the table the app draws under each platform answer
(a figure is never repeated in the prose under it, so a text-only comparison would read the platform short). An
optional verdicts file — {"<connection>": {"<question index>": ["platform"|"plain"|"even", "why"]}} — is shown per
question and summed per connection. An optional re-check file (written by `scripts/recheck_losses.py`) shows each loss
asked again, live, after its fix. Reads only.
"""
from __future__ import annotations

import html
import json
import re
import sys
import urllib.request

API = "http://localhost:8000"
DOORS = [("web", "Ask panel"), ("coworker", "Coworker"), ("agent", "Agent door"), ("baseline", "Plain model")]
KIND = {"open": "Open", "why": "Why", "figure": "Figure", "breakdown": "Breakdown", "check": "Check",
        "definition": "Definition", "follow_up": "Follow-up"}
ENGINE = {"analyst": "analyst", "converse": "conversation", "quick core": "quick answer"}
VERDICT = {"platform": "Platform better", "plain": "Plain model better", "even": "Even"}
STEP = {"held": "held", "with_data": "moved with the data", "moved": "moved"}


def get(run: str) -> dict:
    return json.load(urllib.request.urlopen(f"{API}/evals/kinds/runs/{run}", timeout=60))


def md(text: str) -> str:
    t = html.escape(text or "")
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    paras = [p.strip() for p in re.split(r"\n\s*\n", t) if p.strip()]
    return "".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paras)


def table(a: dict) -> str:
    cols, rows = a.get("columns") or [], a.get("rows") or []
    if not cols or len(rows) < 2:
        return ""
    th = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols[:4])
    tr = "".join("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in list(r)[:4]) + "</tr>" for r in rows[:10])
    more = f'<div class="more">{len(rows) - 10} more rows</div>' if len(rows) > 10 else ""
    return f'<table class="gt"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table>{more}'


def cell(a: dict | None, door: str) -> str:
    if not a:
        return '<div class="cell empty">not asked at this door</div>'
    if a.get("skipped"):
        return f'<div class="cell empty">{html.escape(str(a.get("skipped")))}</div>'
    head, body, err = a.get("headline") or "", a.get("body") or "", a.get("error")
    if head and body.startswith(head):
        body = body[len(head):].strip()
    path = a.get("path") or {}
    pathline = "" if door == "baseline" or not path else (
        f'{html.escape(str(path.get("kind", "")))} · {html.escape(ENGINE.get(path.get("engine"), str(path.get("engine", ""))))}'
        f' · {html.escape(str(path.get("depth", "")))}')
    flags = (["no headline"] if a.get("headline_empty") else []) + (["error"] if err else [])
    caveats = "".join(f"<li>{html.escape(str(c))[:240]}</li>" for c in (a.get("caveats") or [])[:2])
    meta = f'{(a.get("duration_ms") or 0) / 1000:.0f}s' + (f"<br>{pathline}" if pathline else "")
    return ('<div class="cell">'
            + (f'<div class="flags">{" · ".join(flags)}</div>' if flags else "")
            + (f'<div class="h">{md(head)}</div>' if head else "")
            + (f'<div class="b">{md(body[:2400])}{"…" if len(body) > 2400 else ""}</div>' if body else "")
            + (table(a) if door != "baseline" else "")
            + (f'<div class="err">{html.escape(str(err))[:300]}</div>' if err else "")
            + (f'<ul class="cav">{caveats}</ul>' if caveats else "")
            + f'<div class="meta">{meta}</div></div>')


CONN_IDS = {"theLook": "8233e4fd", "LuxExperience": "dcc63d83"}


def over_time_block(name: str) -> str:
    """Each question's leading figure across the newest runs, at each door: held, or moved from what to what."""
    try:
        rows = json.load(urllib.request.urlopen(f"{API}/evals/kinds?connection_id={CONN_IDS[name]}", timeout=60)).get(
            "over_time") or []
    except Exception:  # noqa: BLE001 — the page stands without it
        return ""
    lines = []
    for r in rows:
        for door, d in (r.get("doors") or {}).items():
            if d.get("held") is None:
                continue
            vals = [f'{v["value"]:,.2f}'.rstrip("0").rstrip(".") for v in d["values"]]
            steps = d.get("steps") or []
            said = ("held" if all(s == "held" for s in steps) else "moved with the data" if d["held"] else "moved")
            lines.append(f'<tr><td>{html.escape(r["question"][:80])}</td><td>{door}</td>'
                         f'<td class="{"moved" if said == "moved" else "held"}">{said}</td>'
                         f'<td>{" → ".join(vals)}<div class="more">{" · ".join(STEP.get(s, s) for s in steps)}</div></td></tr>')
    if not lines:
        return ""
    return ('<h3>Asked again: did the figure hold?</h3><p class="lede">The quick questions only: an open or why answer '
            'opens on whichever figure its story starts on. A step held when the two answers say the same figure; moved '
            'with the data when the plain model\'s figure moved between the same runs too.</p><table class="gt"><thead><tr><th>Question</th><th>Door'
            '</th><th></th><th>Figures, run by run</th></tr></thead><tbody>' + "".join(lines) + "</tbody></table>")


def recheck_block(name: str, recheck: list) -> str:
    """The losses asked again, live, after their fixes: each door's headline as it now reads."""
    mine = [r for r in recheck if name.lower().startswith(str(r.get("label", "")).split(" ")[0].lower())]
    lines = []
    for r in mine:
        for a in r.get("answers") or []:
            lines.append(f'<tr><td>{html.escape(str(r.get("label", "")))}</td><td>{html.escape(str(r.get("door", "")))}</td>'
                         f'<td>{html.escape(str(a.get("question", ""))[:90])}</td><td>{html.escape(str(a.get("headline", "")))}'
                         f'{f"""<div class="more">{html.escape(str(r["note"]))}</div>""" if r.get("note") else ""}</td>'
                         f'<td>{a.get("seconds", "")} s</td></tr>')
    if not lines:
        return ""
    return ('<h3>Each loss asked again, live, after its fix</h3><table class="gt"><thead><tr><th>Loss</th><th>Door</th>'
            '<th>Question</th><th>Headline now</th><th>Took</th></tr></thead><tbody>' + "".join(lines) + "</tbody></table>")


def section(name: str, data: dict, verdicts: dict, recheck: list | None = None) -> str:
    rows, tally = [], {"platform": 0, "plain": 0, "even": 0}
    for i, q in enumerate(data.get("questions") or []):
        ans = dict(q.get("answers") or {})
        ans["baseline"] = q.get("baseline")
        cells = "".join(f'<div class="col"><div class="door">{label}</div>{cell(ans.get(d), d)}</div>' for d, label in DOORS)
        fu = q.get("follow_up") or {}
        follow = ""
        if isinstance(fu, dict) and (fu.get("answers") or fu.get("baseline")):
            fans = dict(fu.get("answers") or {})
            fans["baseline"] = fu.get("baseline")
            follow = (f'<div class="fq">Then: “{html.escape(str(fu.get("question", "")))}”</div><div class="grid">'
                      + "".join(f'<div class="col">{cell(fans.get(d), d)}</div>' for d, _ in DOORS) + "</div>")
        v = verdicts.get(str(i))
        verdict = ""
        if v:
            tally[v[0]] = tally.get(v[0], 0) + 1
            verdict = f'<p class="verdict v-{v[0]}"><b>{VERDICT[v[0]]}.</b> {html.escape(v[1])}</p>'
        rows.append(f'<article class="q"><div class="qh"><span class="kind">{KIND.get(q.get("kind"), q.get("kind"))}</span>'
                    f'<h3>{html.escape(q.get("question", ""))}</h3></div>{verdict}<div class="grid">{cells}</div>{follow}</article>')
    run = data.get("run") or {}
    score = (f'<p class="score">Judged: platform better {tally["platform"]}, plain model better {tally["plain"]}, '
             f'even {tally["even"]}.</p>') if verdicts else ""
    return (f'<section class="conn"><h2>{html.escape(name)}</h2><p class="lede">Run {html.escape(str(run.get("id", "")))}, '
            f'{html.escape(str(run.get("started_at", ""))[:16].replace("T", " "))} UTC. Every door asked the same question; '
            f'the plain model is the same model given only the schema and a read-only SQL tool.</p>{score}'
            f'{recheck_block(name, recheck or [])}{over_time_block(name)}'
            f'{"".join(rows)}</section>')


STYLE = """
:root{--bg:#f5f6f8;--fg:#16181c;--muted:#596070;--faint:#8a909c;--line:#d7dbe1;--accent:#2c64d8;--bad:#c03742;
--bad-soft:#f7dfe1;--ok:#1d7a4a;--sans:"IBM Plex Sans",ui-sans-serif,system-ui,sans-serif;--mono:"IBM Plex Mono",ui-monospace,monospace}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#111215;--fg:#e8e9ec;--muted:#a3a8b3;--faint:#717784;
--line:#2a2e35;--accent:#7aa7ff;--bad:#ef6b74;--bad-soft:#3d1a1e;--ok:#5fc48d;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#111215;--fg:#e8e9ec;--muted:#a3a8b3;--faint:#717784;--line:#2a2e35;--accent:#7aa7ff;
--bad:#ef6b74;--bad-soft:#3d1a1e;--ok:#5fc48d;color-scheme:dark}
*{box-sizing:border-box} body{background:var(--bg);color:var(--fg);font-family:var(--sans);font-size:14px;line-height:1.55;margin:0}
.wrap{padding:36px max(16px,env(safe-area-inset-right,0px)) 80px max(16px,env(safe-area-inset-left,0px))}
h1{font-size:30px;margin:0;font-weight:600} h2{font-size:22px;margin:0;font-weight:600} h3{font-size:16px;margin:0;font-weight:600}
.lede{color:var(--muted);max-width:90ch} .conn{padding-top:40px;display:grid;gap:18px;border-top:2px solid var(--fg);margin-top:32px}
.score{font-weight:600;margin:0}
.q{border-top:1px solid var(--line);padding-top:14px;display:grid;gap:10px} .qh{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.kind{font-family:var(--mono);font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--accent)}
.verdict{margin:0;font-size:13px} .v-platform b{color:var(--ok)} .v-plain b{color:var(--bad)} .v-even b{color:var(--muted)}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border-top:1px solid var(--line)}
@media (max-width:1000px){.grid{grid-template-columns:1fr 1fr}} @media (max-width:560px){.grid{grid-template-columns:1fr}}
.col{min-width:0;padding:10px 14px 10px 0;border-right:1px solid var(--line)} .col:last-child{border-right:0}
.door{font-family:var(--mono);font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-bottom:6px}
.cell .h{font-weight:600} .cell .h p,.cell .b p{margin:0 0 6px} .cell .meta{font-size:12px;color:var(--faint);margin-top:6px}
.cell .cav{margin:6px 0 0;padding-left:16px;font-size:12px;color:var(--muted)} .cell.empty{color:var(--faint)}
.flags{display:inline-block;font-size:11px;font-family:var(--mono);background:var(--bad-soft);color:var(--bad);padding:1px 6px;margin-bottom:6px}
.gt{border-collapse:collapse;font-size:12px;margin-top:6px;width:100%;font-variant-numeric:tabular-nums}
.gt th{text-align:left;color:var(--muted);font-weight:500;border-bottom:1px solid var(--line);padding:2px 6px 2px 0}
.gt td{border-bottom:1px solid var(--line);padding:2px 6px 2px 0;overflow-wrap:anywhere} .more{font-size:11px;color:var(--faint)}
.held{color:var(--ok)} .moved{color:var(--bad)}
.err{color:var(--bad);font-size:12px} .fq{color:var(--muted);font-size:13px;padding-top:4px}
"""


def main() -> None:
    look, lux, out = sys.argv[1], sys.argv[2], sys.argv[3]
    commit = sys.argv[4] if len(sys.argv) > 4 else ""
    verdicts = json.load(open(sys.argv[5])) if len(sys.argv) > 5 else {}
    recheck = json.load(open(sys.argv[6])) if len(sys.argv) > 6 else []
    data = {"theLook": get(look), "LuxExperience": get(lux)}
    page = (f'<title>Answer Pairs</title>\n<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600'
            f'&family=IBM+Plex+Mono:wght@400&display=swap">\n<style>{STYLE}</style>\n<div class="wrap"><h1>Answer Pairs</h1>'
            f'<p class="lede">The same questions asked at three of the platform\'s doors and of a plain model, live'
            f'{f", on commit {html.escape(commit)}" if commit else ""}. The doors: the Ask panel, the coworker\'s tool, and '
            f'an agent\'s door (Teams, HTTP, webhook). Under each platform answer is the table the app draws with it.</p>'
            + "".join(section(n, d, verdicts.get(n) or {}, recheck) for n, d in data.items()) + "</div>")
    open(out, "w").write(page)
    print("wrote", out, len(page))


if __name__ == "__main__":
    main()
