"""Fixed numeric instructions only. Invoked with isolated Python, no site or inherited environment."""
import json
import sys
from decimal import Decimal, localcontext


def evaluate(task):
    with localcontext() as ctx:
        ctx.prec = 160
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
