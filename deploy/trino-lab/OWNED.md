# C3 same-table Trino check

Run from the disposable source checkout after the signed Chrome rehearsal has
stopped its API. Keep the original table trees in place. Use the same isolated
lake Python as the writer, with delta-rs, PyIceberg and PyArrow already available.
Use only invented local records. Keep the output outside the table roots.

## Run

Set `OUTPUT` to the rehearsal output directory and `LAKE_PYTHON` to the absolute
interpreter path. The first command checks both native tables and Chrome receipts
without Docker. The second starts the temporary readers and tears them down.

```sh
"$LAKE_PYTHON" -IB scripts/check_owned_trino.py --chrome "$OUTPUT/results.json"
"$LAKE_PYTHON" -IB scripts/check_owned_trino.py --chrome "$OUTPUT/results.json" --run \
  > "$OUTPUT/trino.json" 2> "$OUTPUT/trino-teardown.log"
```

The report supplies the original paths and the first and last receipts. The checker
compares each identity, version, operation ID, total and row digest, plus the
final rows. A successful reader check cannot clear a failed Chrome assertion.

For a separate check without the report, supply one or both directories containing
the writer's existing `.lock` under `data/owned-tables/<hash>`. Delta contains
`orders/_delta_log`. Iceberg contains `catalog.db` and either `retail/orders` or
`orders`, as identified by the committed SQLite pointer.

```sh
"$LAKE_PYTHON" -IB scripts/check_owned_trino.py \
  --delta-root "$DELTA_ROOT" --iceberg-root "$ICEBERG_ROOT" --run
```

Use `--delta-id`, `--delta-prior`, `--delta-head` and the corresponding
`--iceberg-*` arguments for explicit receipt pins. Keep snapshot IDs as decimal
text. The defaults are Delta version 0, the original Iceberg snapshot and each
native head. Expected sums default to 30 and 45 (`--prior-sum`, `--current-sum`).
Root-only results establish no independent link to a signed session.

## What the reader checks

* Each format gets a fresh random Compose project based on this lab's coordinator
  and catalog properties. It runs one scheduling coordinator from the local
  `trinodb/trino:476` image with `--no-build --pull never`. Compose v2 needs a
  local Unix socket at `/var/run/docker.sock` or `~/.docker/run/docker.sock` and
  access to the scratch paths. There are no published ports. The CLI runs inside
  the container on loopback with `network_mode: none`. No lab seed, shared volume,
  installed connection, app credentials or checkout dotenv file is used.
* The checker holds a shared writer lock. Only the table directory is bound at
  its identical absolute path, read-only, alongside read-only generated config.
  The temporary file metastore is inside the container. The only catalog setup
  SQL is `CREATE SCHEMA` and `system.register_table`.
* Delta uses the lab's file metastore and native `local:///` with `local.location=/`
  inside the container. Iceberg uses `TESTING_FILE_METASTORE`, native local storage
  for the metastore and `fs.hadoop.enabled=true` for the `file:///` fallback.
  SQLite is read immutable and never mounted. Registration supplies the precise
  committed metadata filename. No search for the newest file, URI rewriting,
  copying or replacement table is allowed. Support in the cached image remains
  unverified until the actual run.
* Trino must report version 476, the registered location, the Delta history head
  or Iceberg main reference and the Iceberg metadata pointer. The UUID comes
  from native metadata. The checker compares the ID-bearing file and active
  Parquet hashes inside the container against the host. Historical, pinned-head
  and unpinned reads must agree on exact keyed rows, window sums and physical
  `$path` sets with the respective native scans. It checks native state again
  after teardown. This tests shared files at one instant, without continuous
  catalog synchronization or distributed execution.

## Results and teardown

Read each format separately. `preflight only` provides no Trino evidence.
`passed` requires the actual reads and successful teardown. Any `held` result
causes a nonzero exit. Preserve the reason, failing statement or startup log.
An unsupported URI, catalog, mount, expired version or mismatch stays held.
Do not substitute the seeded lab or edit the original metadata.

Before startup the checker prints the exact emergency teardown command to
stderr. Its `finally` block runs the generated project's
`down --timeout 10 --volumes` even after partial startup. It removes the
generated scratch config on success. If interrupted or teardown fails, use only
the matching command in `trino-teardown.log` or the JSON `recovery` field for the
affected project. Never run an unqualified down, orphan removal or prune.
