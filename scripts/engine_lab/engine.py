"""Isolated engine experiment. Only fixed queries against generated Parquet."""

from __future__ import annotations

import ctypes as ct
import json
import platform
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter_ns

import duckdb
import pyarrow as pa

HERE = Path(__file__).resolve().parent
OPTIONS = {
    "rows": [1000000, 100000, 2000000],
    "missing": ["Mixed", "Complete", "Scattered"],
    "floor": [0, 5000, 15000],
    "key": ["channel", "market"],
    "width": [2048, 512, 8192],
    "metric": ["Revenue", "Median"],
    "filter": ["C++", "DuckDB"],
}
LABELS = {
    "channel": ["Newsletter", "Push", "Search", "Social", "Direct", "Referral"],
    "market": ["Germany", "Austria", "Poland", "France"],
}
DEFAULT = {k: v[0] for k, v in OPTIONS.items()}
NAMES = ["Orders", "Gross", "Net", "Refunded", "Net ≥ €150"]
CHUNK = 65536
REPEATS = 5


def validate(config):
    if not isinstance(config, dict) or config.keys() != OPTIONS.keys():
        raise ValueError("Incomplete plan")
    for k, vals in OPTIONS.items():
        if type(config[k]) is not type(vals[0]) or config[k] not in vals:
            raise ValueError(f"Unsupported {k}")


def compile_kernel(directory):
    path = Path(directory) / (
        "aggregate.dylib" if sys.platform == "darwin" else "aggregate.so"
    )
    subprocess.run(
        [
            "c++",
            "-O3",
            "-std=c++17",
            "-shared",
            "-fPIC",
            str(HERE / "aggregate.cpp"),
            "-o",
            str(path),
        ],
        check=True,
    )
    kernel = ct.CDLL(str(path)).aggregate
    kernel.argtypes = [ct.c_void_p] * 4 + [ct.c_int] * 4 + [ct.c_void_p] * 2
    kernel.restype = ct.c_int
    return kernel


def fixture(db, path, rows, missing):
    # Mixed alternates 16k complete blocks with blocks containing missing refunds.
    condition = {
        "Complete": "false",
        "Mixed": "(i // 16384) % 2 = 1 AND i % 7 = 0",
        "Scattered": "i % 7 = 0",
    }[missing]
    db.execute(
        f"""
        COPY (WITH sales AS (
          SELECT i, (hash(i + 11) % 6)::INT AS channel, (hash(i + 17) % 4)::INT AS market,
                 (500 + hash(i) % 29501)::INT AS gross
          FROM range({rows}) t(i)
        )
        SELECT channel, market, gross,
               (CASE WHEN {condition} THEN NULL
                     WHEN i % 11 = 0 THEN gross
                     WHEN i % 5 = 0 THEN gross // 3 ELSE 0 END)::INT AS refund
        FROM sales) TO ? (FORMAT PARQUET, COMPRESSION SNAPPY)
    """,
        [str(path)],
    )


def queries(config):
    validate(config)
    key, floor = config["key"], config["floor"]
    net = "gross - coalesce(refund, 0)"
    metrics = (
        f"count(*) AS orders, sum(gross) AS gross_sales,\n"
        f"       sum({net}) AS net_sales,\n"
        f"       sum(coalesce(refund, 0) > 0) AS refunded,\n"
        f"       sum({net} >= 15000) AS high_value"
        if config["metric"] == "Revenue"
        else f"median({net}) AS median_net"
    )
    scan = f"SELECT {key}, gross, refund FROM orders"
    if config["filter"] == "DuckDB":
        scan += f" WHERE gross >= {floor}"
    return (
        f"SELECT {key}, {metrics}\nFROM orders\nWHERE gross >= {floor}\n"
        f"GROUP BY {key}\nORDER BY {key}",
        scan,
    )


def fused(batches, config, kernel):
    groups = len(LABELS[config["key"]])
    width = config["width"]
    totals = ((ct.c_int64 * 5) * groups)()
    trace = bytearray()
    routes = (ct.c_uint8 * (CHUNK // width))()
    seen = 0
    for batch in batches:
        n = batch.num_rows
        if not n:
            continue
        seen += n
        if seen > 2000000 or n > CHUNK or batch.num_columns != 3:
            raise ValueError("Unexpected batch size or shape")
        key, gross, refund = batch.columns
        if (
            any(a.type != pa.int32() or a.offset for a in batch.columns)
            or key.null_count
            or gross.null_count
        ):
            raise ValueError(
                "Kernel needs unsliced INT32 columns and non-null keys and gross"
            )
        bitmap = refund.buffers()[0]
        status = kernel(
            key.buffers()[1].address,
            gross.buffers()[1].address,
            refund.buffers()[1].address,
            bitmap.address if bitmap else None,
            n,
            width,
            config["floor"],
            groups,
            totals,
            routes,
        )
        if status:
            raise ValueError(f"Kernel rejected input ({status})")
        trace.extend(routes[: (n + width - 1) // width])
    return [(k, *t) for k, t in enumerate(totals) if t[0]], trace


def profile(db, sql):
    plan = json.loads(db.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql).fetchone()[1])
    ops = []

    def visit(node):
        for child in node["children"]:
            visit(child)
        if node.get("operator_type") not in (None, "EXPLAIN_ANALYZE"):
            ops.append(
                {
                    "name": node["operator_name"].strip(),
                    "rows": node["operator_cardinality"],
                    "ms": node["operator_timing"] * 1000,
                    "detail": {
                        k: v
                        for k, v in node["extra_info"].items()
                        if "filename" not in k.lower()
                    },
                }
            )

    visit(plan)
    return ops


def experiment(db, config, kernel):
    sql, scan = queries(config)
    native = config["metric"] == "Revenue"
    # The generated sales are strictly positive. The pushed predicate has
    # already removed rows below the floor before Arrow sees them.
    kernel_config = dict(config, floor=0) if config["filter"] == "DuckDB" else config
    times = {"sql": [], "cpp": []}
    results = {}
    trace = bytearray()
    for iteration in range(REPEATS + 1):
        order = ["sql", "cpp"] if native else ["sql"]
        if iteration % 2:
            order.reverse()
        for route in order:
            start = perf_counter_ns()
            if route == "sql":
                rows = db.sql(sql).fetchall()
            else:
                with db.sql(scan).to_arrow_reader(CHUNK) as stream:
                    rows, trace = fused(stream, kernel_config, kernel)
            elapsed = (perf_counter_ns() - start) / 1e6
            if iteration:
                times[route].append(elapsed)
            results[route] = rows
        if native and results["sql"] != results["cpp"]:
            raise ArithmeticError("Mismatched results. This plan failed verification.")
    return {
        "config": config,
        "sql": sql,
        "scan": scan if native else None,
        "samples": times,
        "median": {k: statistics.median(v) if v else None for k, v in times.items()},
        "rows": [[LABELS[config["key"]][k], *vals] for k, *vals in results["sql"]],
        "columns": NAMES if native else ["Median net"],
        "trace": "".join(str(i) for i in trace),
        "plan": profile(db, sql),
        "engine": duckdb.__version__,
        "arch": platform.machine(),
    }


class Lab:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pramanyx-engine-")
        self.kernel = compile_kernel(self.temp.name)
        self.db = duckdb.connect(config={"threads": 1, "memory_limit": "512MB"})

    def run(self, config):
        validate(config)
        path = Path(self.temp.name) / f"{config['rows']}-{config['missing']}.parquet"
        if not path.exists():
            fixture(self.db, path, config["rows"], config["missing"])
        self.db.read_parquet(str(path)).create_view("orders", replace=True)
        result = experiment(self.db, config, self.kernel)
        result["bytes"] = path.stat().st_size
        return result

    def close(self):
        self.db.close()
        self.temp.cleanup()
