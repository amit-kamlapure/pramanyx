---
name: building-apps
description: Building an app on the person's data — a dashboard, an explorer, an interactive view — that they open in Apps and can edit afterwards. Use when they ask you to build, make or create an app, a dashboard or an interactive view (not a one-off answer, not a scheduled brief). Read before app_build.
user-invocable: false
metadata:
  reads-first: mcp__pramanyx__app_build
---

# Building an app

An app is a dashboard the platform composes from its own components:

- figures;
- governed metric breakdowns;
- breakdowns that filter the page when clicked;
- charts;
- tables of objects;
- filters.

Every figure is read as each reader may see it, drawn in the platform's own style. The person can move, resize, change or add any part
of it afterwards in the builder. It is their draft until they publish it.

The tool is held back until a conversation needs it. When `app_build` is not in your list, call `more_tools` with the group `apps`.

## How to build one

1. When the request leaves the app's shape open (which figures, which breakdowns, what a reader filters by), ask once, briefly, or
   propose a shape in two or three lines and go ahead when they agree. When it is clear, start.
2. Call `app_build` once. Pass the person's own words, with anything you settled together. It takes minutes.
3. Tell them in one or two sentences what it shows, that it is in Apps under its name, and that they can edit any part of it there.
   If something they asked for could not be composed, say what, in their words.

To change an app they have, call `app_build` with its `app_id` and what to change.

Never compose an app's figures yourself, and never paste one into the conversation.
