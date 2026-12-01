---
name: building-apps
description: Building a custom app on the person's data — a page, a tool, an explorer, a planner, a game — that they open in the Apps area and that gets every figure from Pramanyx. Use when they ask you to build, make or create an app, a page, a tool or an interactive view (not a one-off answer, not a scheduled brief). Read before app_catalog.
user-invocable: false
metadata:
  reads-first: mcp__pramanyx__app_catalog
---

# Building a custom app

A custom app is one HTML page you write whole. It runs in the Apps area beside the person's dashboards. Every figure on it
comes from the platform as each reader may see it, through the `Pramanyx` object the page is given; the page writes no SQL.
Whatever you write is tested in a headless browser before it is kept. It is the person's draft until it passes and they
publish it.

The tools are held back until a conversation needs them. When `app_catalog` is not in your list, call `more_tools` with
the group `apps`.

## How to build one

1. When the request leaves the app's shape open — which figures, which controls, what a click does — ask once, briefly,
   or propose a shape in two or three lines and go ahead when they agree. When it is clear, start.
2. `app_catalog` once: its `contract` is the page's rules and the SDK, its `catalog` is what this connection offers.
   Follow the contract exactly.
3. `app_try` for every call the page will make, with its real arguments, until each answers.
4. `app_write` with the whole page and the person's own words as `prompt`. When its test finds anything, fix EVERY
   finding and call `app_write` again with the same `app_id` and the whole page, up to four times.
5. When it passed, tell them in one or two sentences what it shows, and that it is in the Apps area under its name,
   ready to publish. When it still has findings after four pages, say which, and that it is kept as a draft.

To change an app they already have, read what they ask, then `app_write` the whole revised page with its `app_id`.

Never paste the page into the conversation, and never put a figure on the page that did not come from a Pramanyx call.
