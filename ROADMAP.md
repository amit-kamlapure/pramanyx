# Roadmap

What is being worked on, and what is known to be open. For what the platform does today, read
[FEATURES.md](FEATURES.md); for the conventions, [AGENTS.md](AGENTS.md).

## Status

**Alpha.** No tagged release; `main` is the only supported branch.

- Everything the platform does is on. No feature flag is registered; the only switches are the nine
  organisation settings in `pramanyx/orgsettings/allows.py`.
- The current work is the fix roadmap from the audit of 2026-12-08, below.

**About `ROADMAP §…` in code comments.** Comments across `pramanyx/` and `web/` cite numbered sections of an
earlier, longer roadmap (for example "ROADMAP §3.65", the decision to retire feature flags). That document
and its companion ledger of pending items are part of the project's private history and are not in this
repository; this file does not reproduce their section numbers. The decisions those comments point at are
stated where they still bind: in [AGENTS.md](AGENTS.md) and in [`docs/GLOSSARY.md`](docs/GLOSSARY.md).
Likewise, some comments cite study and plan documents under `docs/` that this repository does not hold;
the documents it does hold are the ones in `docs/`.

## Audit of 2026-12-08

A feature-by-feature audit of the running product (every claim in FEATURES.md and README.md checked against
the code and the live API, and a UI-only pass as a new user) produced fourteen workstreams. Each is one
commit on the fix branch; a workstream is proven by the feature working through the UI on live data, not by
green tests alone.

| # | Workstream | What it is | State |
|---|---|---|---|
| R1 | Close the install | The API listens on this machine only; the model door and the clock's tick take a key; the consistency check that runs warehouse SQL is a job | Done (`da9bdbdb`). Not proven with a live coworker on the keyed door |
| R2 | Slack answers arrive | The reply carries the sentence that answers; a bot's card says what its Slack app is missing; a report that did not post is not recorded as sent | Done in code, proven on captured real streams (`650cf747`). A live Slack DM proof waits on deploy |
| R3 | An answer honours definitions | The metric the question names is the one read; an asserted unit is tested; an empty period and an unreadable source are said | Done (`65812413`), proven in the UI on the fallback model. To be re-verified on the main model |
| R4 | One answer in every place | The person's clock reaches every door; each answer states its dates and the model that answered; a run opens where it was asked | Done (`75a7fb71`) |
| R5 | Close the feedback loops | Corrections reach the SQL writer on every path; stored examples are read or removed | Done (`eb5cdc2a`). A correction changes the SQL, proven in the UI (9.84% → 11.56%); the coworker's thumbs proven by test only |
| R6 | Monitors and automations that mean it | No re-alert on an unchanged value; a failed delivery marks the run failed | Done (`eed7c502`). The heartbeat that stops writing and the zero-row outcome are proven by test only |
| R7 | Buttons that do what they say | Canvas, SQL Editor, Sheets and App-editor controls whose effect did not match their label | Done (`d3bc7b9f`, `e55d0c73`). The Query Builder's relative times on a BigQuery TIMESTAMP and shared query tabs are left |
| R8 | Performance | One shared event stream; slow reads behind visible pages cached or precomputed | Done (`d64fa86c`). About half the rail's pages still take 2–5 s under load on one API process |
| R9 | Navigation for a newcomer | One "Needs you" list; one "Schedules & alerts" page; help on every rail label | Done (`732deb20`). The invite flow is proven by test only (sign-in was off on the test copy) |
| R10 | Coworker and web app as one product | What the coworker builds appears in the chat with a link; the same card look | Done (`15e8a9e3`). Skills in "/" reverses an earlier choice: the owner confirms |
| R10b | Trial: an outside memory server for the coworker | Time-boxed, after R5, on a scratch copy | Platform side done (`7ce89a44`): an off-by-default organisation setting. Hindsight's own numbers were not taken (its install did not finish on this network); the recommendation is to borrow two of its ideas natively and not adopt it now |
| R11 | Honest settings | Settings says when an environment variable decides; one number per word | Done (`241d5824`) |
| R12 | Docs match the code | FEATURES.md rewritten from the code; README, `.env.example` and the other guides corrected; citations of missing documents removed; `tests/unit/test_docs_name_real_things.py` | Done (`e9c9f84e`) |
| R13 | CI and hygiene | One macOS runner; unused dependencies removed; the banking package validates | Done (`b318ca61`). The macOS fix can only be confirmed on GitHub |
| R14 | Red team | promptfoo cases at the Ask door, recorded in the Evals suites, nightly once a key is added | Done (`e4573c6e`, `0ec88ab0`). 12 of 13 cases held after a person's identifiers were masked on every door |

### Open follow-ups

These are known limits of work already landed. Each is also stated beside its feature in FEATURES.md.

- **A model-written statement's period boundaries are not checked against the person's clock (R4).** A
  governed metric's period is bounded in the person's clock (seen on 2026-12-10: `'Asia/Calcutta'` boundaries);
  a statement the model writes itself may still bound on the source's timestamps as stored.
- **A Slack clarifying question does not carry the chosen reading back (R2).** The question and its
  readings are posted; the person asks again with the reading in their own words.
- **Live Slack DM proof of the reply fix is pending deploy (R2).** It was proven by replaying captured real
  streams through the bot's transport.
- **The cart-to-order metric's correction waits on the owner (R3).** The corrected statement is refused by
  the sane-range check at approval; the owner decides whether the range or the metric changes.
- **An Intel Mac cannot install (R13).** There is no torch wheel for it.
- **The red team covers the Ask door only, and recording a run needs the API stopped (R14).** The chat
  route and the Slack door are not yet attacked.
- **Citations outside the documents R12 could change.** Comments in `pramanyx/`, `web/` and
  `.github/workflows/`, and two documents R12 left alone (`docs/GLOSSARY.md`,
  `web/pramanyx-v2/INSTRUMENT.md`), still cite study documents and roadmap sections this repository does
  not hold (see above). R12 changed documents only; removing those is a code change.
- **Documented limits that are defects to fix.** FEATURES.md states these beside their features: a
  receipt may list fewer guards than its stream reported; a stored chat turn's receipt cannot be found from
  the turn; the Briefing's Ask control is not pinned to the Briefing's schema or edition; Agent Ops does not
  say when tracing is not configured. (Three listed here before are settled: the summary-statistics export
  now says it is read here and sent nowhere; the governance feed's export says it exists only while the reason
  setting is on; the coworker's placeholder no longer offers "@ files".)
