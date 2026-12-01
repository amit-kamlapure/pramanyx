#!/bin/sh
# Bundle the coworker's browser plugins in the module format the shell's loader reads. The answer card carries
# Pramanyx's own chart resolver from web/. React comes from the shell, so it is left out.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
# vega and vega-lite are the web app's own copies, so the chart here is drawn by the versions the app draws with.
modules="${PRAMANYX_WEB_MODULES:-$here/../web/node_modules}"
[ -d "$modules/vega" ] || { echo "build: no vega in $modules — run npm install in web/, or set PRAMANYX_WEB_MODULES" >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# One browser bundle per plugin: its source and what it imports, wrapped as the shell's loader reads a module.
# The package name is the module's id, so it is read from the plugin's own manifest.
for plugin in "$here"/plugins/*/; do
  plugin=${plugin%/}
  [ -f "$plugin/src/client.js" ] || continue
  id=$(node -p "require('$plugin/package.json').name")
  bundle() {
    NODE_PATH="$modules" npx -y esbuild@0.25.5 "$plugin/src/client.js" \
      --bundle --format=cjs --platform=browser --minify \
      --external:react --external:react-dom --external:react/jsx-runtime --external:@deepseek-ai/dsh-client-ui-primitives \
      --loader:.png=dataurl --loader:.css=text \
      "--alias:@=$here/../web" "--alias:pramanyx-web-css=$1" '--define:process.env.NODE_ENV="production"' \
      --log-level=warning --outfile="$tmp/bundle.cjs" ${2:+"--metafile=$2"}
  }
  # 2026-11-30 — a plugin that draws the web app's own components (the answer card, `src/web.js`) carries the app's own
  # stylesheet, scoped to them (`webcss.mjs`). Its utilities are the ones the modules it bundles use, so the bundle is
  # drawn once to learn them, then again with the stylesheet in it.
  : > "$tmp/none.css"
  bundle "$tmp/none.css" "$tmp/meta.json"
  if grep -q '"src/web.js"\|/src/web.js"' "$tmp/meta.json"; then
    node "$here/webcss.mjs" "$tmp/meta.json" "$tmp/web.css"
    bundle "$tmp/web.css"
  fi
  {
    # `process`, for the web app's modules that read one the app's own bundler fills in (next/link's base path): the
    # bundle's own, empty, never the page's
    printf 'window.__ModuleLoader__.load({id:"%s",factory:(require)=>{var module={exports:{}};var exports=module.exports;var process={env:{}};\n' "$id"
    cat "$tmp/bundle.cjs"
    printf '\nreturn module.exports;}});\n'
  } > "$plugin/lib/client.js"
  echo "build: wrote ${plugin#"$here"/}/lib/client.js ($(wc -c < "$plugin/lib/client.js" | tr -d ' ') bytes)"
done

# 2026-11-17 — the map in the answer card. MapLibre and its worker as the package ships them (BSD-3-Clause, its licence
# copied beside them), and the shapes the install ships, served to the page by the card's own server (`lib/index.js`).
# The page loads them only when an answer is a map.
# Without MapLibre installed the rest of the card still builds: a map answer then says it could not be drawn.
if [ -d "$modules/maplibre-gl/dist" ]; then
  map="$here/plugins/answer-card/lib/map"
  mkdir -p "$map"
  for f in maplibre-gl.mjs maplibre-gl-worker.mjs maplibre-gl.css; do cp "$modules/maplibre-gl/dist/$f" "$map/"; done
  cp "$modules/maplibre-gl/LICENSE.txt" "$map/MAPLIBRE-LICENSE.txt"
  cp "$here/../web/public/geo/world.json" "$here/../web/public/geo/us-states.json" "$map/"
  echo "build: wrote plugins/answer-card/lib/map (MapLibre $(node -p "require('$modules/maplibre-gl/package.json').version") and the shapes)"
else
  echo "build: no maplibre-gl in $modules — maps are not drawn until npm install has run in web/" >&2
fi

# 2026-11-30 — the app's three faces (Inter, Source Sans 3, JetBrains Mono), copied from the app's own build output so the
# coworker's shell and its answer card are set in the faces the app is (`fonts.mjs`); the brand plugin serves and declares
# them. Without the app built, none is copied and the system face stands.
node "$here/fonts.mjs" "$here/../web" "$here/plugins/brand/fonts"
