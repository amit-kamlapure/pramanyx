"""Private live delivery for Coworker. Only encrypted refresh signals cross the relay.

One delegated service key per installation. Even an authenticated relay cannot
author a post, grant membership or approve a decision. A lost signal is repaired
by the next authorized read of the ledger, never by replaying a write.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from coincurve import PrivateKey
from cryptography.fernet import Fernet, InvalidToken
from websockets.asyncio.client import connect

logger = logging.getLogger(__name__)


class LocalConnection(connect):
    # Never follow a relay redirect with the signed challenge.
    def process_redirect(self, exc):
        return exc


def socket(url):
    if not re.fullmatch(r"ws://127\.0\.0\.1:[1-9]\d{0,4}", url) or int(url.rsplit(":", 1)[1]) > 65535:
        raise ValueError("Expected a dedicated loopback Buzz port")
    return LocalConnection(url, proxy=None, open_timeout=4, close_timeout=1, max_size=65536,
                           ping_interval=10, ping_timeout=5, compression=None)


def event_hash(pub, timestamp, kind, tags, content):
    wire = json.dumps([0, pub, timestamp, kind, tags, content], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(wire.encode()).digest()


def event(key, kind, tags, content=""):
    pub = key.public_key_xonly.format().hex()
    now = int(time.time())
    identifier = event_hash(pub, now, kind, tags, content)
    return dict(id=identifier.hex(), pubkey=pub, created_at=now, kind=kind, tags=tags,
                content=content, sig=key.sign_schnorr(identifier).hex())


async def receive(ws):
    return json.loads(await asyncio.wait_for(ws.recv(), 5))


async def confirmed(ws, action, signed):
    await ws.send(json.dumps([action, signed]))
    if (await receive(ws))[:3] != ["OK", signed["id"], True]:
        raise ConnectionError("Relay refused signed event")


async def authenticate(ws, url, key, delegation=None):
    frame = await receive(ws)
    if frame[0] != "AUTH" or not isinstance(frame[1], str):
        raise ConnectionError("Missing challenge")
    tags = [["relay", url], ["challenge", frame[1]]]
    if delegation:
        tags.append(delegation)
    await confirmed(ws, "AUTH", event(key, 22242, tags))


class Relay:
    def __init__(self, config):
        self.url = config["url"]
        self.key = PrivateKey.from_hex(config["key"])
        self.public = self.key.public_key_xonly.format()
        self.delegation = config["delegation"]
        self.box = Fernet(config["secret"])
        self.group = str(uuid.UUID(config["group"]))
        self.loop = asyncio.get_running_loop()
        self.outgoing = asyncio.Queue(maxsize=1024)
        self.waiters = {}
        self.online = False
        self.epoch = uuid.uuid4().hex
        self.versions = OrderedDict()
        self.seen = OrderedDict()

    def cursor(self, scope):
        # Read on the request thread before scanning history. A change during
        # that scan makes the next wait return immediately.
        return self.versions.get(scope, self.epoch) if self.online else None

    def enqueue(self, scope):
        if self.online and not self.outgoing.full():
            self.outgoing.put_nowait(scope)

    async def wait(self, scope, cursor):
        if self.online and self.cursor(scope) == cursor:
            pulse = asyncio.Event()
            listeners = self.waiters.setdefault(scope, set())
            listeners.add(pulse)
            try:
                await asyncio.wait_for(pulse.wait(), 7)
            except TimeoutError:
                pass
            finally:
                listeners.discard(pulse)
                if not listeners and self.waiters.get(scope) is listeners:
                    del self.waiters[scope]
        return {"changed": self.cursor(scope) != cursor}

    def accept(self, item):
        try:
            stamp, body, tags = item["created_at"], item["content"], item["tags"]
            if (item["pubkey"] != self.public.hex() or item["kind"] != 9 or abs(time.time() - stamp) > 60
                    or tags != [["h", self.group]] or item["id"] in self.seen):
                return False
            identifier = event_hash(self.public.hex(), stamp, 9, tags, body)
            if identifier.hex() != item["id"] or not self.key.public_key_xonly.verify(
                    bytes.fromhex(item["sig"]), identifier):
                return False
            scope = self.box.decrypt(body.encode(), ttl=60).decode()
        except (ValueError, KeyError, AttributeError, TypeError, InvalidToken):
            return False
        self.seen[item["id"]] = True
        self.versions[scope] = item["id"]
        self.versions.move_to_end(scope)
        for cache in (self.versions, self.seen):
            if len(cache) > 8192:
                cache.popitem(last=False)
        for pulse in self.waiters.pop(scope, ()):
            pulse.set()
        return True

    async def session(self, ws):
        await authenticate(ws, self.url, self.key, self.delegation)
        sub = uuid.uuid4().hex
        await ws.send(json.dumps(["REQ", sub, {"kinds": [9], "#h": [self.group],
                                               "authors": [self.public.hex()], "limit": 0}]))
        if await receive(ws) != ["EOSE", sub]:
            raise ConnectionError("Live subscription unavailable")
        self.epoch = uuid.uuid4().hex
        self.versions.clear()
        self.online = True
        logger.info("Coworker live channel subscription connected")
        pending = {}
        async with asyncio.TaskGroup() as tasks:
            async def publish():
                while True:
                    scope = await self.outgoing.get()
                    signed = event(self.key, 9, [["h", self.group]], self.box.encrypt(scope.encode()).decode())
                    pending[signed["id"]] = time.monotonic()
                    await ws.send(json.dumps(["EVENT", signed]))

            async def watchdog():
                while True:
                    await asyncio.sleep(2)
                    if pending and min(pending.values()) < time.monotonic() - 6:
                        raise ConnectionError("Missing relay confirmation")

            tasks.create_task(publish())
            tasks.create_task(watchdog())
            async for raw in ws:
                frame = json.loads(raw)
                if frame[:2] == ["EVENT", sub]:
                    if self.accept(frame[2]):
                        logger.debug("Coworker live update verified")
                elif frame[0] == "OK":
                    if frame[2] is not True:
                        raise ConnectionError("Relay declined update")
                    pending.pop(frame[1], None)
                elif frame[0] in ("CLOSED", "NOTICE"):
                    raise ConnectionError("Subscription closed")
            raise ConnectionError("Socket closed")

    async def run(self):
        delay = 1
        while True:
            try:
                async with socket(self.url) as ws:
                    await self.session(ws)
            except Exception as exc:
                if self.online:
                    delay = 1
                logger.warning("Coworker is using periodic refresh. Relay unavailable (%s)", type(exc).__name__)
            finally:
                self.online = False
                for listeners in self.waiters.values():
                    for pulse in listeners:
                        pulse.set()
                self.waiters.clear()
            await asyncio.sleep(delay)
            # Retry this loopback-only service within one browser refresh interval.
            delay = min(delay * 2, 4)


_relay: Relay | None = None


def start():
    global _relay
    if not (filename := os.getenv("PRAMANYX_BUZZ_CONFIG")):
        return None
    try:
        path = Path(filename)
        if os.name == "posix" and path.stat().st_mode & 0o077:
            raise PermissionError("Service credentials must be private")
        _relay = Relay(json.loads(path.read_text()))
        return asyncio.create_task(_relay.run())
    except (OSError, KeyError, ValueError, TypeError) as exc:
        logger.warning("Check private Buzz configuration (%s). Using periodic refresh.", type(exc).__name__)
        return None


async def stop(task):
    global _relay
    _relay = None
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def changed(scope):
    relay = _relay
    if relay and relay.online:
        try:
            relay.loop.call_soon_threadsafe(relay.enqueue, scope)
        except RuntimeError:
            # Shutdown raced the durable write. Reconciliation covers this signal.
            logger.debug("Relay loop closed during notification")


def cursor(scope):
    return _relay.cursor(scope) if _relay else None


async def watch(scope, cursor):
    if not _relay or not _relay.online:
        return {"changed": False, "offline": True}
    return await _relay.wait(scope, cursor)
