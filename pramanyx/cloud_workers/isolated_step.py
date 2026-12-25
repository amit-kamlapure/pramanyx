"""Fixed numeric instructions only. Invoked with isolated Python, no site or inherited environment."""
import json
import sys
from decimal import Decimal, localcontext


def evaluate(task):
    with localcontext() as ctx:
        ctx.prec = 160
        if task["op"] == "compare_methods":
            return {method: evaluate(dict(task, op="prefixes", method=method))
                    for method in ("last", "minimum", "maximum", "mean")}
        if task["op"] == "prefixes":
            # Replay the same reduction and comparison at every saved observation.
            values = task["values"]
            flags = []
            for n in range(1, len(values) + 1):
                value = evaluate(dict(op="summarize", method=task["method"], values=values[:n]))
                flags.append(evaluate(dict(op="compare", direction=task["direction"], limit=task["limit"], value=value)))
            return flags
        if task["op"] == "summarize":
            values = [Decimal(v) for v in task["values"]]
            return str({"last": values[-1], "minimum": min(values), "maximum": max(values),
                        "mean": sum(values) / len(values)}[task["method"]])
        if task["op"] == "compare":
            value, limit = Decimal(task["value"]), Decimal(task["limit"])
            return {"above": value > limit, "below": value < limit}[task["direction"]]
        raise ValueError("Unknown operation")


if __name__ == "__main__":
    print(json.dumps(evaluate(json.load(sys.stdin))))
