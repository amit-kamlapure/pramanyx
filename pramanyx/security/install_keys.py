"""The install's own keys for doors that were open: the model door and the clock's tick.

Two routes answered anyone who could reach the port (audit 2026-12-08, R1): ``POST /llm/door/v1/chat/completions``
spends the organisation's model allowance, and ``GET /cron/tick`` runs an engine tick — and a web page in the
person's own browser can reach a port on this machine. Each now takes a key.

The keys are the install's, made the first time one is asked for and kept where its other generated secrets are:
the ledger's key-value store (as the receipt signing secret is, `trust/receipt.py`), encrypted with the install's
key (`secretvault`). An operator who wants to choose one sets its environment variable, which always wins:

* ``door`` — ``PRAMANYX_DOOR_KEY``; the coworker is handed it when it starts (`routers/model_door.py`).
* ``cron`` — ``CRON_SECRET``; the name the serverless clock already sends (`routers/cron.py`).
"""
from __future__ import annotations

import hmac
import os
import secrets
import threading

STORE = "install_keys"
ENV = {"door": "PRAMANYX_DOOR_KEY", "cron": "CRON_SECRET"}
#: What `coworker/start.sh` exported before the door took a key. Never a key: an install whose environment still
#: carries it gets a generated one.
_PLACEHOLDERS = frozenset({"no-key-the-door-takes-none"})

_lock = threading.Lock()


def get(name: str) -> str:
    """The key called ``name``, made and kept on first ask. Raises ``KeyError`` for a name this install has not."""
    env = os.environ.get(ENV[name], "").strip()
    if env and env not in _PLACEHOLDERS:
        return env
    with _lock:
        from pramanyx.kernel.ledger import Ledger
        from pramanyx.secretvault import decrypt_secret, encrypt_secret
        led = Ledger.default()
        kept = decrypt_secret(led.kv_get(STORE, name, None) or "") or ""
        if not kept:
            # accept-first, as the receipt secret is: two processes starting together end on one key
            led.kv_put_if_absent(STORE, name, encrypt_secret(secrets.token_urlsafe(32)))
            kept = decrypt_secret(led.kv_get(STORE, name, None) or "") or ""
        if not kept:
            # kept, but this deployment's key cannot read it (the key file changed): a new one replaces it
            led.kv_put(STORE, name, encrypt_secret(secrets.token_urlsafe(32)))
            kept = decrypt_secret(led.kv_get(STORE, name, None) or "") or ""
        if not kept:
            raise RuntimeError(f"the install's {name} key could not be kept")
        return kept


def presented(name: str, authorization: str | None) -> bool:
    """Whether an ``Authorization`` header carries the key called ``name`` as a bearer. Compared in constant time."""
    scheme, _, given = str(authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not given.strip():
        return False
    return hmac.compare_digest(given.strip().encode(), get(name).encode())
