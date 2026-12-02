#!/bin/sh
# The platform's own result table for a custom app's frame (`scripts/app-table-entry.tsx`), with the app's own stylesheet
# built for exactly the modules it bundles and scoped under `.pmx-web` — the coworker answer card's recipe
# (`coworker/build.sh`, `coworker/webcss.mjs`): the bundle is drawn once to learn its modules, then again with the
# stylesheet in it. Writes `pramanyx/apps/table.bundle.js`.
set -eu
web=$(cd "$(dirname "$0")/.." && pwd)
modules="${PRAMANYX_WEB_MODULES:-$web/node_modules}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$web"
bundle() {
  NODE_PATH="$modules" npx -y esbuild@0.25.5 scripts/app-table-entry.tsx \
    --bundle --format=iife --platform=browser --minify --jsx=automatic --loader:.css=text \
    "--alias:@=$web" "--alias:pramanyx-web-css=$1" '--define:process.env.NODE_ENV="production"' \
    '--banner:js=var process=globalThis.process||{env:{}};' \
    --log-level=warning --outfile="$2" ${3:+"--metafile=$3"}
}
: > "$tmp/none.css"
bundle "$tmp/none.css" "$tmp/first.js" "$tmp/meta.json"
PRAMANYX_WEB_MODULES="$modules" node "$web/../coworker/webcss.mjs" "$tmp/meta.json" "$tmp/web.css"
bundle "$tmp/web.css" "$web/../pramanyx/apps/table.bundle.js"
echo "build: wrote pramanyx/apps/table.bundle.js ($(wc -c < "$web/../pramanyx/apps/table.bundle.js" | tr -d ' ') bytes)"
