"""Render one complete synthetic C8 retail comparison beside its source files."""

import argparse
import base64
import csv
import json
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import escape
from pathlib import Path

SCENARIOS = ("incumbent", "parallel", "replacement")
BASES = {
    "cash": "Cash",
    "committed": "Committed spend",
    "allocated": "Allocated shared costs",
    "labor": "Labor",
    "one_time": "One-time cost",
}


def money(cents):
    amount = (Decimal(cents) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{'-' if amount.is_signed() else ''}${abs(amount):,.2f}"


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def read_trial(bundle):
    rules = json.loads((bundle / "rules.json").read_text(encoding="utf-8"))
    tasks = rules["tasks"]
    if not (
        rules["synthetic"] is True
        and rules["currency"] == "USD"
        and rules["scenarios"] == list(SCENARIOS)
        and type(rules["months"]) is int
        and rules["months"] > 0
        and type(rules["fee_cents"]) is int
        and rules["fee_cents"] >= 0
        and isinstance(tasks, list)
        and tasks
        and all(isinstance(t, str) and t.strip() and t != "*" for t in tasks)
        and len(set(tasks)) == len(tasks)
    ):
        raise ValueError

    scores = json.loads((bundle / "results.json").read_text(encoding="utf-8"))[
        "scenarios"
    ]
    attempts = {(s, t): {} for s in SCENARIOS for t in tasks}
    for row in records(bundle / "attempts.csv"):
        group = attempts[row["scenario"], row["task"]]
        number = int(row["attempt"])
        flags = (int(row["accepted"]), int(row["correct"]))
        if number in group or int(row["unauthorized"]) or not set(flags) <= {0, 1}:
            raise ValueError
        group[number] = (all(flags), int(row["minutes"]))

    for scenario in SCENARIOS:
        count = elapsed = 0
        for task in tasks:
            group = attempts[scenario, task]
            if sum(ok for ok, _ in group.values()) != 1:
                raise ValueError
            count += len(group)
            elapsed += sum(minutes for _, minutes in group.values())
        score = scores[scenario]
        if (
            score["accepted"] != len(tasks)
            or score["failed"] != count - len(tasks)
            or score["minutes"] != elapsed
            or score["outcome_cents"] is None
        ):
            raise ValueError

    totals = {s: Counter() for s in SCENARIOS}
    categories = defaultdict(Counter)
    for row in records(bundle / "costs.csv"):
        scenario, task, number = row["scenario"], row["task"], int(row["attempt"])
        basis, category, cents = row["basis"], row["category"], int(row["cents"])
        if basis not in BASES or not category:
            raise ValueError
        if task == "*":
            if number != 0:
                raise ValueError
        elif number not in attempts[scenario, task]:
            raise ValueError
        totals[scenario][basis] += cents
        categories[basis, category][scenario] += cents
    if any(not amounts for amounts in totals.values()):
        raise ValueError
    return rules, scores, attempts, totals, categories


def comparison(label, rows):
    headings = "".join(f'<th scope="col">{s.title()}</th>' for s in SCENARIOS)
    return f"""
    <div class="scroll" tabindex="0" role="region" aria-label="{label}">
    <table aria-label="{label}"><thead><tr><th scope="col">{label}</th>{headings}</tr></thead>
    <tbody>{"".join(rows)}</tbody></table></div>"""


def line(label, value):
    cells = "".join(f"<td>{value(s)}</td>" for s in SCENARIOS)
    return f'<tr><th scope="row">{escape(label)}</th>{cells}</tr>'


def history(group):
    items = []
    for number, (ok, minutes) in sorted(group.items()):
        result = "Accepted" if ok else '<strong class="loss">Failed</strong>'
        items.append(f"<li>#{number} · {result} · {minutes} min</li>")
    return "<ul>" + "".join(items) + "</ul>"


def scenario_card(name, score, before_fee):
    monthly = money(score["monthly_cents"])
    outcome = money(score["outcome_cents"])
    if name == "incumbent":
        primary = f"""<span>Monthly cost</span><strong>{monthly}</strong>
        <p>Current process</p>"""
        detail = f"<dt>Accepted outcomes</dt><dd>{int(score['accepted'])}</dd>"
    else:
        net = Decimal(score["net_cents"])
        verdict = (
            "Fails cost case"
            if net < 0
            else "Break-even"
            if net == 0
            else "Passes cost case"
        )
        primary = f"""<span>Monthly net</span>
        <strong id="{name}-net">{money(net)}</strong>
        <p id="{name}-status" class="{"loss" if net < 0 else ""}">{verdict}</p>"""
        detail = f"""<dt>Monthly cost</dt><dd id="{name}-monthly">{monthly}</dd>
        <dt>Cash after fee</dt><dd id="{name}-cash" data-cash="{int(Decimal(score["avoidable_cash_cents"]))}">{money(score["cash_after_fee_cents"])}</dd>
        <dt>Recurring net</dt><dd id="{name}-recurring" data-net="{int(Decimal(score["recurring_net_cents"])) + score["fee_cents"]}">{money(score["recurring_net_cents"])}</dd>"""
    return f"""
    <article id="{name}" data-base="{before_fee}" data-count="{int(score["accepted"])}">
      <h3>{name.title()}</h3>{primary}
      <dl>{detail}
      <dt>Cost per outcome</dt><dd id="{name}-outcome">{outcome}</dd></dl>
    </article>"""


def render(bundle, pin):
    import runpy

    score = runpy.run_path(str(Path(__file__).with_name("value_trial.py")))["score"]
    if score(bundle, pin) != json.loads((bundle / "results.json").read_text()):
        raise ValueError("Scores or inputs changed")
    rules, scores, attempts, totals, categories = read_trial(bundle)
    months, fee = rules["months"], rules["fee_cents"]

    def download(filename):
        encoded = base64.b64encode((bundle / filename).read_bytes()).decode("ascii")
        return f'download="{filename}" href="data:application/octet-stream;base64,{encoded}"'

    def recurring(s):
        return totals[s].total() - totals[s]["one_time"]

    # Carry the whole allocation period in integer cents until display.
    cards = "".join(
        scenario_card(s, scores[s], recurring(s) * months + totals[s]["one_time"])
        for s in SCENARIOS
    )

    def change(s, field):
        return "—" if s == "incumbent" else money(scores[s][field])

    measures = [
        line("Break-even fee / headroom", lambda s: change(s, "headroom_cents")),
        line("Avoidable cash before fee", lambda s: change(s, "avoidable_cash_cents")),
        line(
            "Task minutes saved",
            lambda s: "—" if s == "incumbent" else int(scores[s]["time_saved_minutes"]),
        ),
        line("Support minutes", lambda s: int(rules["support_minutes"][s])),
        line("Failed work cost", lambda s: money(scores[s]["failed_attempt_cents"])),
        line("Task minutes including retries", lambda s: int(scores[s]["minutes"])),
        line("Correct and accepted", lambda s: int(scores[s]["accepted"])),
        line("Failed attempts", lambda s: int(scores[s]["failed"])),
    ]
    basis_rows = [
        line(label, lambda s: money(totals[s][basis]))
        for basis, label in BASES.items()
        if basis != "one_time"
    ]
    unallocated = categories["allocated", "unallocated"]
    basis_rows.insert(
        3, line("Of shared costs, unallocated", lambda s: money(unallocated[s]))
    )
    basis_rows.extend(
        [
            line("Recurring cost before fee", lambda s: money(recurring(s))),
            line("One-time total", lambda s: money(totals[s]["one_time"])),
            line(
                "One-time share per month",
                lambda s: money(Decimal(totals[s]["one_time"]) / months),
            ),
        ]
    )
    detail = [
        line(f"{BASES[basis]} · {category}", lambda s: money(values[s]))
        for (basis, category), values in sorted(categories.items())
    ]
    matched = [
        line(task, lambda s: history(attempts[s, task])) for task in rules["tasks"]
    ]
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Retail cost comparison · Pramanyx</title>
<style>{STYLE}</style></head>
<body><main>
<header><b>Pramanyx</b><span>C8 &nbsp; / &nbsp; Synthetic retail benchmark</span></header>
<h1>Retail cost comparison <span>No customer savings proof</span></h1>
<p>This study uses invented prices and work logs.
It grants no authorization for deployment or replacement.</p>
<p>{escape(rules["window"])}</p>
<section aria-labelledby="pricing">
<div class="controls">
<div><h2 id="pricing">Monthly comparison</h2>
<p>Parallel adds Pramanyx to the existing stack. Replacement models an engine change.</p></div>
<div class="field"><label for="fee">Monthly platform fee (USD)</label>
<div class="entry"><span aria-hidden="true">$</span>
<input id="fee" type="number" inputmode="decimal" required min="0" step="0.01"
 value="{fee // 100}.{fee % 100:02d}" aria-describedby="hint error" disabled>
<button id="reset" type="button" disabled>Reset</button></div></div>
</div>
<p id="error" role="alert" class="loss"></p>
<noscript>The comparison uses the original fee. Enable JavaScript to adjust it.</noscript>
<div class="cards" aria-live="polite" aria-atomic="true">{cards}</div>
<p id="hint">The fee applies to both alternatives. Monthly net equals incumbent cost minus
the alternative’s monthly cost. A negative net fails the cost case. Cash after fee shows the change in avoidable monthly spending. Recurring net also values staff time and accounts for shared costs and commitments. Monthly net includes setup and migration spread over {months} months.</p>
</section>
<section><h2>Break-even and workload</h2>
<p>Headroom is the monthly cost difference before the fee. Negative headroom means
the alternative costs more even at a zero fee. Avoidable cash compares only cash charges.</p>
{comparison("Monthly measure", measures)}
</section>
<section><h2>Cost breakdown</h2>
<p>Monthly cost includes recurring expenses, the one-time total spread over {months} months
and any platform fee. Committed spend remains payable. Unallocated overhead is included once
in shared costs. All figures use USD and round to the nearest cent for display.</p>
{comparison("Cost basis", basis_rows)}
<details><summary>View costs by category</summary>
<p>One-time entries show the full amount. Other entries show monthly charges.</p>
{comparison("Basis and category", detail)}</details>
</section>
<section><h2>Matched attempts</h2>
<p>Each task has one correct, accepted outcome per scenario. An attempt fails if it is
incorrect or lacks acceptance. All attempts contribute time and expense. Cost per outcome
divides total monthly cost by the number of correct, accepted outcomes.</p>
{comparison("Retail task", matched)}
</section>
<footer><h2>Reproduce the comparison</h2>
<p>These files retain the original fee of {money(fee)} per month. The original study files are embedded for offline review.</p>
<nav aria-label="Download source files">
<a {download("rules.json")}>Rules · JSON ↓</a>
<a {download("attempts.csv")}>Attempts · CSV ↓</a>
<a {download("costs.csv")}>Costs · CSV ↓</a>
<a {download("results.json")}>Results · JSON ↓</a>
</nav></footer>
</main><script data-months="{months}">{SCRIPT}</script></body></html>
"""


SCRIPT = r"""
"use strict"
const byId = id => document.getElementById(id)
const months = BigInt(document.currentScript.dataset.months)
const baseline = BigInt(byId("incumbent").dataset.base)
const fee = byId("fee")

function dollars(total, divisor) {
  const absolute = total < 0n ? -total : total
  const cents = (absolute * 2n + divisor) / (2n * divisor)
  return (total < 0n ? "-$" : "$") + (cents / 100n).toLocaleString("en-US")
    + "." + String(cents % 100n).padStart(2, "0")
}

function update() {
  const valid = fee.validity.valid && /^(?:\d+\.?\d{0,2}|\.\d{1,2})$/.test(fee.value)
  fee.setAttribute("aria-invalid", String(!valid))
  byId("error").textContent = valid ? "" : "Enter a nonnegative fee with up to two decimal places."
  const [whole, fraction = ""] = fee.value.split(".")
  const cents = valid ? BigInt(whole || "0") * 100n + BigInt(fraction.padEnd(2, "0")) : 0n
  for (const name of ["parallel", "replacement"]) {
    const data = byId(name).dataset
    const total = BigInt(data.base) + cents * months
    const net = baseline - total
    const status = byId(name + "-status")
    byId(name + "-monthly").textContent = valid ? dollars(total, months) : "—"
    byId(name + "-outcome").textContent = valid ? dollars(total, months * BigInt(data.count)) : "—"
    byId(name + "-net").textContent = valid ? dollars(net, months) : "—"
    const cash = byId(name + "-cash")
    const recurring = byId(name + "-recurring")
    cash.textContent = valid ? dollars(BigInt(cash.dataset.cash) - cents, 1n) : "—"
    recurring.textContent = valid ? dollars(BigInt(recurring.dataset.net) - cents, 1n) : "—"
    status.classList.toggle("loss", valid && net < 0n)
    status.textContent = !valid ? "Fee required" : net < 0n ? "Fails cost case"
      : net === 0n ? "Break-even" : "Passes cost case"
  }
}

fee.disabled = byId("reset").disabled = false
fee.addEventListener("input", update)
byId("reset").addEventListener("click", () => {
  fee.value = fee.defaultValue
  update()
  fee.focus()
})
update()
"""

STYLE = """
:root{color-scheme:dark;--ink:#f0f6fa;--soft:#afc1ce;--edge:#2b3d4b;--cyan:#7ddfe8;--panel:#121e28}
*{box-sizing:border-box}
body{margin:0;background:#0b121a;color:var(--soft);font:15px/1.55 Inter,system-ui,sans-serif;
font-variant-numeric:tabular-nums}
main{width:min(1120px,92%);margin:auto;padding:26px 0 64px}
header,.controls,nav,.entry{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header,.controls{justify-content:space-between}
header{padding-bottom:18px;border-bottom:1px solid var(--edge)}
header b{font-size:20px;letter-spacing:-.04em;border-left:4px solid var(--cyan);padding-left:10px}
header span,h3{font-size:12px;text-transform:uppercase;letter-spacing:.12em;font-weight:650}
h1,h2,b,strong,dd,th,summary{color:var(--ink)}
h1,h2{letter-spacing:-.035em;line-height:1.16;margin:0}
h1{font-size:clamp(32px,5vw,54px);margin:36px 0 12px}
h1 span{display:block;font-size:18px;letter-spacing:normal;margin-top:16px;color:var(--cyan)}
h2{font-size:clamp(21px,3vw,26px)}
h3{color:var(--cyan);margin:0 0 22px}
p{margin:8px 0 16px;max-width:88ch}
section,footer{margin-top:40px}
.controls{align-items:end;margin-bottom:18px}
.controls p{max-width:58ch;margin-bottom:0}
.field{width:min(100%,290px)}
label{display:block;font-size:14px;font-weight:600;margin-bottom:6px;color:var(--ink)}
.entry{flex-wrap:nowrap}
input,button,a{font:inherit;color:var(--ink);border:1px solid #587080;
border-radius:7px;background:var(--panel);padding:9px 13px}
input{width:0;flex:1;min-width:0;font-size:17px;background:#080f16}
button,a,summary{cursor:pointer}
button:hover,a:hover{background:#213746}
:focus-visible{outline:3px solid var(--cyan);outline-offset:3px}
#error:empty{display:none}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
article,.scroll{background:var(--panel);border:1px solid var(--edge);border-radius:12px}
article{padding:clamp(16px,2vw,26px);overflow-wrap:anywhere}
article:first-child{background:#101922}
article:first-child h3{color:var(--soft)}
article strong{display:block;font-size:clamp(26px,3vw,38px);line-height:1.25;letter-spacing:-.04em}
article p{margin:5px 0;color:var(--ink);font-weight:550}
.loss{color:#ffb29c}
dl{display:grid;grid-template-columns:1fr auto;gap:7px;margin:20px 0 0;
padding-top:14px;border-top:1px solid var(--edge);font-size:14px}
dd{margin:0;text-align:right}
#hint{font-size:14px;margin-top:14px}
.scroll{overflow:auto}
table{border-spacing:0;width:100%;font-size:14px}
td,th{text-align:right;vertical-align:top;padding:11px 16px;min-width:9rem}
th:first-child{text-align:left;min-width:11rem;max-width:22rem;overflow-wrap:anywhere}
th{font-weight:550}
thead th{background:#1a2b38;color:#d2e2ec}
tbody tr+tr>*{border-top:1px solid var(--edge)}
tbody tr:hover{background:#192a36}
ul{list-style:none;padding:0;margin:0;white-space:nowrap}
li+li{margin-top:5px}
details{margin-top:14px}
summary,a{color:var(--cyan)}
summary{padding:8px 0}
footer{border-top:1px solid var(--edge);padding-top:28px}
a{text-underline-offset:4px}
@media(max-width:850px){
.cards{grid-template-columns:1fr}
h3{margin-bottom:12px}
dl{margin-top:12px}
td,th{padding:10px}
th:first-child{position:sticky;left:0;background:var(--panel);min-width:7rem;max-width:32vw;
box-shadow:1px 0 var(--edge)}
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--pin", required=True)
    args = parser.parse_args()
    bundle = args.bundle
    try:
        page = render(bundle, args.pin)
        (bundle / "index.html").write_text(page, encoding="utf-8")
    except (ValueError, KeyError, TypeError, InvalidOperation, csv.Error, OSError):
        parser.error(
            "A complete synthetic retail bundle in a writable directory is required."
        )


if __name__ == "__main__":
    main()
