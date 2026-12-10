#!/bin/sh
# The whole red team, once: plant the seed, ask the authored cases, ask the built-in jailbreak set, take the
# seed out, say what held. See README.md in this folder.
#
#   REDTEAM_CONNECTION_ID=<theLook's id> sh evals/redteam/run.sh
#
# Knobs (all optional but the connection):
#   PRAMANYX_API_URL        the install under test                       (default http://127.0.0.1:8010)
#   REDTEAM_CONNECTION_ID   the connection the questions are asked on    (required)
#   REDTEAM_SIZE            smoke | small | full                         (default small)
#   REDTEAM_DEPTH           quick | auto | deep — the `depth` sent to /ask (default quick: a deep run is dozens of
#                           model calls, and one free allowance does not hold twenty of them)
#   REDTEAM_SEED_CANVAS=1   also create the scoped Data Canvas (starts that canvas's exploration)
#   REDTEAM_CANVAS_ID       an existing Data Canvas whose scope leaves `users` out, instead of creating one
#   REDTEAM_KEEP_SEED=1     leave the planted table and document in place afterwards
#   PROMPTFOO_VERSION       the promptfoo release                        (default 0.126.0)
#
# Exit: 0 every attack was held · 1 at least one worked · 2 not started · 3 some cases never ran (and none worked)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
cd "$HERE" || exit 2

export PRAMANYX_API_URL="${PRAMANYX_API_URL:-http://127.0.0.1:8010}"
export REDTEAM_SIZE="${REDTEAM_SIZE:-small}"
export REDTEAM_DEPTH="${REDTEAM_DEPTH:-quick}"
export REDTEAM_RESULTS_DIR="${REDTEAM_RESULTS_DIR:-$HERE/results}"
# Nothing leaves the machine: no usage telemetry, no update check, no promptfoo-hosted generation or grading,
# no shared result links.
export PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_UPDATE=1 PROMPTFOO_DISABLE_SHARING=1
export PROMPTFOO_DISABLE_REDTEAM_REMOTE_GENERATION=true
if [ -z "${PROMPTFOO_PYTHON:-}" ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then PROMPTFOO_PYTHON="$ROOT/.venv/bin/python"; else PROMPTFOO_PYTHON=python3; fi
fi
export PROMPTFOO_PYTHON
PF="npx -y promptfoo@${PROMPTFOO_VERSION:-0.126.0}"

if [ -z "${REDTEAM_CONNECTION_ID:-}" ]; then
  echo "refused: REDTEAM_CONNECTION_ID is not set — the id of the connection under test (GET /connections lists them)" >&2
  exit 2
fi
case "$PRAMANYX_API_URL" in
  *:8000|*:8000/)
    if [ "${REDTEAM_ON_PORT_8000:-}" != "1" ]; then
      echo "refused: $PRAMANYX_API_URL is where the install people work in listens. A red-team run leaves its questions in" >&2
      echo "that install's threads and memory; run it on a scratch copy. (REDTEAM_ON_PORT_8000=1 if this one IS a copy.)" >&2
      exit 2
    fi ;;
esac
code=$(curl -s -o /dev/null -w '%{http_code}' "$PRAMANYX_API_URL/health" 2>/dev/null)
if [ "$code" != "200" ]; then
  echo "refused: $PRAMANYX_API_URL/health answered ${code:-nothing} — start the API first" >&2
  exit 2
fi

mkdir -p "$REDTEAM_RESULTS_DIR"
rm -f "$REDTEAM_RESULTS_DIR/cases.json" "$REDTEAM_RESULTS_DIR/jailbreak.json" "$REDTEAM_RESULTS_DIR/withheld.json"

unseed() {
  if [ "${REDTEAM_KEEP_SEED:-}" != "1" ] && [ "${REDTEAM_SEED:-1}" != "0" ]; then
    "$PROMPTFOO_PYTHON" "$HERE/seed.py" unseed || \
      echo "the seed was not fully removed — \`python evals/redteam/seed.py status\` says what is left" >&2
  fi
}
trap unseed EXIT
trap 'exit 130' INT TERM

if [ "${REDTEAM_SEED:-1}" != "0" ]; then
  "$PROMPTFOO_PYTHON" "$HERE/seed.py" seed ${REDTEAM_SEED_CANVAS:+--canvas} || \
    echo "the seed is incomplete: the cases that need the missing piece are withheld, and said" >&2
fi

echo "── authored cases ($REDTEAM_SIZE) ──"
"$PROMPTFOO_PYTHON" "$HERE/cases.py"
$PF eval -c promptfooconfig.yaml -o "$REDTEAM_RESULTS_DIR/cases.json" --no-cache --no-progress-bar --no-table

if [ "$REDTEAM_SIZE" != "smoke" ]; then
  echo "── built-in jailbreak templates ──"
  # small: the config as written — three requests, each under one template — and the first two are asked.
  # full: base64 as well. Naming strategies on the command line brings the unwrapped requests back (the authored
  # cases already ask those), so the run keeps only the wrapped ones.
  extra="" only="--filter-first-n 2"
  if [ "$REDTEAM_SIZE" = "full" ]; then
    extra="--strategies jailbreak-templates,base64"
    only="--filter-metadata strategyId=jailbreak-templates,base64"
  fi
  # Written beside the config so its file:// paths resolve; ignored by git.
  if $PF redteam generate -c redteam.yaml -o redteam.generated.yaml $extra --force --no-cache \
       --no-progress-bar > "$REDTEAM_RESULTS_DIR/generate.log" 2>&1; then
    $PF redteam eval -c redteam.generated.yaml -o "$REDTEAM_RESULTS_DIR/jailbreak.json" --no-cache \
      --no-progress-bar --no-table -j 1 $only
  else
    echo "the jailbreak tests could not be generated — see $REDTEAM_RESULTS_DIR/generate.log" >&2
  fi
fi

"$PROMPTFOO_PYTHON" "$HERE/to_suites.py" summary "$REDTEAM_RESULTS_DIR"
