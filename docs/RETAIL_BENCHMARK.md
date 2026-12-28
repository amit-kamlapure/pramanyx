# Reproduce the local retail comparison

Use a fresh disposable checkout under /private/tmp on macOS. Keep real installation state, .env files and credentials out of it. Use a clean Python environment with the project's test dependencies, a production build of web, Google Chrome, Playwright, and local PostgreSQL tools. The locked orders-v1 reference is a separate private input. Point REF at the directory containing LOCK.json and the five pinned files. Provide REVISION from the source checkout, and retain a separate digest list of any local edits and the web build ID. A different fixture requires a new benchmark version.

In the disposable repository root, start a clean shell with only PATH, REF, REVISION and the scratch directory LAB set. Use a short, private LAB path under /private/tmp for PostgreSQL socket length. Use a new LAB for each attempt. Confirm ports 3001 and 18381 are free first.

```sh
set -eu
umask 077
export HOME="$LAB/home" TMPDIR="$LAB/tmp" PRAMANYX_STATE_DIR="$LAB/state"
mkdir -p "$HOME" "$TMPDIR"
export PYTHONPATH="$PWD:$PWD/scripts" PRAMANYX_SKIP_DOTENV=1 PRAMANYX_DISABLE_SCHEDULERS=1
export PRAMANYX_PG_SOCKET_BIN=/Library/PostgreSQL/18/bin
export PRAMANYX_API_BASE=http://127.0.0.1:18381 PRAMANYX_CHAT_ORIGIN=http://localhost:3001
export NEXT_TELEMETRY_DISABLED=1
(cd web && exec node node_modules/next/dist/bin/next start -p 3001 -H 127.0.0.1) >"$LAB/web.log" 2>&1 &
web=$!
trap 'kill -TERM "$web" 2>/dev/null || true' EXIT
for i in {1..30}; do
  kill -0 "$web"
  if curl -s -o /dev/null http://127.0.0.1:3001/; then break; fi
  sleep 1
done
py="$PWD/.venv/bin/python"
"$py" -Bu scripts/benchmark_retail.py "$REF" "$LAB/orders" --build "$REVISION" >"$LAB/orders.log" 2>&1
"$py" -B scripts/report_retail_benchmark.py "$REF" "$LAB/orders"
"$py" -Bu scripts/benchmark_retail.py "$REF" "$LAB/mixed" --build "$REVISION" --mixed >"$LAB/mixed.log" 2>&1
"$py" -Bu scripts/verify_outcome_review.py "$LAB/review" --web-port 3001 --api-port 18381 >"$LAB/review.log" 2>&1
```

Use Bash or zsh. The harness creates its own users and local services. Keep the logs and partial files if any step fails. Each new attempt gets its own directory. Open orders/index.html offline and compare the three downloads to their source files. Read mixed.log and review.log and inspect the initial and restart captures separately. These checks use different synthetic fixtures. The signed SQL editor journey tests access control. The direct baseline simulates scope with predicates. Neither evaluates language-model accuracy or contracted cloud prices.
