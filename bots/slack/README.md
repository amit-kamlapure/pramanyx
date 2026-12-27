# Pramanyx in Slack

A deliberately thin TypeScript transport that puts `@pramanyx` in a Slack thread.
The loop, the guards, tenancy and metering all stay in the Python API; this
process carries a question in and streams the governed answer — with its
progress, its chart and its table — back out.

```
@pramanyx why did revenue dip?
        │
        ├─ POST /ask (depth "auto", session_id = the Slack thread id)
        │     └─ SSE frames ──► task cards as they happen + the answer's text, once, at the end
        ├─ POST /charts/slack ──► native chart or /charts/png fallback
        └─ the thread gets: the answer · the chart · the table or its CSV · a link back
```

## Charts and private briefings

The server projects the plotted fields from the resolved Vega chart into
[Slack's chart block](https://docs.slack.dev/reference/block-kit/blocks/data-visualization-block/).
It keeps a private Vega image for incompatible forms, incomplete series or
oversized grids. An ambiguous send is never retried. Slack controls inline width.

In a linked one-to-one DM send `weekly briefing` or `weekly briefing ending YYYY-MM-DD`.
Use **Explore filters** to compare periods, choose a metric or break down a result.
Acquisition channel and country filter revenue and session conversion. Filtered
cards withhold gross margin. Toggle controls and ask saved follow-ups without
querying the warehouse. Open in Pramanyx reads the same authorized revision.

## What it needs from your Slack app

**Since RC-5 the app is made from the manifest Pramanyx renders** (`GET
/slack-bots/manifest`, or the Slack door on an agent's Create flow / Integrations
→ Slack), and since AO-2c that manifest is complete: agent mode (Slack's Agents &
AI Apps — the legacy assistant view closed to new apps on 2026-08-20 and retires
in February 2027), every scope below, Socket Mode, and the agent-mode events. An
app made from it needs none of the hand steps that used to follow. With one
configuration token (AO-2d) Pramanyx creates the app in Slack itself; what stays
by hand is the install (a button on an HTTPS deployment) and the app-level
token, which Slack offers no API for.

The surfaces, and what each needs — all of it in the rendered manifest:

| Surface | Needs | Without it |
|---|---|---|
| Streamed answer, threading, follow-ups | the base scopes | works |
| Progress cards during a deep run | agent mode + `assistant:write` | silently absent; answer still arrives |
| Native stop button → server-side cancel | agent mode + `assistant:write` | no stop button exists |
| Chart PNG and CSV attachments | `files:write` | the upload fails; the inline table still posts |
| Inline table, deep link | the base scopes | works |
| "That's wrong" in an answer's thread, recorded as a correction | the `message.channels` event (in the manifest since 2026-10-04; `channels:history` already was) | a reply that names no one never arrives, and a correction counts only as ❌ or a mention (an app created before that date: add `message.channels` under Event Subscriptions → Subscribe to bot events and reinstall). Slack then sends the bot every message in the public channels it has joined; it acts only inside a thread it has answered, and there only on a mention or a reply that opens by saying the answer is wrong |
| The asker's name on a verdict or a note | `users:read` | the Slack user id stands in, and the log says "Could not fetch user info … missing_scope" per message (an app created before this scope was in the manifest: add it under OAuth & Permissions and reinstall) |

**Only for an app created before 2026-10-03 from the old manifest**, at
[api.slack.com/apps](https://api.slack.com/apps):

1. **OAuth & Permissions → Bot Token Scopes** — add `assistant:write` and
   `files:write` to what is already there.
2. **Agents & AI Apps** — enable it. This is one-way: Pramanyx's record follows
   (`agent_view`), and refuses to be switched back, because Slack will not.
3. **Event Subscriptions → Subscribe to bot events** — add `app_home_opened`,
   `app_context_changed`, `agent_session_stopped`, `agent_session_title_changed`
   alongside the existing `app_mention` and `message.*` events.
4. **Reinstall the app to the workspace.** Scope changes do not take effect
   until you do, and this is the step that is easy to skip.
5. Single-bot mode only (the three `SLACK_*` vars): set `SLACK_AGENT_VIEW=1` in
   `.env.local`. A bot read from Pramanyx's registry carries the mode on its record.

To check what the installed token actually has:

```bash
curl -sD- -o/dev/null -X POST https://slack.com/api/auth.test -H "Authorization: Bearer $SLACK_BOT_TOKEN" | grep -i x-oauth-scopes
```

## Configuration

Copy `.env.local.example` to `.env.local` and fill it in.

| Variable | Purpose |
|---|---|
| `SLACK_BOT_TOKEN` | `xoxb-…`, from OAuth & Permissions |
| `SLACK_APP_TOKEN` | `xapp-…` with `connections:write`, for Socket Mode |
| `SLACK_SIGNING_SECRET` | from Basic Information |
| `SLACK_AGENT_VIEW` | `1` once the app is in Agents & AI Apps mode. Left off, the adapter uses the legacy compatibility path. Turning it on against an app that is NOT in agent mode makes `stopStream` send a parameter that app cannot accept, which costs the final message of every answer — hence a flag, not a default. |
| `PRAMANYX_MANAGED_BY_API` | Set by the API's host (`pramanyx/slackbots/managed.py`), never by hand. Managed, the process stays up with ZERO bots and picks the first one up on the next reconcile, and its output goes to `<PRAMANYX_SLACKBOTS_DIR>/supervisor.log`; standalone, a run with no bots says so and exits. |
| `SLACK_REHEARSE` | Single-bot mode only (registry bots read `rehearse` off their row). `1` answers a channel mention in the asker's DM first — the DM says where it was asked and what the reactions do; their ✅ there posts the answer in the channel thread (and records the accept), ❌ drops it, once. The channel gets an ephemeral note to the asker and nothing public. A mention already in a DM is answered in place. Rehearsals persist beside the turn maps (`.pramanyx-turns.<bot>.rehearsals.json`), so a ✅ after a restart still promotes. |
| `PRAMANYX_API_URL` | defaults to `http://127.0.0.1:8000` |
| `PRAMANYX_RUNTIME_KEY` | **required for the multi-bot supervisor.** `GET /slack-bots/runtime` is the one route that returns raw `xoxb-`/`xapp-` tokens, so it refuses an unauthenticated caller. Generate the key in the app — **Integrations → Slack → Supervisor key** — and paste the line it gives you here. Single-bot mode (the three `SLACK_*` vars above) does not read that route and needs no key. |
| `PRAMANYX_API_KEY` | when the API requires one org-wide. It also satisfies the runtime route, so a deployment that already sets it needs no separate runtime key. |
| `PRAMANYX_CONNECTION_ID` | which connection to answer from; defaults to `workspace` |
| `PRAMANYX_WEB_URL` | not read by this process: an answer in a thread carries no link back (the user, 2026-09-23). It is the **API's** setting — where "Open in Pramanyx" under a scheduled report, an alert or an export points — and `scripts/restart_api.py` and `pramanyx up` set it for a local install. The API's host passes it on to this process unchanged. |
| `LOG_LEVEL` | `debug` shows every incoming envelope, and the adapter's own streaming decisions ("using fallback stream — …"). The difference between "Slack never sent the event" and "it arrived and nothing matched" is invisible at `info`. |

## Running

For the API-managed listener, install dependencies with `npm ci` in `bots/slack`.
Start the API and check **Integrations → Slack** for a fresh heartbeat. Use
the standalone command below only when the managed listener is off. Two
listeners for the same app cannot share an in-memory conversation queue.

```bash
npm install
npm run dev
```

After every reconcile (30 s by default) the supervisor POSTs a heartbeat to
`/slack-bots/runtime/heartbeat` — which bots it has open, which failed to start, and
how often it reconciles — with the same key the registry read uses. That is what the
bot card in **Integrations → Slack** and the agent's Map read: *listening since …*
when a beat arrived within three reconcile intervals, otherwise *not listening* with
the command above. A heartbeat that cannot be delivered never stops a socket; the
process logs the change of state once and the card says so until it lands.

Socket Mode connects **out** to Slack over a WebSocket, so there is no public
URL, tunnel, or webhook endpoint to expose.

## Tests

```bash
npm test
```

Hermetic — no Slack workspace, no Pramanyx API. The seam test drives the real
Chat pipeline (mention detection, threading, post streaming) against a mock
adapter, so it fails if the handler is unplugged rather than only if the
transport misparses. The chart route tests exercise the bundled Vega resolver.

## Layout

| File | What it owns |
|---|---|
| `src/pramanyx.ts` | one `/ask` turn → an `AsyncIterable` of prose and cards; artifacts out; cancel on abandon |
| `src/progress.ts` | Pramanyx's progress frames → Slack `task_update` cards |
| `src/artifacts.ts` | the grid → an inline table, a CSV, or both; the deep link |
| `src/chart.ts` | Native Slack block delivery and Vega PNG fallback |
| `src/bot.ts` | mention in, answer out, exhibits after |
| `src/index.ts` | the Socket Mode entrypoint |

## Conversation handling

**Follow-ups wait for the previous answer in the same thread.** The SDK's
concurrent strategy with one slot per thread preserves separate questions
while other threads continue. Its default busy-thread behavior drops messages
and its queue strategy can combine several messages into one turn. The queue
lives in the listener process. The saved turn map retains posted answer
references across restarts, but cannot replay a question still in memory.

**Pramanyx text frames are REPLACE-semantic, and a later one may say a different text.**
Every `headline` / `*_delta` / `narrative` frame carries the whole text, and the quick
path opens with the TITLE of what it compiled ("Order count (from 2026-11-01 up to
2026-12-01)"), streams a draft body, and only then settles the sentence that answers
("We had 7,581 orders last month."). A Slack message only grows, so `src/pramanyx.ts`
keeps the text as it settles (last one wins) and says it ONCE, at the turn's end, from
the folded answer (the `envelope` frame) — while the task cards stream as the work
happens. Until 2026-12-08 text was appended as it arrived and the title was the reply:
for a one-figure answer, the whole of it. `src/captured.test.ts` replays the real
streams that showed it; append text as it arrives again and those tests fail.

**A reply that cannot be posted says so.** When the streamed post fails, the answer is
posted again as an ordinary message; when that fails too, the thread is told it could
not be posted and why; a turn that ends with nothing to post, or whose connection was
cut, says that. Each is logged as an error (`[slack-bot] …`).

**A stopped run must be cancelled, not just dropped.** Since FL-1 detached
producers from their viewers, closing the SSE connection no longer stops the
work — it only stops anyone watching it spend. The transport posts to
`/investigations/{id}/cancel` when it is abandoned mid-run.
