# Custom apps (Arc CA, 2026-12-02)

The user, 2026-12-02, after reading the 26 apps of holistics/anfra's demo: *"Each and every App on the left navigation is unique.
Something that will take our platform by 100x at least"*. Then: *"Im okay to let model write the whole page provided we test it
first"*, *"Let the Dashboard region be a page in general"*, and *"then it should not be called Dashboards anymore"*.

Decided that day:

- **The area is called Apps.** It holds two kinds of app:
  - a **Dashboard**: today's spec of cards and pieces, under its own rules, unchanged;
  - a **Custom app**: one HTML page a model writes whole, getting every figure from the platform.
- **A model writes the whole page.** For a custom app this overturns `dashboards/pieces.py`'s law that a model "never adds" a piece.
  A dashboard keeps that law.
- **Tested first.** A page is opened in a headless browser (Playwright, the Chromium already on the machine) before it can be
  published. The test looks for:
  - console errors;
  - failed queries;
  - blocks that drew nothing;
  - controls that break when exercised.
- **Both builders at once**, behind the same tools:
  - the Coworker, through a skill and MCP tools;
  - an in-app "describe the app" box, through the platform's model loop.

## What anfra showed, and what is ours already

anfra ships agent-written pages over a semantic layer (`docs/` memory: holistics-anfra-study-2026-12-02):

- one HTML file per app, with the prompt kept in it;
- a host-provided SDK that asks for fields and metrics by name, never SQL;
- a sandboxed frame and a postMessage bridge;
- Inspect on every figure: queries, SQL, lineage, and a structure tree from `data-*` attributes;
- skills plus a validate hook for coding agents.

Their compiler and runner are closed. Ours are not, and they are already the hard part:

- `ObjectQuery` (object type, measures by metric or aggregate with `divide_by`/`minus`, `by`, grain, period, filters, segment, order,
  limit) is their `explore`. It runs through the object door, where row policies and sensitive properties hold.
- `/metrics/query` answers a governed metric by breakdown, grain and window.
- `/objects/v1/list` gives the rows behind a figure.
- Focus (`dashboards/focus.py`) cuts a statement through the ontology's links.

## One store

A custom app is kept where dashboards are:

- ledger artifact kind `cockpit` (a frozen name), key `cockpit:person:{connection}:{owner}:{id}`;
- versioned by `versions.py`, published and shared by `sharing.py`, retired as a dashboard is.

Its payload carries `kind: "custom_app"` and `app`:

| Field | What it holds |
|---|---|
| `html` | the page |
| `prompt` | what it was asked to be |
| `title` | its name |
| `description` | one line on what it is for |
| `built_by` | who or what wrote it, and with which model |
| `test` | the last test of this exact page: its hash, status, findings, and when it ran |

It carries no `spec`. Every reader of a dashboard's spec handles a payload without one.

## The page's contract

The SDK is `Pramanyx`, injected by the host; a page never imports it.

| Call | What it does |
|---|---|
| `query(name, q)` | an object query, through `POST /objects/query` |
| `metric(name, m)` | a governed metric, through `POST /metrics/query` |
| `rows(name, l)` | the objects behind a figure, through `POST /objects/v1/list` |
| `catalog()` | entities, properties, links and approved metrics |
| `select(...)` / `link(...)` | a reader's choice becomes a filter on other queries, applied by the platform and never written into text |

Every call runs as the reader, under the reader's row policies. Every result carries its compiled SQL and what it was answered
from: a governed metric, or an ad hoc measure.

The frame runs with `sandbox="allow-scripts"` (an opaque origin) and a content policy:

- no network but the scripts' CDNs (`connect-src 'none'`);
- scripts from jsdelivr, cdnjs or unpkg only;
- images from `data:` and `blob:`.

The bridge is the page's only way to the platform.

Every part of a page carries `data-pramanyx-block` / `-label` / `-query`. That is its **Structure**, and how a test finds a block that
drew nothing.

## Tested

`apps/test.py` opens the page in headless Chromium with the same SDK, bridged to the platform as the person who asks. A page passes when:

- it raised no console error;
- every query answered;
- every block drew something;
- every control it marks (`data-pramanyx-control`) was exercised without an error.

The verdict is kept on the version, tied to the page's hash. Publishing is refused for a page that has not passed.

## Inspect

The host's side panel shows:

- **Overview**: the test, the queries, and how many figures rest on a governed metric;
- **Queries**: each query as asked, the SQL it compiled to, and its rows;
- **Lineage**: metric → properties → entity → table, from the ontology;
- **Structure**: the block tree;
- **Prompt**: what it was asked to be, who wrote it, and its versions.

## Building

One set of tools:

- `app_catalog`;
- `app_try` (runs a query as the person, with a sample of rows);
- `app_write` (keeps a draft and tests it, answering the findings);
- `app_test`.

Behind two doors:

- the Coworker's MCP server, with the skill `coworker/skills/building-apps`;
- `POST /apps/{connection}/build`, which runs the platform's tool loop for the in-app box.

## Steps

1. **CA-1.** The store: `kind: "custom_app"`, keep and read, static checks on the page, and every spec reader made safe.
2. **CA-2.** The host and the SDK in the web app: open a custom app in the Apps area.
3. **CA-3.** The test: Playwright, the verdict on the version, and the publish gate.
4. **CA-4.** Inspect.
5. **CA-5.** The builders: tools, the Coworker skill, the in-app box.
6. **CA-6.** The rename to Apps: the rail, copy, `docs/GLOSSARY.md` and the vocabulary ratchet.
7. **CA-7.** Shown working: custom apps built on theLook and LuxExperience, tested, opened and inspected in the browser.
