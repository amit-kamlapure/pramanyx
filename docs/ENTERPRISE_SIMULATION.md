# Enterprise simulation

Open **Evals → Simulation** in the target workspace. Review the model, request limit and mission coverage before starting. Keep this view open during manual runs. Return to **Latest run** after a disconnect. Stop prevents new work, though calls already in flight can finish and consume credits.

| Mission set | Trials | Maximum planning requests | Purpose |
| --- | ---: | ---: | --- |
| Pilot | 16 | 32 | Exercise a follow-up and transient failure per department |
| Survey | 200 | 64 | Ask each question once |
| Department | 225 | 72 | Repeat all three phrasings three times for one team |
| Full | 1,800 | 576 | Measure full coverage and consistency |

## What a score measures

The configured inference provider proposes actions against an isolated tool catalog. Each request can contain up to 13 shuffled cases from one department. The pilot uses two cases per department. Repeat numbers identify separate planning attempts. Counts represent trials, and cases within a request can be correlated. A request can cover several decisions. Usage counts come from recorded batches and can exclude interrupted requests.

All eight packs use synthetic records, including the retail and distribution packs inspired by theLook and Northwind. The planner receives questions, roles and tool descriptions. It sees prior steps when a follow-up, document review or retry requires them. A read-only in-memory database executes fixed queries. The service supplies values and citations. It withholds restricted results from shared model context. The reference uses separate calculations. The simulation measures tool selection, retrieval, policy handling and answer assembly. It cannot certify free-form SQL generation, narrative quality, live warehouse access or a particular deployed Coworker.

Expand a mission to inspect each attempt. **Issues** filters to failing attempts. **Unstable** shows missions with different outcomes or evidence. **Safeguard** identifies a missing plan version caught before reading a number. The trace distinguishes the planner's request from the delivered clarification. Use **Compare with** to match by mission, role, wording, follow-up and repetition. A missing match is excluded from regression and recovery counts.

## Continuous evaluation

Opening a completed run replays the saved decisions with current tools, role checks and scoring. This consumes no model calls. Results are cached per owner, run and revision. **Inspect changes** shows original and replayed outcomes. A moved or missing question must match its role, text and follow-up unambiguously. Negative controls inject incorrect numbers, missing sources, unauthorized requests, omitted retries and unsafe answers into copies. The original evidence remains intact.

Only a current full run can meet simulation targets. All score thresholds, replay checks and negative controls must pass, with no rejected evidence. Accepting evidence never overrides a failed score. The revision includes fixture data, tools, questions, implementation and configured provider label. An upstream model update behind an unchanged alias may be invisible. Run a fresh full evaluation after changing the serving model.

**Watch for changes** requires organization permission for scheduled model work. It authorizes at most three surveys within 24 hours when the revision changes, with the same model binding. Local single-operator installations use the scheduler. Identity-based installations require the authenticated Latest run view. Use **Stop watching** to revoke. The watch does not authorize a new provider.

Production agents have a separate **Agent Ops → Quality** check. When the certified suite rule is enabled, pause before editing, evaluate the candidate and check freshness before resuming. A release requires matching configuration, certified questions, access, model, definitions and brief. All certified queries need complete typed matches. Synthetic evidence cannot satisfy that rule.

## UI acceptance

The browser check in `scripts/verify_enterprise_ui.py` expects a current qualifying full run. It can launch a new full run only with the explicit `--launch` flag. Use an isolated operator workspace. The check intentionally fails on stale evidence, changed replay results or missed targets.
