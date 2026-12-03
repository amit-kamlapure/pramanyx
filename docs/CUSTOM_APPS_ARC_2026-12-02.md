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

## Revised the same day: apps are composed, with custom pieces

The user, after seeing the first custom apps (2026-12-02):

> Its good, but: 1. Our team design styles, font selections font sizes are not followed 2. The dashboard is not editable. The chart
> style is also not Vega Light, which we have everywhere else. No new components or filters can be added. Structure of the dashboard
> or apps cannot be changed. The lineage is … load of Text and cannot be read. Also, there is no possibility to make certain
> component filter after the dashboard created. … we lost the flexibility of dashboard or App Creation. We need it back.

Chosen: **an app is a dashboard spec again.**

- The model composes it from our components: cards, Vega-Lite charts, figures, tables, filters, ontology pieces.
- It writes a sandboxed **custom piece** only where no component fits: a floor plan, a game, a bespoke visual.
- Every part stays editable in the builder: add, move, resize, rewire, and make any chart a filter.
- Whole-page custom apps are not the product's shape. The three made today are moved into dashboards, one custom piece each.

What stands from CA-1..6:

- the SDK and its one dispatcher (`apps/calls.py`);
- the headless test (`apps/test.py`);
- the sandboxed frame;
- the builders' doors;
- Inspect's queries and structure;
- the name Apps.

What changes:

1. **CP-1. The custom piece** (`CustomPiece`) is an element of the dashboard catalog. Its HTML lives in the spec.
   - It is tested when kept: once per page hash, and refused until it passed.
   - It is drawn in the sandboxed frame with the platform's design tokens, fonts and type scale injected, and the page is
     held to them.
   - `Pramanyx.chart(el, vegaLiteSpec)` draws with the platform's own Vega-Lite theme; another chart library is refused.
   - It hears the dashboard's focus (its queries are cut by it) and can set it (a click in the piece filters the other
     cards).
2. **CP-2. The model composes.** The builder drafts a dashboard spec: cards from approved records, ontology pieces, global filters,
   and custom pieces. For this builder, a model adds pieces (the user's decision of 2026-12-02 overrides `pieces.py`'s law
   here). What it drafts is kept as a draft version and stays editable in the builder.
3. **CP-3. One door for both builders.** The Coworker's tool asks the platform's composer (`app_build`, the person's words) rather
   than writing a page itself.
4. **CP-4. Any chart a filter after the fact.** Every chart-like element can be marked "filters the others" in the builder, with
   focus as the mechanism.
5. **CP-5. Lineage as a diagram**: query → metric or fields → entity → table, drawn, not written. The same diagram serves a card's
   Inspect.
6. **CP-6. Move the three custom apps into dashboards**: each becomes a dashboard with one full-width custom piece.

## Edit by hand (2026-12-02, after "It cannot just be a prompt right?")

The user: each part of an app is editable "just like a visualisation is", built from "the existing components that I
used in visualisation edit", with "the wiring … perfect". Picking a part in Edit opens, in this order:

- **Data** — each query the part reads (`data-pramanyx-query`), in `components/apps/AppQuerySetup.tsx`, composed only of
  the dashboards' own controls: the piece setup's `Row` / `Pick` / `MeasureRows` / `Words` (`PieceSetup.tsx`), the set
  editor's `Condition` and entity list (`WiringSetup.tsx`), the metric breakdown's metric and dimension lists. A query is
  the page's, not the part's: a part sharing it is named beside it.
- **Visualization** — the one chart editor (`VizEditorPanel` + `queryEditorModel`, rows only, as an answer's chart), in
  `AppPartChart.tsx`. Its setup is drawn in the page by the platform's own `shapeAnswer` + `queryChartSpec`, bundled into
  the frame (`npm run build:app-charts` → `pramanyx/apps/charts.bundle.js`, served with the SDK). The page's own drawing
  of the part stands aside (hidden, never removed — its code still writes to it) and comes back on "Back to the page's
  own drawing". A part the page draws by hand can be drawn instead as a chart, a table or a figure of its rows.
- **Settings** — values the page reads through `Pramanyx.setting(name, fallback, {part, …})` (the builder is told to read
  every top N and threshold that way).
- **A board** — its parts, and a chart, a figure or a table added to it, reading what the board reads.
- **Asking the model** — for whatever the controls do not say, scoped to the part.

What is changed by hand is kept beside the page, never in its code: one JSON block in `<head>`
(`<script type="application/json" id="pramanyx-edits">`, `pramanyx/apps/edits.py`): a query's edit is a patch over the
page's own arguments (a period the page reckons from today stays the page's), a part's chart setup, settings, added parts.
The SDK lays it over the page wherever it runs; Edit's preview changes queries and charts in place and reopens the page
only for a setting or a part added, removed or renamed. `POST /apps/custom/{id}/edits` lays the edits over the latest
page, reads it, tests it as the person, and keeps it as the next version only when it passes. A model asked to change the
app gets the page without the block and a line per edit, and the edits are laid back over its page wherever it keeps the
query names, part ids and setting names they were set on (`edits.still_reads`).

Not done: a filter added to a board that reaches every part (the dashboards' global filter needs the focus translation
for object queries, which the dispatcher does not do yet); moving parts by dragging (layout stays the model's).
