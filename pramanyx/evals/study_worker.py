"""One fixed local trial. Run with isolated Python, no site packages or inherited app state."""
from __future__ import annotations

import json
import math
import os
import re
import socket
import sys
import time
from collections import Counter
from statistics import mean, pstdev


def words(text):
    return re.findall(r"\w+", text.casefold())


def examples(prompt):
    groups = [Counter(), Counter()]
    for line in prompt.strip().splitlines():
        label, _, text = line.partition("|")
        if label.strip() not in ("0", "1") or not words(text):
            raise ValueError("Use one labeled example per line, such as 1|late delivery.")
        groups[int(label)].update(words(text))
    if not all(groups):
        raise ValueError("Each prompt needs examples for both labels.")
    return groups


def text_trial(job):
    if job["method"] == "rule":
        terms = set(words(job["instruction"]))
        return [int(bool(terms.intersection(words(value)))) for value in job["inputs"]], {}
    # Compare two add-one smoothed unigram language models conditioned on the examples.
    groups = examples(job["instruction"])
    vocab = set(groups[0]) | set(groups[1])
    totals = [sum(g.values()) + len(vocab) + 1 for g in groups]
    scores = []
    for text in job["inputs"]:
        terms = words(text)
        logp = [sum(math.log((g[t]+1)/n) for t in terms) for g, n in zip(groups, totals)]
        scores.append(int(logp[1] > logp[0]))
    return scores, {"vocabulary": len(vocab)}


def numeric_trial(job):
    method, inputs = job["method"], job["inputs"]
    if method in ("current", "signal"):
        return [x[int(method == "signal")] for x in inputs], {}
    train, labels = job["train"], job["labels"]
    columns = list(zip(*train))
    center = [mean(c) for c in columns]
    scale = [max(1e-6, pstdev(c)) for c in columns]

    def normalize(row):
        return [max(-8, min(8, (v-m)/s)) for v, m, s in zip(row, center, scale)]

    def score(row):
        return sum(w*x for w, x in zip(weights, row))

    rows = [normalize(r) for r in train]
    if method == "centroid":
        weights = [mean(x for x, y in zip(col, labels) if y) - mean(x for x, y in zip(col, labels) if not y)
                   for col in zip(*rows)]
    else:
        weights = [0.0] * len(center)
        bias = 0.0
        for _ in range(40):
            errors = [y - 1/(1+math.exp(-max(-35, min(35, score(r)+bias)))) for r, y in zip(rows, labels)]
            bias += .2 * mean(errors)
            weights = [.99*w + .2*sum(e*x for e, x in zip(errors, col))/len(rows)
                       for w, col in zip(weights, zip(*rows))]
    return [score(normalize(r)) for r in inputs], dict(center=center, scale=scale, weights=weights,
                                                       intercept=bias if method == "logistic" else 0)


def restrict(event, args):
    if event in ("open", "import", "subprocess.Popen") or event.startswith(("socket.", "os.", "ctypes.")):
        raise PermissionError("Prediction worker has no file, process or network capability.")


def main():
    job = json.load(sys.stdin)
    pid = os.getpid()
    sys.addaudithook(restrict)
    # Probe actual denial in each child before allowing any computation. No application
    # credentials, store handles or service clients are passed into this interpreter.
    denied = []
    for name, probe in (("files", lambda: open(__file__, "rb")), ("network", socket.socket)):
        try:
            probe().close()
        except PermissionError:
            denied.append(name)
    if len(denied) != 2:
        raise PermissionError
    start = time.perf_counter_ns()
    scores, model = text_trial(job) if "instruction" in job else numeric_trial(job)
    ms = (time.perf_counter_ns()-start)/1e6
    print(json.dumps(dict(pid=pid, scores=scores, model=model, ms=ms, denied=denied), allow_nan=False))


if __name__ == "__main__":
    main()
