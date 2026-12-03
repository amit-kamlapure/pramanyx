---
name: building-apps
description: Building an app on the person's data — a dashboard, an explorer, a planner, an interactive view — or changing one they have. Use when they ask you to build, make, create or change an app, a dashboard or an interactive view (not a one-off answer, not a scheduled brief). Read before app_build.
user-invocable: false
metadata:
  reads-first: mcp__pramanyx__app_build
---

# Building an app

The platform's builder designs and writes the whole app for the person:

- it is drawn in the platform's own fonts, colours and Vega-Lite charts;
- every figure comes from the platform, as each reader may see it;
- it is tested in a browser before it is kept;
- it is the person's draft until they publish it from Apps, where they can inspect every part and ask for changes.

The tool is held back until a conversation needs it. When `app_build` is not in your list, call `more_tools` with the group `apps`.

## How to build one

1. When the request leaves the app's shape open (what it is for, what a reader decides with it, what they click), ask once, briefly,
   or propose its shape in two or three lines and go ahead when they agree.
2. Call `app_build` once. Pass the person's own words, with anything you settled together. It takes minutes.
3. Tell them in one or two sentences what it shows and that it is in Apps under its name. If its test found something it could not
   fix, say what.

To change an app they have, call `app_build` with its `app_id` and what to change. To change one part of it, also pass that part's
`block`.

Never compose an app's figures yourself, and never paste one into the conversation.
