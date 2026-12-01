#!/bin/sh
# The harness page's own script: React from the web app's modules (the shell supplies it in the coworker), as one file.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
modules="${PRAMANYX_WEB_MODULES:-$here/../../../../web/node_modules}"
NODE_PATH="$modules" npx -y esbuild@0.25.5 "$here/main.js" --bundle --format=esm --platform=browser --minify \
  '--define:process.env.NODE_ENV="production"' --log-level=warning --outfile="$here/main.bundle.js"
echo "harness: wrote $here/main.bundle.js"
