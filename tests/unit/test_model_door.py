"""The model door — the coworker's model calls, made by Pramanyx with the organisation's models.

The provider is answered by a mock transport, so nothing leaves the test. What is under test is what the door
promises: closed unless an admin opened it, the caller names a role and never a model, a cap is said before anything
is sent, the reply passes through as it came, and every call is recorded with what it cost.
"""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pramanyx.llm import provider
from pramanyx.orgsettings.store import load_org_settings, save_org_settings
from pramanyx.routers import model_door

KEY = "sk-test-not-a-real-key-000"
URL = "https://provider.test/v1/chat/completions"
#: The install's door key, as the coworker is handed it at start and sends it on every call.
DOOR_KEY = "door-key-for-tests"
KEYED = {"authorization": f"Bearer {DOOR_KEY}"}


@pytest.fixture
def door(monkeypatch):
    """The door open, bound to a fake provider. Returns what the provider was sent and what was recorded."""
    before = load_org_settings()
    save_org_settings(before.model_copy(update={"coworker_models": True}))
    monkeypatch.setenv("PRAMANYX_DOOR_KEY", DOOR_KEY)
    seen = {"requests": [], "records": [], "reply": None}

    def answer(request: httpx.Request) -> httpx.Response:
        seen["requests"].append(request)
        return seen["reply"](request) if seen["reply"] else httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "hello"}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7}})

    monkeypatch.setattr(model_door, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(provider, "door_binding", lambda role: ("fakeprov", f"vendor/{role}-model", URL, KEY))
    monkeypatch.setattr(provider, "record_door_call", lambda **kw: seen["records"].append(kw))
    app = FastAPI()
    app.include_router(model_door.router)
    seen["client"] = TestClient(app, headers=KEYED)
    seen["app"] = app
    yield seen
    save_org_settings(before)


def _ask(door, **body):
    payload = {"model": "narrator", "messages": [{"role": "user", "content": "hi"}], **body}
    return door["client"].post("/llm/door/v1/chat/completions", json=payload,
                               headers={model_door.CALLER_HEADER: "coworker", **KEYED})


def test_closed_until_an_admin_opens_it_and_it_says_where(door):
    save_org_settings(load_org_settings().model_copy(update={"coworker_models": None}))
    r = _ask(door)
    assert r.status_code == 403
    assert "Settings ▸ Organization" in r.json()["error"]["message"] and "Nothing was sent" in r.json()["error"]["message"]
    assert door["requests"] == [] and door["records"] == []
    assert door["client"].get("/llm/door/v1/models").status_code == 403


def test_a_role_is_bound_to_the_organisations_model_with_its_key(door):
    r = _ask(door, tools=[{"type": "function", "function": {"name": "ask"}}])
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "hello"
    sent = door["requests"][0]
    body = json.loads(sent.content)
    assert str(sent.url) == URL
    assert body["model"] == "vendor/narrator-model"                     # the organisation's, not the caller's word
    assert body["tools"][0]["function"]["name"] == "ask"                # the rest of the request, as it arrived
    assert sent.headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in r.text


def test_the_call_is_recorded_with_what_it_cost_and_who_asked(door):
    _ask(door)
    (record,) = door["records"]
    assert (record["backend"], record["model"], record["role"]) == ("fakeprov", "vendor/narrator-model", "narrator")
    assert (record["prompt_tokens"], record["completion_tokens"]) == (11, 7)
    assert record["ok"] is True and record["streamed"] is False and record["caller"] == "coworker"
    assert KEY not in json.dumps(record, default=str)


@pytest.mark.parametrize("named", ["gpt-4o", "vendor/narrator-model", "", "pramanyx/unknown"])
def test_the_caller_names_a_role_never_a_model(door, named):
    r = _ask(door, model=named)
    assert r.status_code == 404 and "coder, narrator, fast" in r.json()["error"]["message"]
    assert door["requests"] == [] and door["records"] == []


def test_a_role_may_carry_the_doors_own_prefix(door):
    assert _ask(door, model="pramanyx/coder").status_code == 200
    assert json.loads(door["requests"][0].content)["model"] == "vendor/coder-model"


def test_a_blocking_cap_is_said_before_anything_is_sent(door, monkeypatch):
    from pramanyx.govern import outbound

    class Refused:
        allowed, reason = False, "the organisation's monthly cap of 100 calls is used"

    monkeypatch.setattr(outbound, "_cap_decision", lambda org, user: Refused())
    r = _ask(door)
    assert r.status_code == 429 and "monthly cap of 100 calls" in r.json()["error"]["message"]
    assert door["requests"] == [] and door["records"] == []


def test_a_streamed_reply_passes_as_it_came_and_is_counted(door):
    stream = (b'data: {"choices":[{"delta":{"content":"he"}}]}\n\n'
              b'data: {"choices":[{"delta":{"content":"llo"}}]}\n\n'
              b'data: {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":5}}\n\n'
              b"data: [DONE]\n\n")
    async def pieces():                       # as a provider sends it: in parts, the usage block split across two
        cut = stream.index(b'"usage"') + 4
        yield stream[:cut]
        yield stream[cut:]

    door["reply"] = lambda request: httpx.Response(200, content=pieces(), headers={"content-type": "text/event-stream"})
    r = _ask(door, stream=True)
    assert r.status_code == 200
    came, went = stream.split(b"\n"), r.content.split(b"\n")
    assert len(came) == len(went)
    for a, b in zip(came, went):                # every line as it came — the usage chunk with the door's note added
        if b'"usage"' in a:
            assert json.loads(b[5:]) == {**json.loads(a[5:]), "pramanyx": {"model": "vendor/narrator-model",
                                                                           "backend": "fakeprov"}}
        else:
            assert a == b
    assert json.loads(door["requests"][0].content)["stream_options"] == {"include_usage": True}
    (record,) = door["records"]
    assert (record["prompt_tokens"], record["completion_tokens"], record["streamed"]) == (20, 5, True)
    assert r.headers[model_door.SERVED_MODEL_HEADER] == "vendor/narrator-model"


# ── the reply names the model that answered, not the role (deep-analysis audit 2026-12-10) ──────────────────────────

def test_a_whole_reply_names_the_model_that_answered_it(door):
    """A caller names a role; "Answered by narrator." named nothing. The door says what answered, in the reply."""
    r = _ask(door)
    assert r.json()["pramanyx"] == {"model": "vendor/narrator-model", "backend": "fakeprov"}
    assert r.json()["model"] == "vendor/narrator-model"
    assert r.headers[model_door.SERVED_MODEL_HEADER] == "vendor/narrator-model"
    assert model_door.SERVED_FALLBACK_HEADER not in r.headers


def test_a_reply_the_doors_fallback_wrote_says_so(door, monkeypatch):
    monkeypatch.setattr(provider, "door_fallback_bindings",
                        lambda role: [("fallbackprov", f"fb/{role}-model", FALLBACK_URL, "sk-fallback-test-000")])
    monkeypatch.setattr(provider, "_in_quota_cooldown", lambda b, m="": False)
    monkeypatch.setattr(provider, "_mark_quota_exhausted", lambda b, m="", s="": None)

    def reply(request):
        if str(request.url) == URL:
            return httpx.Response(429, json={"error": {"code": "subscription_sharing_usage_limit_exceeded",
                                                       "message": "Your ChatGPT plan's usage limit is reached"}})
        return httpx.Response(200, json={"model": "fb/narrator-model", "choices": [
            {"message": {"role": "assistant", "content": "from the fallback"}}]})
    door["reply"] = reply
    r = _ask(door)
    assert r.json()["pramanyx"] == {"model": "fb/narrator-model", "backend": "fallbackprov",
                                    "fallback_of": {"backend": "fakeprov", "model": "vendor/narrator-model",
                                                    "why": "quota_exhausted"}}
    assert r.headers[model_door.SERVED_FALLBACK_HEADER] == "vendor/narrator-model; quota_exhausted"


def test_usage_split_across_chunks_is_still_read():
    reader = model_door._StreamedUsage()
    for piece in (b'data: {"choices":[],"usa', b'ge":{"prompt_tokens":3,', b'"completion_tokens":4}}\n', b"\ndata: [DONE]\n\n"):
        reader.feed(piece)
    assert reader.found == {"prompt_tokens": 3, "completion_tokens": 4}


def test_the_providers_refusal_passes_through_and_is_recorded_as_a_failure(door):
    door["reply"] = lambda request: httpx.Response(401, json={"error": {"message": "bad key"}})
    r = _ask(door)
    assert r.status_code == 401 and r.json()["error"]["message"] == "bad key"
    (record,) = door["records"]
    assert record["ok"] is False and record["prompt_tokens"] is None


def test_a_provider_that_does_not_answer_is_said_and_recorded(door):
    def gone(request):
        raise httpx.ConnectError("no route")

    door["reply"] = gone
    r = _ask(door)
    assert r.status_code == 502 and "did not answer" in r.json()["error"]["message"]
    (record,) = door["records"]
    assert record["ok"] is False and record["error_class"] == "ConnectError"


@pytest.mark.parametrize("raised, status", [
    (provider.NoModelConfigured("fakeprov", "narrator"), 409),
    (provider.NotOnTheDoorsWire("anthropic"), 501),
    (RuntimeError("the stored fakeprov key cannot be decrypted"), 503),
])
def test_a_role_that_cannot_be_bound_says_why_and_sends_nothing(door, monkeypatch, raised, status):
    def refuse(role):
        raise raised

    monkeypatch.setattr(provider, "door_binding", refuse)
    r = _ask(door)
    assert r.status_code == status and door["requests"] == [] and door["records"] == []
    assert door["client"].get("/llm/door/v1/models").json()["data"] == []


def test_the_roles_the_door_lists_are_the_ones_it_can_bind(door, monkeypatch):
    def only_coder(role):
        if role != "coder":
            raise provider.NoModelConfigured("fakeprov", role)
        return ("fakeprov", "vendor/coder-model", URL, KEY)

    monkeypatch.setattr(provider, "door_binding", only_coder)
    listed = door["client"].get("/llm/door/v1/models").json()
    assert [m["id"] for m in listed["data"]] == ["coder"] and KEY not in json.dumps(listed)


# ── the binding itself ───────────────────────────────────────────────────────────────────────────────────

def _bind(monkeypatch, backend, model, base_url, key=""):
    monkeypatch.setattr(provider, "resolve_binding", lambda role="coder", **kw: (backend, model, base_url))
    monkeypatch.setattr(provider, "endpoint_for", lambda b: (base_url, key))


def test_the_binding_is_the_roles_own_and_ends_in_chat_completions(monkeypatch):
    _bind(monkeypatch, "openrouter", "vendor/m", "https://openrouter.test/api/v1/", KEY)
    assert provider.door_binding("coder") == ("openrouter", "vendor/m", "https://openrouter.test/api/v1/chat/completions", KEY)


def test_ollama_is_reached_on_its_chat_completions_surface(monkeypatch):
    _bind(monkeypatch, "ollama", "llama", "http://localhost:11434")
    assert provider.door_binding("fast")[2] == "http://localhost:11434/v1/chat/completions"


def test_a_role_with_no_model_and_a_provider_off_the_wire_are_refused_by_name(monkeypatch):
    _bind(monkeypatch, "openrouter", "", "https://openrouter.test/api/v1")
    with pytest.raises(provider.NoModelConfigured):
        provider.door_binding("coder")
    _bind(monkeypatch, "anthropic", "claude", "")
    with pytest.raises(provider.NotOnTheDoorsWire, match="anthropic"):
        provider.door_binding("coder")


def test_a_door_call_lands_in_the_model_call_record_marked_as_the_doors(monkeypatch):
    kept = []
    monkeypatch.setattr(provider, "_record_llm_call", lambda **kw: kept.append(kw))
    provider.record_door_call(backend="b", model="m", role="coder", prompt_tokens=1, completion_tokens=2,
                              ms=3.0, streamed=True, caller="coworker")
    (row,) = kept
    assert row["extra"] == {"door": "coworker"} and row["streamed"] is True
    assert (row["prompt_tokens"], row["completion_tokens"]) == (1, 2)
    assert "system" not in row and "user" not in row and "output" not in row      # the words are not kept


# ── a call says which coworker turn it was made for, and is filed under it ───────────────────────────────────────

def _filed(door, monkeypatch, headers):
    """Ask through the door with `headers`, and return the trace and session each recorded call was written under."""
    from pramanyx import telemetry
    from pramanyx.org.context import current_session_id
    under = []
    monkeypatch.setattr(provider, "record_door_call", lambda **kw: under.append((telemetry.current_trace_id(), current_session_id())))
    r = door["client"].post("/llm/door/v1/chat/completions",
                            json={"model": "narrator", "messages": [{"role": "user", "content": "hi"}]},
                            headers={model_door.CALLER_HEADER: "coworker", **headers})
    assert r.status_code == 200
    return under


def test_a_call_made_for_a_coworker_turn_is_filed_under_that_turn(door, monkeypatch):
    under = _filed(door, monkeypatch, {model_door.TRACE_HEADER: "cw-88f4fdd19a454d47-1", model_door.SESSION_HEADER: "session-88f4"})
    assert under == [("cw-88f4fdd19a454d47-1", "coworker:session-88f4")]


def test_a_call_that_names_no_turn_is_recorded_under_none_as_before(door, monkeypatch):
    assert _filed(door, monkeypatch, {}) == [("", "")]


@pytest.mark.parametrize("named", ["1d5a621b", "untraced:request:2026-11-14", "cw-short-1"])
def test_a_caller_cannot_file_its_calls_under_a_run_of_the_platforms_own(door, monkeypatch, named):
    assert _filed(door, monkeypatch, {model_door.TRACE_HEADER: named, model_door.SESSION_HEADER: "s"}) == [("", "")]


def test_a_helpers_call_is_filed_inside_the_call_that_started_the_helper(door, monkeypatch):
    """2026-11-15 — a coworker helper (a sub-agent) works for the question that started it: its model calls are filed
    in that question's trace, inside the tool call that started it, where its waterfall draws them."""
    from pramanyx import telemetry
    inside = []
    monkeypatch.setattr(provider, "record_door_call", lambda **kw: inside.append(telemetry.current_span_id()))
    turn = {model_door.TRACE_HEADER: "cw-88f4fdd19a454d47-1", model_door.SESSION_HEADER: "f6602a4c"}
    for headers in ({**turn, model_door.SPAN_HEADER: "call_8775487398bf4d1b"}, turn,
                    {**turn, model_door.SPAN_HEADER: "no spaces or slashes/"},
                    {model_door.SPAN_HEADER: "call_without_a_turn"}):
        door["client"].post("/llm/door/v1/chat/completions", json={"model": "narrator", "messages": [{"role": "user", "content": "hi"}]},
                            headers={model_door.CALLER_HEADER: "coworker", **headers})
    # A span is honoured only inside a coworker turn, and only in a span's own form; otherwise the call is filed
    # wherever it would have been before.
    assert inside[0] == "call_8775487398bf4d1b"
    assert "call_8775487398bf4d1b" not in inside[1:] and "no spaces or slashes/" not in inside
    assert "call_without_a_turn" not in inside
    assert telemetry.current_span_id() == ""


def test_nothing_stays_bound_after_the_call(door, monkeypatch):
    from pramanyx import telemetry
    from pramanyx.org.context import current_session_id
    _filed(door, monkeypatch, {model_door.TRACE_HEADER: "cw-88f4fdd19a454d47-1", model_door.SESSION_HEADER: "session-88f4"})
    assert telemetry.current_trace_id() == "" and current_session_id() == ""


def test_what_only_openais_platform_reads_is_sent_to_no_one_else(door, monkeypatch):
    """Receipt 2026-11-14: the shell sets `store`, the organisation's model became Gemini, and every coworker turn
    failed with `Unknown name "store"`. The field goes to OpenAI and to no other provider."""
    _ask(door, store=False, metadata={"a": "b"}, temperature=0.2)
    sent = json.loads(door["requests"][-1].content)
    assert "store" not in sent and "metadata" not in sent and sent["temperature"] == 0.2
    monkeypatch.setattr(provider, "door_binding", lambda role: ("openai", "gpt-x", URL, KEY))
    _ask(door, store=False)
    assert json.loads(door["requests"][-1].content)["store"] is False


FALLBACK_URL = "https://fallback.test/v1/chat/completions"


def test_a_spent_allowance_is_answered_by_the_platforms_fallback(door, monkeypatch):
    """One brain (2026-11-30): with the ChatGPT plan's allowance spent, the platform's own calls went on to the fallback
    and every coworker turn failed with the plan's 429."""
    monkeypatch.setattr(provider, "door_fallback_bindings",
                        lambda role: [("fallbackprov", f"fb/{role}-model", FALLBACK_URL, "sk-fallback-test-000")])
    monkeypatch.setattr(provider, "_in_quota_cooldown", lambda b, m="": False)
    marked: list = []
    monkeypatch.setattr(provider, "_mark_quota_exhausted", lambda b, m="", s="": marked.append(b))

    def reply(request):
        if str(request.url) == URL:
            return httpx.Response(429, json={"error": {"code": "subscription_sharing_usage_limit_exceeded",
                                                       "message": "Your ChatGPT plan's usage limit is reached"}})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "from the fallback"}}],
                                         "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
    door["reply"] = reply
    r = _ask(door)
    assert r.status_code == 200 and r.json()["choices"][0]["message"]["content"] == "from the fallback"
    assert [str(q.url) for q in door["requests"]] == [URL, FALLBACK_URL]
    assert json.loads(door["requests"][1].content)["model"] == "fb/narrator-model"
    assert marked == ["fakeprov"], "the spent primary cools down, as the platform's own calls mark it"
    assert [rec["ok"] for rec in door["records"]] == [False, True]


def test_a_primary_in_cooldown_is_not_asked_at_all(door, monkeypatch):
    monkeypatch.setattr(provider, "door_fallback_bindings",
                        lambda role: [("fallbackprov", f"fb/{role}-model", FALLBACK_URL, "sk-fallback-test-000")])
    monkeypatch.setattr(provider, "_in_quota_cooldown", lambda b, m="": b == "fakeprov")
    r = _ask(door)
    assert r.status_code == 200 and [str(q.url) for q in door["requests"]] == [FALLBACK_URL]


def test_a_429_that_is_a_throttle_is_passed_through_not_failed_over(door, monkeypatch):
    monkeypatch.setattr(provider, "door_fallback_bindings",
                        lambda role: [("fallbackprov", f"fb/{role}-model", FALLBACK_URL, "sk-fallback-test-000")])
    monkeypatch.setattr(provider, "_in_quota_cooldown", lambda b, m="": False)
    door["reply"] = lambda request: httpx.Response(429, json={"error": {"message": "slow down: too many requests"}})
    r = _ask(door)
    assert r.status_code == 429 and [str(q.url) for q in door["requests"]] == [URL]


# ── the door takes the install's key (audit 2026-12-08, R1) ──────────────────────────────────────────────────────

def _body():
    return {"model": "narrator", "messages": [{"role": "user", "content": "hi"}]}


@pytest.mark.parametrize("headers", [{}, {"authorization": "Bearer wrong"}, {"authorization": DOOR_KEY},
                                     {"authorization": "Bearer no-key-the-door-takes-none"}])
def test_a_call_without_the_installs_key_is_refused_in_a_sentence_and_nothing_is_sent(door, headers):
    r = TestClient(door["app"]).post("/llm/door/v1/chat/completions", json=_body(), headers=headers)
    assert r.status_code == 401
    said = r.json()["error"]
    assert said["code"] == "door_key" and "door key" in said["message"] and "Nothing was sent" in said["message"]
    assert door["requests"] == [] and door["records"] == []


def test_the_key_is_asked_before_the_setting_so_a_stranger_learns_nothing_about_the_install(door):
    save_org_settings(load_org_settings().model_copy(update={"coworker_models": None}))
    assert TestClient(door["app"]).post("/llm/door/v1/chat/completions", json=_body()).status_code == 401


def test_an_install_with_no_key_set_makes_one_and_keeps_it(door, monkeypatch):
    """Nobody sets a variable on a laptop: the install makes its key on first ask, keeps it with its other
    generated secrets, and gives the same one afterwards. The placeholder older start scripts exported is no key."""
    from pramanyx.kernel.ledger import Ledger
    from pramanyx.secretvault import is_encrypted
    from pramanyx.security import install_keys
    for value in (None, "no-key-the-door-takes-none"):
        if value is None:
            monkeypatch.delenv("PRAMANYX_DOOR_KEY", raising=False)
        else:
            monkeypatch.setenv("PRAMANYX_DOOR_KEY", value)
        made = install_keys.get("door")
        assert len(made) >= 32 and made != value and install_keys.get("door") == made
    assert is_encrypted(Ledger.default().kv_get(install_keys.STORE, "door"))      # never kept in the clear
    r = TestClient(door["app"]).post("/llm/door/v1/chat/completions", json=_body(),
                                     headers={"authorization": f"Bearer {made}"})
    assert r.status_code == 200


def test_the_key_is_handed_only_to_a_caller_on_this_machine_that_asked_this_machine(door):
    here = TestClient(door["app"], base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1))
    assert here.get("/llm/door/key").json() == {"key": DOOR_KEY}
    away = TestClient(door["app"], base_url="http://127.0.0.1:8000", client=("192.168.1.20", 1))
    assert away.get("/llm/door/key").status_code == 403 and DOOR_KEY not in away.get("/llm/door/key").text
    # a name pointed at this machine (a page elsewhere, rebound): the caller is local, the name asked is not ours
    rebound = TestClient(door["app"], base_url="http://evil.example:8000", client=("127.0.0.1", 1))
    assert rebound.get("/llm/door/key").status_code == 403 and DOOR_KEY not in rebound.get("/llm/door/key").text


def test_a_coworker_the_api_starts_is_handed_the_key(door, monkeypatch, tmp_path):
    from pramanyx import coworkers
    started = {}
    monkeypatch.setenv("PRAMANYX_COWORKER_HOME_ROOT", str(tmp_path / "home"))
    shell = tmp_path / "shell" / "node_modules" / ".bin"
    shell.mkdir(parents=True)
    (shell / "dsh").write_text("")
    monkeypatch.setenv("PRAMANYX_COWORKER_SHELL", str(tmp_path / "shell"))
    monkeypatch.setattr(coworkers, "_start", lambda argv, *, cwd, env, log: started.update(env=env) or 4242)
    from pramanyx.security import install_keys
    monkeypatch.delenv("PRAMANYX_DOOR_KEY", raising=False)      # nobody set one: the install's own is what is handed
    assert coworkers.ensure("ana@example.com")["state"] == "starting"
    assert started["env"]["PRAMANYX_DOOR_KEY"] == install_keys.get("door") != DOOR_KEY


# ── a spent allowance nothing else answers is said in a sentence (audit 2026-12-08, R4) ──────────────────────────

_PLAN_429 = {"error": {"code": "subscription_sharing_usage_limit_exceeded", "type": "chatgpt_plan",
                       "message": "Your ChatGPT plan's usage limit is reached (subscription_sharing_usage_limit_"
                                  "exceeded). See https://chatgpt.com/settings/usage; calls go to the fallback until "
                                  "it resets."}}


def test_a_spent_allowance_with_no_fallback_is_said_in_a_sentence_not_the_providers_json(door, monkeypatch):
    """The coworker showed `429: {"message":"…calls go to the fallback until it resets"…}` over a turn no fallback
    had answered (the 2026-12-08 audit): the provider's refusal was relayed as it came whenever no fallback was usable."""
    monkeypatch.setattr(provider, "door_fallback_bindings", lambda role: [])
    monkeypatch.setattr(provider, "_in_quota_cooldown", lambda b, m="": False)
    monkeypatch.setattr(provider, "_mark_quota_exhausted", lambda b, m="", s="": None)
    door["reply"] = lambda request: httpx.Response(429, json=_PLAN_429)
    r = _ask(door)
    said = r.json()["error"]
    assert r.status_code == 429 and said["type"] == "allowance_spent"
    assert "is out of its allowance, and no fallback model can answer right now" in said["message"]
    assert "Ask again once the allowance resets" in said["message"]
    assert "calls go to the fallback" not in r.text and "subscription_sharing" not in r.text
    assert [rec["ok"] for rec in door["records"]] == [False]


def test_a_fallback_that_refuses_too_is_said_in_a_sentence_naming_both(door, monkeypatch):
    monkeypatch.setattr(provider, "door_fallback_bindings",
                        lambda role: [("fallbackprov", f"fb/{role}-model", FALLBACK_URL, "sk-fallback-test-000")])
    monkeypatch.setattr(provider, "_in_quota_cooldown", lambda b, m="": False)
    monkeypatch.setattr(provider, "_mark_quota_exhausted", lambda b, m="", s="": None)
    door["reply"] = lambda request: (httpx.Response(429, json=_PLAN_429) if str(request.url) == URL
                                     else httpx.Response(429, json={"status": 429, "title": "Too Many Requests"}))
    r = _ask(door)
    said = r.json()["error"]
    assert r.status_code == 429 and said["type"] == "fallback_refused"
    assert "vendor/narrator-model" in said["message"] and "fb/narrator-model" in said["message"]
    assert "did not answer either (HTTP 429)" in said["message"] and "Too Many Requests" not in r.text
    assert [str(q.url) for q in door["requests"]] == [URL, FALLBACK_URL]
    assert [rec["ok"] for rec in door["records"]] == [False, False]
