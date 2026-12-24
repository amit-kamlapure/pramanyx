"""Paired trials behind the Photon design study. Works entirely on temporary fixtures."""

import argparse
import ctypes as ct
import json
import platform
import random
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter_ns

import duckdb
import pyarrow

from engine import CHUNK, DEFAULT, HERE, Lab, fixture, fused, queries

ROUNDS = 30
WARMUPS = 3
SEED = 20261223


def generic_kernel(lab):
    # Use exactly the same reducer, including its key check and numeric semantics.
    # This control skips the per-vector bitmap scan and always tests validity per row.
    src = (HERE / "aggregate.cpp").read_text()
    if src.count("nullable && !") != 1:
        raise ValueError("Check the validity expression before repeating the study")
    src = src.replace("nullable && !", "nullable && valid && !")
    lo = src.index("        bool checked = false;")
    hi = src.index("        trace[start / width]", lo)
    src = src[:lo] + "        const bool checked = true;\n" + src[hi:]
    folder = Path(lab.temp.name)
    cpp = folder / "generic.cpp"
    cpp.write_text(src)
    lib = folder / ("generic.dylib" if sys.platform == "darwin" else "generic.so")
    subprocess.run(
        ["c++", "-O3", "-std=c++17", "-shared", "-fPIC", str(cpp), "-o", str(lib)],
        check=True,
    )
    kernel = ct.CDLL(str(lib)).aggregate
    kernel.argtypes = lab.kernel.argtypes
    kernel.restype = lab.kernel.restype
    return kernel


def study(lab):
    generic = generic_kernel(lab)
    db = lab.db
    rng = random.Random(SEED)
    files = {}
    for missing in ("Complete", "Mixed", "Scattered"):
        files[missing] = Path(lab.temp.name) / (missing + ".parquet")
        fixture(db, files[missing], DEFAULT["rows"], missing)
    cases = [(m, t, f) for m in files for t in (1, 4) for f in (0, 15000)]
    rng.shuffle(cases)
    records = []
    for missing, threads, floor in cases:
        db.execute(f"SET threads = {threads}")
        db.read_parquet(str(files[missing])).create_view("orders", replace=True)
        cfg = dict(DEFAULT, missing=missing, floor=floor)
        sql, late = queries(cfg)
        early = queries(dict(cfg, filter="DuckDB"))[1] if floor else late
        opts = dict(cfg, floor=0)
        reference = db.sql(sql).fetchall()
        arms = {
            "sql": None,
            "adaptive": (early, opts, lab.kernel),
            "generic": (early, opts, generic),
        }
        if floor:
            arms["late"] = (late, cfg, lab.kernel)
        series = []
        order = list(arms)
        for i in range(WARMUPS + ROUNDS):
            rng.shuffle(order)
            run = {}
            for name in order:
                arm = arms[name]
                start = perf_counter_ns()
                if arm is None:
                    rows = db.sql(sql).fetchall()
                else:
                    scan, settings, kernel = arm
                    with db.sql(scan).to_arrow_reader(CHUNK) as stream:
                        rows, _ = fused(stream, settings, kernel)
                run[name] = (perf_counter_ns() - start) / 1e6
                if rows != reference:
                    raise ArithmeticError((name, missing, threads, floor, i))
            if i >= WARMUPS:
                series.append(run)
        medians = {k: statistics.median(r[k] for r in series) for k in arms}
        print(
            missing,
            threads,
            floor,
            {k: round(v, 2) for k, v in medians.items()},
            flush=True,
        )
        records.append(
            dict(
                missing=missing,
                threads=threads,
                floor_cents=floor,
                qualifying_rows=sum(row[1] for row in reference),
                medians_ms=medians,
                rounds_ms=series,
            )
        )
    return dict(
        duckdb=duckdb.__version__,
        pyarrow=pyarrow.__version__,
        arch=platform.machine(),
        python=platform.python_version(),
        seed=SEED,
        warmups=WARMUPS,
        rounds=ROUNDS,
        rows=DEFAULT["rows"],
        cpp_vector=DEFAULT["width"],
        arrow_chunk=CHUNK,
        cases=records,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    lab = Lab()
    try:
        args.output.write_text(json.dumps(study(lab), indent=2) + "\n")
    finally:
        lab.close()
