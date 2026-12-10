# Contributing to Pramanyx

Pramanyx is in active alpha. Issues, ideas, and pull requests are all welcome.

By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).
Contributions are accepted under the [Apache License 2.0](LICENSE).

## Prerequisites

Git. The installer brings everything else; for reference, this is what it sets up:

| Tool | Version | Why |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | 0.8+ | Python dependency + venv manager. The lockfile is `uv.lock`. Installed when missing. |
| Python | 3.11+ | `requires-python = ">=3.11"`. CI pins **3.11**, and a new `.venv` is created on 3.11 (an existing one keeps its version). |
| Node.js | 20.9+ | `next@16` requires `>=20.9.0`. CI pins **20** (latest 20.x). The installer uses yours when it is new enough, and otherwise downloads the Node.js 24 LTS into `.pramanyx/node/`. The frontend uses npm and `web/package-lock.json`. |

An LLM backend is only needed to *run* Pramanyx, not to develop against it — the
test suite is offline and hermetic, bar two tests that fetch a DuckDB extension
(see **Running the checks**).

## Setup

```bash
git clone https://github.com/amit-kamlapure/pramanyx.git
cd pramanyx
./install.sh --dev            # Windows: install.cmd --dev
```

That runs `uv sync --all-extras --locked` into `.venv` and `npm ci` in `web/`, then starts
the API and the web app with hot reload and their logs in the terminal. Without `--dev` it
also makes a production build of the web app and serves that, with the logs in
`.pramanyx/logs/`; `--no-start` installs without starting. From then on, `uv run pramanyx up
--dev` (or `./start.sh --dev`) starts it again, and `./start.sh --stop` stops stray servers.

To give it a model, choose one in **Settings → Models**, or `cp .env.example .env` and set an
LLM backend and its key.

> **Use `--all-extras` for development** — the installer does. A bare `uv sync` installs the
> serving core only (a ~350 MB venv rather than ~1.2 GB, for size-limited deployments) and
> omits report export, semantic search and the fast bulk reader. Nothing crashes without
> them — each degrades with a message naming the extra — but tests that exercise those paths
> will skip, and you will wonder why a PDF export returns 501. See **Optional extras** in the
> README.

> **Note:** `pramanyx up` checks the web app before every start. It runs `npm ci` again when
> `web/package-lock.json` changed and rebuilds when anything the build reads changed — and
> says so — and otherwise starts straight away. It never kills a busy port's owner: if
> `:8000`/`:3000` is already taken it reports who holds the port and exits, so free it
> yourself or pick another with `--api-port` / `--web-port`.

Nothing is seeded on boot. Run `uv run pramanyx seed` to write the synthetic DuckDB
fixture (`data/pramanyx.duckdb`) when you want something to query without connecting
real data — it takes a couple of seconds and then shows up as a connection. The test
suite seeds its own copy in a temp dir, so it never needs this.

> **`data/` is an install's state, and one part of it is tracked on purpose:**
> `data/shipped/` is the governed content the repository ships — a reviewer should
> see it in a diff. A declaration the repo ships goes in
> `data/shipped/ontology_overrides/`, a column config in
> `data/shipped/ontology_column_config/`. Everything else under `data/` is generated
> or is the install's own: the connection knowledge graph (rebuilt on demand from
> the ledger), the ontology doc tree, and a person's ontology declarations and
> per-column settings, which `pramanyx migrate-state` moves into the state home.
> Nothing new is tracked in those trees. Verify with `git ls-files data/` after any
> migration.
>
> **This repo is public.** Generated trees carry table and column names. They are
> untracked, and `PRAMANYX_ONTOLOGY_DOCS_DIR` and `PRAMANYX_COLUMN_CONFIG_ROOT` move
> two of them elsewhere if you would rather they never sit in the checkout:
>
> ```bash
> export PRAMANYX_ONTOLOGY_DOCS_DIR=~/.pramanyx/ontology_docs
> export PRAMANYX_COLUMN_CONFIG_ROOT=~/.pramanyx/ontology_column_config
> ```

## Running the checks

The CI workflow (`.github/workflows/ci.yml`) has five jobs: backend tests, backend lint,
the frontend job, the Slack bot, and codegen drift. Run what your change touches before
opening a PR:

```bash
# 1. Backend tests — hermetic, no LLM. CI runs them in four shards against a real Postgres;
#    locally the whole suite is serial and long, so run the files for your area plus the ratchets.
uv run --all-extras pytest -q -m "not e2e and not eval" tests/unit/test_<your_area>.py
uv run --all-extras pytest -q -m "not e2e and not eval" -k "ratchet or contract"

# 2. Backend lint — the baseline is zero.
uvx ruff@0.15.20 check .

# 3. The frontend job — ten gates: the typecheck, six lint gates, two bundle-drift checks, the build
cd web
rm -rf .next/dev/types  # a running dev server leaves a generated file there that makes tsc abort
npx tsc --noEmit
npm run lint:tokens     # no raw border-radius / pixel font-size
npm run lint:format     # numbers and dates go through lib/format.ts
npm run lint:elements   # one-way ratchet: raw <button> count may only shrink
npm run lint:vars       # every CSS variable used is defined
npm run lint:palette    # chart colours come from the palette
npm run lint:icons      # icons come from the one set
npm run build:chart-ssr && git diff --exit-code          # the committed chart bundle is current
npm run build:dashboard-validate && git diff --exit-code # …and the dashboard validator's
npm run build

# 4. The Slack bot
cd ../bots/slack && npm run typecheck && npm test

# 5. Generated API client must not drift
cd ../../web && npm run gen:api && git diff --exit-code -- lib/api.gen.ts
```

vitest (`cd web && npx vitest run <files>`) is not a CI job; run the tests beside what you
changed. A separate Security workflow runs CodeQL and the dependency audits, and an Install
workflow performs a real install on Linux, Windows and macOS when the installer changes.

`tests/unit/test_docs_name_real_things.py` fails when FEATURES.md, README.md, AGENTS.md or
ROADMAP.md names a file, a `docs/` document or a route that does not exist — so a change
that moves a file or removes a route updates the document in the same PR.

Two tests are not offline: `test_xlsx_reads` and `test_listed_and_queryable_when_flag_on`
need DuckDB's `excel` and `sqlite_scanner` extensions, which DuckDB downloads from
`extensions.duckdb.org` on first use. They run normally once the extension is fetched or
cached, and **skip with the reason named** when it cannot be — so a green run on a locked-down
machine shows two skips rather than two failures. The `duckdb_extension` fixture in
`tests/conftest.py` is how; use it for any new test that needs one.

### The project pins npm 10

`web/package.json` declares `"packageManager": "npm@10.9.7"` — the npm that Node 20
bundles and that CI runs — and the committed lockfile is in npm-10 form. Run
`corepack enable` once (corepack ships with Node) and you get exactly that npm
automatically. Without corepack you are fine on any npm 10.x; an npm 11 `npm install`
rewrites the lockfile into 11-format (it re-adds `libc` fields on optional deps) — if
you see ~30 insertions you didn't make, that's why: enable corepack, or don't commit
the diff. `npm ci` is format-tolerant, so CI is unaffected either way.

### Test markers

| Marker | What it does | In CI? |
|---|---|---|
| *(none)* | Fast, hermetic unit + integration tests | ✅ |
| `e2e` | Hits a live LLM; ~100s per test | ❌ (`--run-e2e` to opt in) |
| `eval` | Accuracy / token-cost ratchet against a real warehouse | ❌ |

`tests/conftest.py` redirects every datastore to a temp directory before the app
is imported, so the suite can never touch `data/`. If you add a new persistent
store, wire its `PRAMANYX_*_DB` env override into that fixture — a store that
ignores its override will silently corrupt a contributor's real data.

## Project conventions

These are load-bearing; a PR that ignores them will get review comments.

- **Build → wire → test → leverage.** A feature isn't done when the module
  exists. It is done when it runs on the real path and a test proves it fires.
- **Every guard ships with a test that proves it fires.** Not a test that the
  function exists — a test that the guard actually catches the thing it exists
  to catch.
- **Never raise a ratchet baseline.** `ruff` is at zero, and the frontend
  raw-element count only shrinks. If a change needs a new suppression, say why
  in the PR.
- **No feature flags.** A feature merges on, as part of the platform; work that is
  not ready stays on its branch and is shown working on live data before its PR. The
  only switches are an organisation's settings (`pramanyx/orgsettings/allows.py`).
  `pramanyx/kernel/flags.py` keeps the machinery; nothing is registered in it.
- **Don't swallow exceptions silently.** Use `pramanyx.kernel.errors.tolerate` so
  a degraded path is counted rather than invisible.

## Pull requests

1. Branch off `main`.
2. Keep the change focused. A PR that fixes a bug *and* refactors a subsystem
   is two PRs.
3. Write a description that states what changed and how you verified it. If you
   ran it against a live warehouse, say so and say what you saw.
4. All five CI jobs must be green.

## Reporting bugs

Open an issue with the reproduction, what you expected, and what happened. If it
involves a wrong *number*, include the question you asked and the SQL Pramanyx
generated — both are in the Trust Receipt on the answer.

For security vulnerabilities, do **not** open an issue — see [SECURITY.md](SECURITY.md).
