"""The optional relay carries scoped notifications only."""
import asyncio
import json
from uuid import uuid4

import pytest
from coincurve import PrivateKey
from cryptography.fernet import Fernet

from pramanyx.record import buzz


def test_private_signals_and_concurrent_waiters():
    async def exercise():
        relay = buzz.Relay(dict(url="ws://127.0.0.1:18086", key=PrivateKey().to_hex(),
                                group=str(uuid4()), delegation=[], secret=Fernet.generate_key()))
        relay.online = True
        cursor = relay.cursor("customer:one")
        readers = [asyncio.create_task(relay.wait(scope, cursor)) for scope in
                   ["customer:one", "customer:one", "customer:two"]]
        await asyncio.sleep(0)
        readers[0].cancel()
        await asyncio.gather(readers[0], return_exceptions=True)
        assert len(relay.waiters["customer:one"]) == 1
        body = relay.box.encrypt(b"customer:one").decode()
        tags = [["h", relay.group]]
        signed = buzz.event(relay.key, 9, tags, body)
        assert "customer:one" not in json.dumps(signed)
        assert not relay.accept(dict(signed, content="bogus"))
        assert not relay.accept(buzz.event(PrivateKey(), 9, tags, body))
        assert not relay.accept(buzz.event(relay.key, 9, [["h", str(uuid4())]], body))
        assert not relay.accept(buzz.event(relay.key, 9, tags, "plaintext"))
        assert relay.accept(signed)
        assert not relay.accept(signed)
        assert (await asyncio.wait_for(readers[1], 1))["changed"]
        assert not readers[2].done()
        assert relay.cursor("customer:two") == cursor
        readers[2].cancel()
        await asyncio.gather(readers[2], return_exceptions=True)
        assert not relay.waiters
    asyncio.run(exercise())


def test_missing_relay_degrades_to_polling(tmp_path, monkeypatch):
    monkeypatch.setenv("PRAMANYX_BUZZ_CONFIG", str(tmp_path / "absent"))
    assert buzz.start() is None
    assert asyncio.run(buzz.watch("channel", "old"))["offline"]
    with pytest.raises(ValueError):
        buzz.socket("ws://example.invalid:18086")
