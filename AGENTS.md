# Working on Pramanyx

Conventions an agent needs before changing this repo. Short on purpose — the long-form
reasoning lives in the wave arc docs under `docs/`.

## Ground rules that have been paid for

- **Never assume what the user means.** Check the request, prior decisions, and the
  existing product first. If a question remains, ask the user and wait for the answer
  before acting on that point. Explain questions about existing behaviour without
  treating them as requests to change it.
- **Elements are the modules available in Apps.** Check what a user can add and
  configure by hand in Apps. Linking to a finished result does not establish that
  the user can build it with those modules.
- **A gap is something to build, never "not possible".** (the user, 2026-12-02) When a person
  cannot get a true answer because the platform lacks a capability — a funnel, a cohort, a
  calculation it cannot express — that capability is the work: build it into the platform as
  a package, governed and tested, used the same way by every surface. Never say it cannot be
  done, never ship an approximation that reads as the real thing, and never bend one app (or
  hand-edit its output) so it somehow works for a demo. Humans use this product, not bots:
  what passes must be what a person gets through the product's own inputs. Slow and whole
  beats fast and faked. (Funnel Studio passed its test while working out "Last 30 days" from
  one day's first 1,000 rows; the answer was the funnel and cohort primitives, not a caveat.)
- **Always ask: can a human do this on the platform?** (the user, 2026-12-02) If a person
  could not do what you are about to do — through the product's own screens and controls —
  you do not do it either. Build the capability that lets a person do it, then do it their
  way. A primitive is not done when a model can call it; it is done when a person can add it,
  set it up and read it themselves (a cohort table a person builds, not one only an agent
  writes). Tests may exercise code directly; proof that it works is what a person does.
- **An app is pieces on the one canvas.** (the user, 2026-12-02 and 12-03: "move a bit from
  anfra to Appsmith"; "You keep drifting from directions") A person composes an app on the
  dashboards' grid from pieces they drag in, move, resize, set up and take off by hand. A page a
  model writes is one piece on it, only for what no piece can do — never the whole app, and
  never a page with hand edits bolted on instead. A piece that is missing is built, then the
  app is composed by hand.
- **Measure the premise before building on it.** Wave G's program prose was wrong or stale
  on four of seven items, each found by reading the code first. A pre-check that takes ten
  minutes has repeatedly changed or cancelled a day of work.
- **Grep the data, not just the source.** Wave G3 concluded a dimension was empty by
  grepping for `role=` and finding twelve empty literals; the live data was 100% populated,
  because the value is resolved at runtime. Both mistakes are cheap to avoid and expensive
  to ship.
- **Green tests are not proof.** Run the thing and show the output. Wave G5's clearance
  trim passed twenty tests while silently never firing on a real graph, because every
  fixture happened to make two different names equal.
- **Fix a ratchet at the cause, never by raising its baseline.** If a check fires, the
  answer is usually to promote a name, register a constant, or wire a guard — not to move
  the number.

## Invariants

- **Provenance is required.** No store accepts a fact without a source, and no model
  authors one. There is deliberately no `llm_inferred` provenance.
- **No feature flags** (the user, 2026-10-28). A feature merges on, as part
  of the platform; work that is not ready stays on its branch, and is shown working on live
  data before its PR. The only switches are an organisation's settings
  (`pramanyx/orgsettings/allows.py`) — data leaving the install, model work nobody asked for,
  a governance posture — each off by default, an admin's choice, tested both ways. Since
  2026-10-28 no feature flag is registered: the machinery (`pramanyx/kernel/flags.py`) stays,
  exercised only by test-only flags, so a new one is a decision, not a habit.
- **One store per concept.** This repo has three times found the same bug: five
  mutually-unaware eval surfaces, thirteen spellings of "out of date", five audit sinks.
  Before adding a store, search for the four that already do most of what you want.
- **Withheld is said, never implied.** A trimmed answer, a blocked action, an unpriced
  model and an unchecked table each say so. An empty result that means "you may not see
  this" teaches the reader the data does not exist.
- **Supersede, do not delete.** Findings, ontology overrides and artifacts are superseded
  with history intact. The exceptions are deliberate and documented where they occur.
- **Reversing durable intent must clear the durable record before acting.** A delete
  guarded only by a filesystem op is not durably deleted: anything re-materialized from a
  seed, a mirror or a scan quietly comes back. The tombstone — not the file's absence — is
  the authority (`connectors/file/local_upload.py` paid for this: removed seed schemas
  resurrected on every construction until the delete path wrote `_removed_seeds.json`
  first, and the tombstone now rides object-store mirroring so the delete survives a
  mirror round-trip).
- **One word, one concept.** [`docs/GLOSSARY.md`](docs/GLOSSARY.md) is the authority for
  names in code, UI copy, prompts and flag labels — and it is enforced, not advisory:
  `tests/unit/test_vocabulary_ratchet.py` holds a measured baseline per retired term, and a
  baseline may fall but never rise. Renaming a flag goes through `RENAMED` / `RETIRED_ENV`
  in `kernel/flags.py`; editing a `FLAG_ENV` key alone strands the operator's env var, their
  persisted override row, and every script passing the old name.

## Practicalities

- **Lint:** `uvx ruff@0.15.20 check .` (not `uv run ruff`).
- **Tests:** run targeted — `pytest -k "ratchet or contract or <your area>"`. A full local
  run has twice destroyed `data/`; each store honours an `PRAMANYX_*_DB` override registered
  in `tests/conftest.py`, and a new store must be added there.
- **`data/` is partly TRACKED on purpose** — `data/shipped/` is the governed content a reviewer
  should see in a diff (`data/context_graph/` was until the 2027 study's close-out: the graph is a
  projection of the ledger, rebuilt on demand, generated state now and untracked).
  `data/ontology_overrides/` and `data/ontology_column_config/` are an install's OWN trees now — on
  a migrated install `pramanyx migrate-state` moves each into the state home, every file verified,
  and the API refuses to start until it has (`db.migrate.top_up`). Nothing new is tracked in either
  (`test_seed_overlay_frozen`; the column config holds nothing tracked at all and is ignored): a
  declaration the repo ships goes in `data/shipped/ontology_overrides/` — under `key=<scope key>/`
  when it is for a connection that has no builtin id — and a column config in
  `data/shipped/ontology_column_config/`. Snapshot before any migration and verify with
  `git ls-files data/` after.
- **Frontend has ten gates in CI** (`.github/workflows/ci.yml`, job `frontend`): the typecheck,
  six lint gates (`lint:tokens`, `lint:format`, `lint:elements`, `lint:vars`, `lint:palette`,
  `lint:icons`), two bundle-drift checks (`build:chart-ssr`, `build:dashboard-validate`, each
  followed by a `git diff --exit-code` on the committed bundle) and the production build.
  vitest runs locally, not in CI. `tsc --noEmit` is silently useless while the dev server
  runs (a generated `.next/dev/types` file carries a parse error and tsc aborts). Delete it
  first. Adding a route means regenerating the typed client: `cd web && npm run gen:api`.
- **Never `git stash` while the web dev server is watching.**

## Where to start reading

[`FEATURES.md`](FEATURES.md) for what each capability does and the files behind it (a test,
`tests/unit/test_docs_name_real_things.py`, holds every path and route it names to the tree),
[`ROADMAP.md`](ROADMAP.md) for status and the open follow-ups,
[`docs/PLATFORM_ARCHITECTURE.md`](docs/PLATFORM_ARCHITECTURE.md) for how the governed path is built, and
[`docs/GLOSSARY.md`](docs/GLOSSARY.md) for the names to use.
