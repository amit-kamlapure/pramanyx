# Pramanyx Engine Lab

An isolated, single-threaded experiment inspired by sections 4 and 5 of the
[Photon paper](https://people.eecs.berkeley.edu/~matei/papers/2022/sigmod_photon.pdf).
The host is stock DuckDB. The custom aggregate reads Arrow buffers in a separate
C++ library. No fork, unsigned DuckDB extension or production query changes are required.

## Explore

Open the generated **Engine-Lab.html** in a browser. It works offline with the recorded measurements.
In **Benchmarks**, open the two €150 plans. Compare the number of vectors, the input SQL
and the latency distribution. Switch the calculation to **Median net** to see SQL fallback.
The **Engine map** separates the working experiment from proposed integration.

## Measure

From the repository root, with a C++17 compiler and the Python environment installed
(tested with Python 3.11, DuckDB 1.5.2, PyArrow 24.0.0 on Apple silicon), run

```sh
.venv/bin/python scripts/engine_lab/lab.py
```

Open [the local lab](http://127.0.0.1:8765/) in a browser. Controls run new queries.
The server accepts only preset combinations and creates temporary synthetic Parquet files.
It never opens the application's data directory. Stop with Ctrl+C.

To record a new matrix without a server, run the following from the repository root.
The HTML export is a generated file excluded from Git. Choose a different output
path to keep the previous export.

```sh
.venv/bin/python scripts/engine_lab/lab.py --record /tmp/engine-runs.json --output /tmp/new-lab.html
node scripts/engine_lab/check_ui.cjs /tmp/engine-runs.json
(cd scripts/engine_lab && ../../.venv/bin/python -m unittest -v)
```

The UI test uses the web project's installed jsdom. To regenerate HTML from existing
measurements, replace `--record` with `--replay` and pass the same JSON.

## What the experiment measures

- The reference is one SQL aggregation over Parquet. The hybrid reads three INT32
  columns through DuckDB and Arrow, with an optional gross-sales predicate in DuckDB.
  C++ updates five integer totals in a fixed array indexed by a small, dense group key.
  Missing refund amounts count as zero. Other missing fields are unsupported.
- The reader requests up to 65,536 rows. The C++ loop subdivides them into 512,
  2,048 or 8,192 rows. Each slice inspects the refund validity bitmap before choosing
  between two compiled loops. These sizes do not modify DuckDB's internal vectors.
- Timings include planning, scan, crossing the Arrow boundary, trace collection on the
  hybrid path and materializing comparable grouped results. Generation, compilation,
  equality checks and a separate SQL-only profile are excluded. Both paths use one
  warm-up and five alternating timed executions. Any unequal group fails the run.
- Three data sizes, three missing-value patterns, two group keys, three vector sizes
  and five predicate arrangements give 270 paired configurations. Median uses only
  DuckDB for 54 configurations. Results are correlated and hardware dependent.
  An observed speedup measures the entire combination of changes, not the benefit
  of vectorization or null handling in isolation.

## Production decision

Keep the current DuckDB integration. A native extension is worth testing if the same
workload recurs. Profile the Arrow cost first. Compare a general aggregate to the bounded
one, test signed and decimal types and verify parity on approved data. Keep authorization,
row filters and audit receipts in `pramanyx/db/connection.py` and `pramanyx/db/doors.py`.
Respect `pramanyx/db/lanes.py` limits and separately account for all native allocations.
Require cancellation, memory bounds, concurrency tests and safe fallback before routing
traffic. This lab has no general SQL optimizer, multi-node shuffle or Spark integration.
