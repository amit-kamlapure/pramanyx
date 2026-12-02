"""Builds that outlive the page that asked for them (Arc CA, 2026-12-02).

Live that day: a person asked for a change to one block of an app, the tab reloaded, the stream closed — and the change
stopped there, because a build was tied to the stream that told it. A change a person asked for is theirs until it is done
or they stop it. So a build runs in a thread of its own, as the person who asked (their identity and row policies), its
frames kept here; a stream only reports them, and a page that comes back asks whether its app is being changed and picks
the frames up where they are. Stop is an act of its own (`stop`), never a side effect of leaving.

Held in this process: a restart of the API ends what is running, and the app keeps whatever version was last kept.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable, Optional

#: A finished build is remembered this long, so a page that comes back still hears how it ended.
KEEP_DONE_S = 30 * 60.0


@dataclass
class Running:
    build_id: str
    connection_id: str
    owner: str
    app_id: str
    target: str
    started: float = field(default_factory=time.monotonic)
    frames: list[dict] = field(default_factory=list)
    done: bool = False
    ended: float = 0.0
    result: Optional[dict] = None
    stop: threading.Event = field(default_factory=threading.Event)

    def said(self) -> dict:
        return {"build_id": self.build_id, "app_id": self.app_id, "target": self.target, "running": not self.done,
                "frames": self.frames[-60:], "result": self.result}


_lock = threading.Lock()
_builds: dict[str, Running] = {}


def _tidy() -> None:
    now = time.monotonic()
    for k in [k for k, b in _builds.items() if b.done and now - b.ended > KEEP_DONE_S]:
        _builds.pop(k, None)


def of_app(connection_id: str, owner: str, app_id: str) -> Optional[Running]:
    """The build running on this person's app, or the last one that ended a little while ago."""
    with _lock:
        _tidy()
        found = [b for b in _builds.values() if b.connection_id == connection_id and b.owner == owner and b.app_id == app_id]
    return max(found, key=lambda b: b.started) if found else None


def get(build_id: str) -> Optional[Running]:
    with _lock:
        return _builds.get(build_id)


def start(connection_id: str, owner: str, app_id: str, target: str,
          run: Callable[[Callable[[dict], None], threading.Event], dict]) -> Running:
    """Start ``run(hear, stop)`` in a thread of its own, as the caller — or hand back the one already running on this app."""
    if app_id:
        live = of_app(connection_id, owner, app_id)
        if live is not None and not live.done:
            return live
    b = Running(build_id=uuid.uuid4().hex[:12], connection_id=connection_id, owner=owner, app_id=app_id, target=target)
    asker = contextvars.copy_context()

    def hear(frame: dict) -> None:
        if frame.get("app_id") and not b.app_id:
            b.app_id = str(frame["app_id"])            # a new app is named by its first kept version
        b.frames.append(frame)

    def work() -> None:
        try:
            b.result = run(hear, b.stop)
            if (b.result or {}).get("app_id") and not b.app_id:
                b.app_id = str(b.result["app_id"])
        except Exception as exc:  # noqa: BLE001 — said to whoever is listening, and logged
            from pramanyx.kernel.errors import tolerate
            tolerate(exc, "an app's build failed before it finished", counter="apps.build.failed", conn_id=connection_id)
            b.frames.append({"type": "failed", "sentences": [f"The build stopped before it finished: {type(exc).__name__}."]})
        finally:
            b.done, b.ended = True, time.monotonic()
            b.frames.append({"type": "done", "result": b.result or {"built": False, "app_id": b.app_id}})

    with _lock:
        _tidy()
        _builds[b.build_id] = b
    threading.Thread(target=asker.run, args=(work,), daemon=True, name=f"app-build-{b.build_id}").start()
    return b


async def told(b: Running, *, since: int = 0) -> AsyncIterator[str]:
    """A build's frames as `data:` records from ``since``, until it is done. Leaving stops the telling, not the build."""
    yield f"data: {json.dumps({'type': 'build', 'build_id': b.build_id, 'app_id': b.app_id})}\n\n"
    i = since
    while True:
        while i < len(b.frames):
            yield f"data: {json.dumps(b.frames[i], default=str)}\n\n"
            i += 1
        if b.done and i >= len(b.frames):
            break
        await asyncio.sleep(0.4)
    yield 'data: {"type": "end"}\n\n'


def stop(b: Running) -> bool:
    """Stop a build at its next step, at the person's word. True when it was running."""
    if b.done:
        return False
    b.stop.set()
    return True


def said_now(b: Optional[Running]) -> dict[str, Any]:
    return b.said() if b is not None else {"running": False}
