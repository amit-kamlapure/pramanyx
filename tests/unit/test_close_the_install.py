"""Close the install (audit 2026-12-08, R1): this machine only by default; the network needs --host AND sign-in.

The API listened on every address with sign-in off, so each open route answered the whole network. What is under
test: every launcher names this machine unless told another; an address on the network is refused while sign-in is
off — by the launcher before it stops anything, and by the API itself however it was started; an agent's webhook
never posts an answer to this machine or a private network; and the expensive consistency check is a POST that
starts a job, with the GET only reading what the last run found.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.security import exposure

REPO = Path(__file__).resolve().parents[2]


def _restart_api():
    spec = importlib.util.spec_from_file_location("restart_api_under_test", REPO / "scripts" / "restart_api.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── this machine only, unless told ──────────────────────────────────────────────────────────────────────────────

def test_every_launcher_starts_the_api_on_this_machine_unless_told_another():
    from pramanyx import cli
    up_host = next(p for p in cli.up.params if p.name == "host")
    assert up_host.default == "127.0.0.1"
    cmd = cli.api_command(up_host.default, 8000)
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"

    restart = _restart_api()
    cmd = restart.api_command(REPO, "127.0.0.1", 8000)
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"
    source = (REPO / "scripts" / "restart_api.py").read_text()
    assert 'ap.add_argument("--host", default="127.0.0.1"' in source


def test_no_script_in_the_repo_starts_the_api_on_every_address():
    """The audit's cause was one literal in one script. Any file that starts the API is read for it."""
    offenders = []
    for path in [*REPO.glob("*.sh"), *REPO.glob("scripts/*"), REPO / "pramanyx" / "cli.py", REPO / "docker-compose.yml",
                 *REPO.glob("coworker/*.sh")]:
        if not path.is_file():
            continue
        text = path.read_text(errors="replace")
        for line in text.splitlines():
            if "pramanyx.api" in line and "0.0.0.0" in line:
                offenders.append(f"{path.relative_to(REPO)}: {line.strip()}")
    assert offenders == []


@pytest.mark.parametrize("host, here", [("127.0.0.1", True), ("localhost", True), ("::1", True), ("[::1]", True),
                                        ("127.8.9.1", True), ("0.0.0.0", False), ("::", False),
                                        ("192.168.1.20", False), ("my-laptop.local", False), ("", False), (None, False)])
def test_on_this_machine(host, here):
    assert exposure.on_this_machine(host) is here


def test_the_address_a_server_was_started_on_is_read_from_how_it_was_started():
    assert exposure.bind_host(["uvicorn", "pramanyx.api:app"], {}) == "127.0.0.1"          # uvicorn's own default
    assert exposure.bind_host(["uvicorn", "pramanyx.api:app", "--host", "0.0.0.0", "--port", "8000"], {}) == "0.0.0.0"
    assert exposure.bind_host(["uvicorn", "pramanyx.api:app", "--host=10.0.0.5"], {}) == "10.0.0.5"
    assert exposure.bind_host(["uvicorn", "pramanyx.api:app"], {"UVICORN_HOST": "0.0.0.0"}) == "0.0.0.0"


def test_an_address_on_the_network_is_refused_while_sign_in_is_off_and_says_so(monkeypatch):
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    assert exposure.refusal("127.0.0.1") == "" and exposure.refusal("localhost") == "" and exposure.refusal(None) == ""
    said = exposure.refusal("0.0.0.0")
    assert "sign-in is off" in said and "PRAMANYX_REQUIRE_IDENTITY=1" in said and "0.0.0.0" in said
    monkeypatch.setenv("PRAMANYX_REQUIRE_IDENTITY", "1")
    assert exposure.refusal("0.0.0.0") == ""                    # opened by the operator, with sign-in on


def test_pramanyx_up_refuses_host_before_it_starts_anything(monkeypatch):
    from click.testing import CliRunner

    from pramanyx import cli
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    launched = []
    monkeypatch.setattr(cli, "_launch", lambda *a, **k: launched.append(a))
    result = CliRunner().invoke(cli.cli, ["up", "--api-only", "--host", "0.0.0.0", "--no-browser"])
    assert result.exit_code == 2 and "sign-in is off" in result.output.replace("\n", " ").replace("│", "")
    assert launched == []


def test_restart_api_refuses_host_before_it_stops_the_server_that_is_running(monkeypatch, capsys):
    restart = _restart_api()
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    stopped = []
    monkeypatch.setattr(restart, "stop", lambda *a, **k: stopped.append(a) or True)
    monkeypatch.setattr(sys, "argv", ["restart_api.py", "--repo", str(REPO), "--host", "0.0.0.0", "--port", "59999"])
    monkeypatch.chdir(REPO)
    assert restart.main() == 7
    out = capsys.readouterr().out
    assert "REFUSED" in out and "sign-in is off" in out and "Nothing was stopped or started" in out
    assert stopped == []


def test_the_api_itself_refuses_to_start_on_the_network_with_sign_in_off(monkeypatch):
    """However it was started — the guard is in the API's own start, not only in the launchers."""
    from pramanyx import api
    monkeypatch.delenv("PRAMANYX_REQUIRE_IDENTITY", raising=False)
    monkeypatch.setattr(sys, "argv", ["uvicorn", "pramanyx.api:app", "--host", "0.0.0.0"])

    async def start():
        async with api.app.router.lifespan_context(api.app):
            raise AssertionError("the API started")

    with pytest.raises(RuntimeError, match="sign-in is off"):
        asyncio.run(start())


# ── an agent's webhook never posts to this machine ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", ["http://127.0.0.1/hook", "http://localhost:8000/cron/tick", "http://[::1]/x",
                                 "http://169.254.169.254/latest/meta-data/", "http://10.0.0.8/hook",
                                 "http://192.168.1.1/hook"])
def test_a_callback_to_this_machine_or_a_private_network_is_refused_and_nothing_is_sent(url, monkeypatch):
    import urllib.request

    from pramanyx.routers import doors
    monkeypatch.delenv("PRAMANYX_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    sent = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: sent.append(a) or (_ for _ in ()).throw(AssertionError))
    got = doors._deliver(url, {"headline": "h", "rows": [[1]]})
    assert got["ok"] is False and "refused" in got["why"] and "Nothing was sent" in got["why"]
    assert sent == []


def test_a_public_callback_is_still_delivered(monkeypatch):
    import socket
    import urllib.request

    from pramanyx.routers import doors

    class _Resp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    sent = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: sent.append(req.full_url) or _Resp())
    assert doors._deliver("https://hooks.example.com/in", {"headline": "h"}) == {"ok": True, "status": 200}
    assert sent == ["https://hooks.example.com/in"]


# ── the consistency check that runs warehouse SQL is a POST job; the GET reads ─────────────────────────────────

class _Pair:
    def __init__(self, name): self.name = name
    def to_dict(self): return {"name": self.name}


@pytest.fixture
def consistency(monkeypatch):
    from pramanyx.routers import consistency as R
    from pramanyx.semantic import answer_divergence
    ran = []

    def confirmed(connection_id, limit=2000, max_questions=25):
        ran.append((connection_id, limit, max_questions))
        return [(_Pair("divergence"), _Pair("impact"))]

    monkeypatch.setattr(answer_divergence, "confirmed", confirmed)

    class _Kernel:
        async def submit(self, kind, coro_factory, **kw):
            self.kind, self.kw = kind, kw
            await coro_factory()
            return "job123"

    kernel = _Kernel()
    from pramanyx.kernel import jobs
    monkeypatch.setattr(jobs, "kernel", lambda: kernel)
    app = FastAPI()
    app.include_router(R.router)
    return TestClient(app), ran, kernel


def test_reading_the_confirmed_divergences_runs_nothing_and_says_when_none_was_run(consistency):
    client, ran, _ = consistency
    got = client.get("/consistency/confirmed", params={"connection_id": "conn-never-checked"})
    assert got.status_code == 200 and ran == []
    assert got.json()["ran_at"] is None and "Not checked yet" in got.json()["note"]


def test_the_check_is_started_with_a_post_as_a_job_and_the_read_gives_what_it_found(consistency):
    client, ran, kernel = consistency
    started = client.post("/consistency/confirmed", json={"connection_id": "conn-r1", "max_questions": 5})
    assert started.status_code == 202 and started.json() == {"submitted": True, "job_id": "job123", "connection_id": "conn-r1"}
    assert ran == [("conn-r1", 2000, 5)]
    assert kernel.kind == "consistency_confirm" and kernel.kw["idempotency_key"].endswith(":conn-r1")
    got = client.get("/consistency/confirmed", params={"connection_id": "conn-r1"}).json()
    assert ran == [("conn-r1", 2000, 5)]                                  # the read ran nothing more
    assert got["ok"] is True and got["count"] == 1 and got["ran_at"]
    assert got["confirmed"] == [{"divergence": {"name": "divergence"}, "impact": {"name": "impact"}}]


def test_a_run_that_failed_is_said_on_the_read_not_shown_as_nothing_found(consistency, monkeypatch):
    client, _, _ = consistency
    from pramanyx.semantic import answer_divergence
    monkeypatch.setattr(answer_divergence, "confirmed",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("warehouse unreachable")))
    with pytest.raises(RuntimeError):
        client.post("/consistency/confirmed", json={"connection_id": "conn-r1-fails"})
    got = client.get("/consistency/confirmed", params={"connection_id": "conn-r1-fails"}).json()
    assert got["ok"] is False and "warehouse unreachable" in got["error"]
