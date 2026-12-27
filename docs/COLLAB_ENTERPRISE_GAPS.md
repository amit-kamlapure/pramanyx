# Collab readiness for daily team messaging

26 December 2026 · Product and code review

A colleague who closes Slack needs to be able to resume a discussion, trust the unread count, find an older decision and correct a mistake. The biggest daily-use gap is reliable continuity across devices. The biggest rollout gap is managing who can see, retain and share conversations independently of the underlying data.

This review covers the local product, its application code and public Slack and Teams references. No customer enterprise tenant, external guest or mobile push service was exercised. “Missing” below means no end-to-end Collab path was identified. Platform-wide identity, data permissions and query auditing already exist.

## Phase 6 private pilot · 27 December 2026

The table below records the original gaps. These changes supersede the corresponding rows for this pilot.

- **Coworker home** opens from the logo and preserves the workspace and connection. New chat, the existing composer, prompt suggestions, Recent and editable Pinned shortcuts share one screen. Home pins stay in that browser. The app switcher still opens Platform. Collab has one Back to chat action.
- **Search messages** covers accessible team channels, missions, private groups, DMs and analyst conversations on this connection. Search visible message text and filenames, restrict by sender, room and inclusive UTC dates, or filter to files, evidence, followed threads and saved messages. Open message focuses the exact reply. A page has 40 results. Authorization is evaluated on every request. This scans the scoped discussion views, subject to the existing 500-mission and 5,000-record limits. Large deployments still need indexing and load tests.
- **Catch up** shows unread incoming messages. Mute a room from its details and follow individual threads with the bell to keep those exceptions in catch-up. Read positions advance monotonically. A partial read can resume at the next unread message. Opening one focused thread does not clear the entire room. New saves, follows, mutes and read positions are encrypted per reader on the server. Legacy browser-only bookmarks remain local. A reconnect fetches fresh authorized content and never replays a send.
- **Corrections** preserve the message ID, replies and previous wording. Authors can edit their own plain messages. In an analyst DM, Revise as a follow-up starts a draft and retains the original question, evidence and answer. A changed version blocks stale saves.
- **Posting policy** is in Details for owners of named team channels and private groups of three or more. Options include open, owner-only and archived. The policy is enforced where messages are stored, including agent and scheduled posts. General remains a shared default. Private group membership is checked on every open. Matching job roles alone never authorize access across individual object-policy partitions.

### Verification and limits

A private follow-up in The Look Analyst returned the same daily maximum as the saved briefing. On a 390 × 844 browser viewport, Catch up → Saved → Open message focused the answer. After a second local API restart the answer, bookmark, follow and read position remained available. Searching the exact question found one result. The temporary bookmark and follow were then removed. The question and answer remain in the private thread.

Isolated tests covered concurrent replies by two authors in a three-person group, authorship, stale edits, posting rules, read positions arriving out of order, access changes and offline recovery. No Slack or shared team messages were sent. A phone-sized viewport and separate test sessions do not establish physical-device delivery or real-team adoption. No adoption tracking was enabled. Native push, guests, calling, compliance retention, moderation workflows and large-scale rollout remain outside this pilot.

## What to preserve

- A private Slack handoff brings the chosen answer into a private analyst conversation. Sharing requires a reviewed destination and either a restricted link or a reviewed snapshot. Keep that separation for every new feature. [Handoff and verification](SLACK_ANALYTICS_REVIEW.md)
- [Channels](../web/app/coworker/Channels.tsx) and the [conversation rail](../web/app/coworker/ChannelRail.tsx) already expose previews, unread filters, focused replies and activity. [Messages](../web/components/missions/ChannelMessages.tsx) support reactions, links, saved items, pins and evidence. [Team channels](../pramanyx/record/mission_review.py) are scoped by workspace, connection and policy.
- [Private chats](../pramanyx/record/private_channels.py) support people and groups with active identity and eligibility checks. Local analyst DMs use a separate [agent path](../pramanyx/record/collab_agents.py). A successful local analyst DM does not establish multi-user isolation.

## Priorities and proof of completion

| Priority | Current boundary and customer impact | Acceptance check | Reference |
|---|---|---|---|
| 1 · Return on another device | [Read positions](../web/components/missions/channelState.ts) and [saved IDs](../web/components/missions/ChannelMessages.tsx) live in browser storage. Drafts live in a mounted directory map. Another device can disagree about what is new. | Read to the middle of a busy room. A second device lands on the first unread after restart. Two devices cannot move the cursor backwards by accident. Keep drafts private, clear revoked content and deduplicate retries. | [Slack drafts and scheduling](https://slack.com/help/articles/201457107-Send-schedule-and-draft-messages) |
| 2 · Get the right interruption | [Activity](../pramanyx/record/mission_review.py) and [inbox mentions](../pramanyx/routers/needs_you.py) exist. Missing user-controlled thread following, room mute, quiet hours and reliable offline delivery. | Follow a thread, mute the room, set quiet hours and reconnect. One permitted alert arrives per eligible reply. No content leaks through push previews after revocation. | [Slack notifications](https://slack.com/help/articles/201355156-Configure-your-Slack-notifications) and [threads](https://slack.com/help/articles/115000769927-Use-threads-to-organize-discussions) |
| 3 · Find the earlier answer | [Search](../web/components/missions/ChannelMessages.tsx) matches loaded posts, quoted phrases, sender and filenames. It lacks one paginated query across authorized chat history with date, room, author, attachment and evidence filters. | Search an old decision, jump into context and find the exact receipt. After membership changes, titles, snippets, counts and cached links must respect access. | [Slack search](https://slack.com/help/articles/202528808-Search-in-Slack-Search-in-Slack-) |
| 4 · Correct and moderate | [Post operations](../pramanyx/record/mission_review.py) support messages, reactions, pins and handoffs. Missing author corrections with history, policy-controlled removal, reporting, moderator review and send later. | Correct a message without changing referenced evidence. Preserve replies, surface edits, enforce author and moderator rules, and recheck permissions at scheduled send. | [Teams messaging policies](https://learn.microsoft.com/en-us/microsoftteams/messaging-policies-in-teams) |
| 5 · Run many teams | Team readership follows connection access. Private chats have a defined participant list. Missing a full channel lifecycle with owners, private membership, invitations, archival and guest expiration. | Invite a person to discuss a topic without implicitly granting warehouse access. Revoke access mid-session. Test notifications, attachments, links and search as each participant. | [Slack external channels](https://slack.com/help/articles/360035092414-Use-Slack-Connect-to-work-with-other-companies-in-channels) |
| 6 · Govern records | A query audit trail and encrypted discussion records do not establish message retention rules, preservation holds, discovery export or sensitive-content controls. | Before regulated rollout, test a policy expiry and a held conversation with attachments, edits and exports. Audit every administrative action. | [Slack retention](https://slack.com/help/articles/203457187-Customize-data-retention-in-Slack) and [legal holds](https://slack.com/help/articles/4401830811795-Create-and-manage-legal-holds/1000) |
| 7 · Replace side trips | [Uploads](../pramanyx/record/mission_review.py) support selected types up to 2 MiB. Missing shared file browsing, availability, typing indicators, native mobile catch-up, live audio and screen sharing in a room. | Test a network interruption, a resumed upload, a device handoff and a call launched from a thread. Require permission checks on file previews. | [Slack huddles](https://slack.com/help/articles/4402059015315-Use-huddles-in-Slack/) |

## How this fits the revised roadmap

These are proposed release checks for the agreed themes. They describe future work.

**Phase 4 · Collaborative analytical investigations.** A team can discuss one chart point with its filters, period, metric version and receipt intact. Let a person compare two specialists’ explanations side by side, distinguish measured contributions from hypotheses and reopen the investigation after a restart. The current [composer](../web/components/missions/MissionDiscussion.tsx) asks for one agent per question. Begin cross-device read state and thread following here.

**Phase 5 · Proactive intelligence and decision workflows.** Route a monitored change into the relevant authorized thread. Link the evidence to an owner, decision, due date and follow-up measure in Business Fabric. Deduplicate repeat alerts and distinguish human approval from execution. Include quiet hours and verify the measured outcome after a restart.

**Phase 6 · Broader adoption and Slack replacement.** Pilot a real team using Collab as its daily home. Prioritize search, message corrections, channel ownership, mobile delivery and policy controls. Decide whether external channels and calling are required for each pilot. Track users who return directly to Collab after a Slack handoff, time to first team reply, missed or duplicate notifications and the share of decisions with a reviewed outcome. Count only consented, scoped events without message bodies.

Before calling a team migrated, test two people on two devices, two policy scopes, simultaneous replies, revoked membership, an offline interval and a service restart. Private analyst results must remain private unless explicitly shared. Include keyboard and screen-reader navigation through the unread boundary and the investigation.

## After Phases 4–6 · Databricks onboarding review

The read-only Chrome walkthrough covered Home, Catalog Explorer, SQL Editor, Query History, a saved lab query profile and a Genie agent. No queries were submitted or settings changed. The table defines the next comparative usability test. Compare equivalent tasks in the two products on the same viewport, starting on Home. Record the first visible action, clicks, backtracking, lost context, keyboard path and recovery from a mistake. Keep examples free of customer data.

| Task | Compare | Preserve in Pramanyx |
|---|---|---|
| Find a dataset and inspect a field | Sidebar grouping, global search, catalog tree, schema context, sample and column details | Semantic definitions, trust and ownership |
| Start a query, inspect results and return to it | New item placement, editor tabs, run controls, results layout, history links, empty states | Saved work, evidence links and visible execution context |
| Diagnose a slow query | History filters, detail drawer, operator search, zoom levels, time and row views, missing-profile explanation | Honest separation of captured measurements and unavailable telemetry |
| Move from a business question to an action | Entry points, charts, filters, sharing, permissions and return navigation | Private handoffs, interactive charts, evidence and accountable decision follow-up |

Classify each observation as keep, adopt, adapt or skip. Prefer the existing behavior when it requires less work or better protects scope. Verify changes with a Databricks-familiar newcomer by measuring first-attempt completion, time to a correct result and errors involving the wrong dataset or audience.

### Chrome observations and recommendations

| Decision | Observed path | Pramanyx action |
|---|---|---|
| Keep | Databricks Home shows learning cards above suggested and favorite resources. The agent also has its own home, history and question entry. | Keep the Coworker logo inside Coworker. Give returning users the question, Recent and Pinned first. Keep the explicit app switcher. |
| Adapt | Catalog → workspace → lab schema → orders took four selections. Overview had the qualified name, copy and favorite next to the title, fields below, and tabs for samples, permissions, history, lineage and quality. | Keep the catalog tree open while inspecting a field. Put the qualified name and copy alongside trust and ownership. Retain semantic context when opening the editor. |
| Keep | SQL Editor restored multiple tabs. Run and its menu were separate from warehouse, Schedule, Save, Share and version history. | Keep the visible connection, run limit, saved work and adjacent Query History. Avoid a second competing agent pane. |
| Adopt | From Home, Query History → duration → profile opened the graph. Rows changed the legend from 0–41 ms to 0–164 rows. The longest-operations list opened join 13 with 41 ms, 4 MB peak and 35 output rows. | Preserve the linked ranking and graph, operator search, zoom and fit. Prioritize date and duration filtering across history pages. Keep unmeasured metrics unavailable. Never substitute query peak memory for operator peak. |
| Adapt | Genie Agents → lab agent exposed example questions, file attachment and History. Monitor, Benchmark and Configure were separate controls. | Keep prompts short, nearby and specific to the connected data. Keep public sharing separate from private investigation. |
| Skip | Home placed streaks and course progress above recent work. One catalog navigation left Home visible after its URL changed. | Favor resuming work, a clear pending state and safe retry over gamification or leaving stale content under a new heading. |

These are walkthrough observations and design recommendations. They are not a timed onboarding study or a change to the SQL and catalog screens.
