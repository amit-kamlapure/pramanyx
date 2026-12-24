"""Provision a dedicated private group on a self-hosted loopback Buzz relay."""
import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

from coincurve import PrivateKey
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pramanyx.record.buzz import Relay, authenticate, confirmed, event, receive, socket  # noqa: E402


async def provision(url, owner, output):
    service = PrivateKey()
    public = service.public_key_xonly.format().hex()
    until = int(time.time()) + 90 * 86400
    condition = f"kind=22242&created_at<{until}"
    proof = hashlib.sha256(f"nostr:agent-auth:{public}:{condition}".encode()).digest()
    delegation = ["auth", owner.public_key_xonly.format().hex(), condition, owner.sign_schnorr(proof).hex()]
    group = str(uuid.uuid4())
    tags = [["h", group]]
    config = dict(url=url, group=group, key=service.to_hex(), secret=Fernet.generate_key().decode(),
                  delegation=delegation)
    async with socket(url) as ws:
        await authenticate(ws, url, owner)
        await confirmed(ws, "EVENT", event(owner, 9007, tags + [
            ["name", "coworker-" + group[:12]], ["visibility", "private"], ["admin_adds", "true"]]))
        await confirmed(ws, "EVENT", event(owner, 9000, tags + [["p", public]]))
    relay = Relay(config)
    async with socket(url) as ws:
        await authenticate(ws, url, service, delegation)
        signed = event(service, 9, tags, relay.box.encrypt(b"provision").decode())
        await confirmed(ws, "EVENT", signed)
        await ws.send(json.dumps(["REQ", "verify", {"kinds": [9], "#h": [group], "ids": [signed["id"]]}]))
        frame = await receive(ws)
        if frame[:2] != ["EVENT", "verify"] or frame[2]["id"] != signed["id"] or not relay.accept(frame[2]):
            raise ConnectionError("Private group verification failed")
    with output.open("x") as file:
        json.dump(config, file)
    print("Verified private delivery. Set PRAMANYX_BUZZ_CONFIG to", output.resolve())
    print("Replace this service credential before", time.strftime("%Y-%m-%d", time.gmtime(until)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("owner_key", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.output.exists() or args.owner_key.stat().st_mode & 0o077:
        parser.error("Use a new output path and an owner-only key file.")
    asyncio.run(provision(args.url, PrivateKey.from_hex(args.owner_key.read_text().strip()), args.output))
