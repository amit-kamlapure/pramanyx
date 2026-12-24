# Coworker Collab

Open Coworker → Collab. Existing links with `view=channels` still work.
Use the round arrow on the divider to hide or show Team messages. Drag the divider
to resize the list. On narrow screens use **Show list** to open the drawer. Collapsing the main navigation keeps the icons and labels available in every Coworker view.
Both desktop preferences stay in this browser. On narrow
screens the list opens over the room. Ask Coworker opens an independent assistant.
The assistant does not receive the team's messages automatically.

## What Buzz does

Pramanyx remains responsible for identity, history, files, access and approvals.
Buzz provides live update notifications for open rooms. Keeping the product's
existing reader and writer paths lets a change in membership take effect without
maintaining a second directory. A relay event cannot authorize a review.

After a successful write, the API sends a signed kind 9 event to a private service
group. The encrypted content identifies the scope to refresh. No post, filename
or attachment travels through Buzz. The relay can see timing, volume, the service
public key and the group ID. The subscriber checks the signature, group, age and
event ID before waking listeners. Browsers then request an authorized read.
A failed read hides the room. With no relay, open Collab rooms reconcile every
eight seconds while visible. The conversation list refreshes every 15 seconds.
Missing a notification never causes a retry of the original write.

## Local setup

Use a dedicated [Buzz installation](https://github.com/block/buzz/tree/main/deploy/compose)
with a private group and delegated service authentication. The local pilot uses
Buzz 0.3.0, a loopback-only listener and a single API process. Do not expose
the relay, its backing services or the API to the public network.

1. Keep the relay owner's hex private key outside the checkout in an owner-only
   file. Provision from a trusted operator account with the project dependencies.
2. Run the following with the correct loopback port and new private output path.

```sh
.venv/bin/python scripts/setup_coworker_buzz.py ws://127.0.0.1:18086 /private/path/owner.key /private/path/service.json
```

3. The script creates a group, adds a service identity and checks delivery before
   writing the file. Give the API only the service file. Set
   `PRAMANYX_BUZZ_CONFIG` to its absolute path and restart the API.
   Look for “Coworker live channel subscription connected” in the API log.
4. Replace the service file before the printed 90-day delegation deadline.
   Provision to a new path, switch the API to it, verify delivery and retire the
   previous identity and group on the relay. Keep service files out of logs and Git.
5. To revert to periodic refresh, unset the configuration and restart the API.
   The message history remains in Pramanyx.

## Verification and limits

Use disposable training environments. The browser tests create persistent test
messages and missions. Do not point them at a production workspace.

- `scripts/verify_buzz_ui.py OUTPUT` checks theLook and Northwind in two browser
  sessions, including a live wake-up, downloads, replies, pins, search and layout.
- `scripts/verify_coworker_channels_ui.py OUTPUT --approvals` checks mission links,
  unread markers, approvals, handoffs, refresh and connection separation.
- `scripts/verify_identity_ui.py --channels --screenshots NEW_DIRECTORY` checks
  signed direct and group conversations with a disposable identity provider.
- Private messages require active directory users. Attachment types are limited
  to PDF, PNG, JPEG, text, CSV, Markdown and JSON up to 2 MiB. Activity shows
  up to 50 recent matching entries per room. Saved markers are browser-local.
  Audio and video calls and external chat synchronization are outside this pilot.
  Hosted relays and multiple API workers still require separate validation.
