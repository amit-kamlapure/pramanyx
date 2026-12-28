"""Clock the real queues in the disposable single-worker load fixture only.

Never installed in the product. All spans use the same monotonic clock. No
request content, identities, lane names or ticket keys leave this process.
"""
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import partial
from pathlib import Path
import json
import time

import anyio
from pramanyx.api import app as product
from pramanyx.db import admission
from pramanyx.routers import query

clock = time.monotonic_ns
current = ContextVar("load_probe", default=None)
admit = admission._admit
dispatch = anyio.to_thread.run_sync
run = query._query_run


@asynccontextmanager
async def observe_ticket(request, lane, limit, start):
    span = current.get()
    # This lab sets eight workspace slots and four personal slots.
    measured = span is not None and limit == 8 and span["surface"] == "sql"
    if measured:
        span["submitted"] = clock()
    async with admit(request, lane, limit, start) as ticket:
        if measured:
            span.update(started=clock(), ahead=ticket.ahead, active=ticket.simultaneous,
                        queued=ticket.queued, limit=ticket.limit)
        yield ticket
    if measured:
        with open("released.jsonl", "a") as stream:
            print(json.dumps([span["arrived"], clock()]), file=stream)


async def observe_sql(*args, **kwargs):
    try:
        return await run(*args, **kwargs)
    finally:
        span = current.get()
        if span is not None:
            span["finished"] = clock()


async def observe_worker(func, *args, **kwargs):
    span = current.get()
    target = func.func if isinstance(func, partial) else func
    name = getattr(target, "__qualname__", "")
    expected = {
        "history": "_history_page.<locals>.read",
        "coworker": "get_chat_session_messages",
        "backfill": "create_router.<locals>.rebuild",
    }
    if span is None or name != expected.get(span["surface"]):
        return await dispatch(func, *args, **kwargs)

    def measured(*values):
        span["started"] = clock()
        if span["surface"] == "backfill":
            Path("backfill.started").touch()
        try:
            return func(*values)
        finally:
            span["finished"] = clock()

    span["submitted"] = clock()
    return await dispatch(measured, *args, **kwargs)


admission._admit = observe_ticket
query._query_run = observe_sql
anyio.to_thread.run_sync = observe_worker


async def app(scope, receive, send):
    path = scope.get("path", "")
    if path == "/query/run":
        surface = "sql"
    elif path.startswith("/query/history/"):
        surface = "history"
    elif path.endswith("/messages"):
        surface = "coworker"
    elif path.endswith("/rebuild"):
        surface = "backfill"
    else:
        return await product(scope, receive, send)
    span = dict(surface=surface, arrived=clock())
    token = current.set(span)

    async def reply(message):
        if message["type"] == "http.response.start":
            span["responded"] = clock()
            message.setdefault("headers", []).append(
                (b"x-lab-span", json.dumps(span).encode("ascii"))
            )
        await send(message)

    try:
        await product(scope, receive, reply)
    finally:
        current.reset(token)
