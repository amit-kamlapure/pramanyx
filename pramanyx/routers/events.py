"""K2 — the Event Spine's UI face: one SSE channel over the kernel journal.

Replaces the frontend's seven independent polling loops (ChatPanel 500ms,
Briefing 3s, ExplorationBadge 10s, DomainIntel 10s, ExplorationPanel 12s,
ActivityLog, SystemPanel) with pushes: panels subscribe once and refetch when a
relevant event lands. Polling survives client-side only as a slow degraded
fallback.

The stream tails the ledger's append-only events table (indexed `seq > ?`
query, microseconds on SQLite) — deliberately simple and crash-proof rather
than an in-process pub/sub: the journal IS the source of truth, so a dropped
connection resumes from `since_seq` with zero loss.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from pramanyx.kernel.ledger import Ledger
from pramanyx.security.authz import (
    connection_owner_guard, get_principal, require_identity_enabled, resolve_principal,
)

logger = logging.getLogger(__name__)
#: DATA-06 — every connection a door of this router names belongs to the caller's org (identity on).
router = APIRouter(dependencies=[Depends(connection_owner_guard)])

_POLL_SECONDS = 1.0          # journal tail cadence (server-side, indexed query)
_POLL_IDLE_MAX = 5.0         # …backed off to this while the journal stays quiet
_HEARTBEAT_SECONDS = 25.0    # SSE comment keep-alive

#: How long one stream may run before closing itself so the client reconnects.
#:
#: `while True` with `is_disconnected()` as the only exit assumes a server that can
#: hold a socket indefinitely. On serverless it cannot: the platform kills the
#: invocation at its `maxDuration` (300s on the Vercel deployment this was measured on,
#: whose config was removed 2026-09-23 when that deployment was deleted — the BOUND stays,
#: because it is about serverless in general and the code still detects it) and logs a
#: Runtime Timeout —
#: 19 of them in one measured 30-minute window, each burning a full 300s slot and
#: ~300 journal reads. Closing FIRST turns a platform error into an ordinary
#: reconnect, which EventSource does on its own.
#:
#: 0 disables the bound — a long-lived self-hosted server should keep its stream.
_MAX_STREAM_SECONDS = float(
    os.getenv("PRAMANYX_SSE_MAX_SECONDS", "").strip()
    or (240.0 if os.getenv("VERCEL") else 0.0)
)


def _caller(request: Request):
    if not require_identity_enabled():
        return None
    principal = get_principal(request)
    if not principal or not principal.org_id:
        raise HTTPException(401, "Sign in to view activity.")
    return principal


def _signal(event: dict) -> dict:
    """Signed-in clients refetch details through the authorized resource."""
    kind = str(event.get("kind") or "")
    if kind not in {"node.span", "job.state", "monitor.alert"}:
        family = kind.partition(".")[0]
        kind = family + ".changed" if family in {
            "exploration", "investigation", "inquiry", "outcome", "birth", "eval", "job"
        } else "activity.changed"
    return {"seq": event["seq"], "at": event["at"], "kind": kind, "conn_id": None,
            "canvas_id": None, "job_id": None, "payload": None}


@router.get("/events/recent")
def recent_events(
    request: Request,
    conn_id: Optional[str] = None,
    kind: Optional[str] = None,
    since_seq: Optional[int] = None,
    limit: int = 100,
):
    """Recent journal events, newest first — initial state + debugging."""
    caller = _caller(request)
    rows = Ledger.default().events(
        kind=kind, conn_id=conn_id, since_seq=since_seq, limit=max(1, min(int(limit), 500)),
        org_id=caller.org_id if caller else None,
    )
    return [_signal(row) for row in rows] if caller else rows


@router.get("/events/stream")
async def stream_events(request: Request, conn_id: Optional[str] = None, since_seq: int = 0):
    """SSE stream of kernel events. `conn_id` scopes to one connection (events
    with no conn_id — e.g. api.started — always pass). `since_seq` resumes
    after a dropped connection without losing events."""
    caller = _caller(request)
    org = caller.org_id if caller else None
    led = Ledger.default()

    async def _gen():
        # How many live streams this API holds, in `/dev/stats` (`events.stream.opened` − `.closed`): a browser shares
        # one across all its tabs (web/lib/events.ts, R8), so more than one per browser is a client that does not.
        from pramanyx.stats import stats
        stats.inc("events.stream.opened")
        try:
            async for chunk in _tail():
                yield chunk
        finally:
            stats.inc("events.stream.closed")

    async def _tail():
        started = time.monotonic()
        last = int(since_seq)
        # A browser reconnecting sends the id of the last event it SAW. Honour it:
        # EventSource replays from the URL's original `since_seq` otherwise, so a
        # long session re-sent everything from where it first connected and leant on
        # the client to dedupe. `id:` below is what makes the header arrive.
        resume = (request.headers.get("last-event-id") or "").strip()
        if resume.isdigit():
            last = max(last, int(resume))
        if last == 0:
            # Start at the journal head — the client wants new events, not history.
            head = await asyncio.to_thread(led.events, org_id=org, limit=1)
            last = head[0]["seq"] if head else 0
        yield f"data: {json.dumps({'kind': 'stream.open', 'seq': last})}\n\n"
        poll = _POLL_SECONDS
        beat = time.monotonic()
        while True:
            if await request.is_disconnected():
                return
            if _MAX_STREAM_SECONDS and time.monotonic() - started >= _MAX_STREAM_SECONDS:
                # A COMMENT, not an event: comments never reach subscribers, so
                # cycling stays invisible to every consumer of the bus. EventSource
                # sees the close and reconnects with Last-Event-ID by itself.
                yield ": cycling\n\n"
                return
            try:
                # A socket can outlast a logout, suspension or expired credential.
                if caller and await asyncio.to_thread(resolve_principal, request) != caller:
                    return
                rows = await asyncio.to_thread(
                    led.events, since_seq=last, org_id=org, limit=200, oldest_page=True
                )
            except Exception:
                logger.warning("event stream: journal read failed", exc_info=True)
                rows = []
            if rows:
                poll = 0 if len(rows) == 200 else _POLL_SECONDS
                for ev in reversed(rows):     # events() is newest-first
                    last = max(last, ev["seq"])
                    if conn_id and ev.get("conn_id") not in (None, conn_id):
                        continue
                    if caller:
                        ev = _signal(ev)
                    yield f"id: {ev['seq']}\ndata: {json.dumps(ev, default=str)}\n\n"
            else:
                # An idle journal was still read once a second per open stream. Back
                # off while nothing is happening; the next event costs at most one
                # extra interval of latency.
                poll = min(max(_POLL_SECONDS, poll * 1.5), _POLL_IDLE_MAX)
            now = time.monotonic()
            if now - beat >= _HEARTBEAT_SECONDS:
                beat = now
                yield ": keep-alive\n\n"
            await asyncio.sleep(poll)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
