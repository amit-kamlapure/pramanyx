"""Who can reach this API — this machine only, unless an operator opens it and sign-in is on.

The owner's decision (audit 2026-12-08, R1): an install listens on this machine only. Opening it to the network is
an explicit ``--host``, and is refused while sign-in is off — with sign-in off every route answers anyone who can
reach the port, so a port on the network is the whole install handed to the network.

One place answers three questions, so the launchers and the API cannot disagree:

* ``on_this_machine(host)`` — is this address the machine itself (a caller's, or one a server listens on);
* ``bind_host()`` — the address this server process was told to listen on, read from how it was started;
* ``refusal(host)`` — the sentence that says why this address may not be listened on now, or ``""``.
"""
from __future__ import annotations

import ipaddress
import os
import sys
from typing import Optional, Sequence

#: The address every launcher uses unless it is told another.
DEFAULT_HOST = "127.0.0.1"


def on_this_machine(host: Optional[str]) -> bool:
    """Whether ``host`` is this machine's own loopback: ``localhost`` or a loopback address. A name that would have
    to be looked up is not — the answer must not depend on what a resolver says today."""
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def bind_host(argv: Optional[Sequence[str]] = None, env: Optional[dict] = None) -> str:
    """The address this process's server was started on: uvicorn's ``--host`` (either spelling), else its
    ``UVICORN_HOST``, else uvicorn's own default — this machine. Read from the command line because that is the
    only place the answer is: an application is not told what its server listens on."""
    argv = list(sys.argv if argv is None else argv)
    env = os.environ if env is None else env
    for at, arg in enumerate(argv):
        if arg == "--host" and at + 1 < len(argv):
            return argv[at + 1]
        if arg.startswith("--host="):
            return arg.split("=", 1)[1]
    return str(env.get("UVICORN_HOST") or DEFAULT_HOST)


def refusal(host: Optional[str], *, sign_in_on: Optional[bool] = None) -> str:
    """Why a server may not listen on ``host`` now — said to the person starting it — or ``""`` when it may."""
    if on_this_machine(host or DEFAULT_HOST):
        return ""
    if sign_in_on is None:
        from pramanyx.security.authz import require_identity_enabled
        sign_in_on = require_identity_enabled()
    if sign_in_on:
        return ""
    return (f"Pramanyx will not listen on {host} while sign-in is off: every route would answer anyone on the "
            f"network. Turn sign-in on first (PRAMANYX_REQUIRE_IDENTITY=1 with an identity provider — "
            f"SECURITY.md), or start it without --host to serve this machine only.")
