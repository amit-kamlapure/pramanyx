"""The model door — another runtime's model calls, made by Pramanyx with the organisation's own models.

The coworker (`coworker/`) is an agent shell beside Pramanyx. Left to itself it has a model key of its own: a second
place the organisation's spend goes, which Pramanyx neither counts nor caps, and a key typed twice. Through this
door it asks Pramanyx, and Pramanyx asks the provider.

What the door is:

* **A relay, not a translator.** It speaks the chat-completions wire and forwards a request as it arrives —
  messages, tools, tool results, streamed or not — changing one thing: the model. The caller names a ROLE
  (`coder`, `narrator`, `fast`) and the door binds it exactly as a call of Pramanyx's own is bound
  (`llm.provider.door_binding`), so the caller cannot choose a model the organisation did not.
* **An organisation's setting, off by default** (`coworker_models`). What it sends is a conversation, and it leaves
  the install for the provider; lending the keys for that is an admin's choice. Off, the door says so and where to
  change it, and sends nothing.
* **Counted where model calls are counted.** A usage cap that blocks is checked before anything is sent
  (`govern.outbound.external_call`, the one place that does that), and each call is recorded in the model-call
  record with its tokens (`llm.provider.record_door_call`).

What it does not do: keep the words. The conversation is the other runtime's, and it keeps its own.
"""
from __future__ import annotations

import asyncio
import json
import random
import logging
import re
import time
from typing import Any, AsyncIterator, Optional

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["llm"])

SETTING = "coworker_models"
#: The roles — the provider's own (`llm.provider.DOOR_ROLES`), so a binding to a door knows a role when it sees one.
from pramanyx.llm.provider import DOOR_ROLES as ROLES  # noqa: E402
CALLER_HEADER = "x-pramanyx-door-caller"
#: The run a call was made for, and the caller's own id for the conversation — see `routers/coworker.py`.
TRACE_HEADER = "x-pramanyx-trace"
SESSION_HEADER = "x-pramanyx-session"
#: The step a call was made inside, when that step began in the caller: a coworker helper's model calls are filed
#: inside the tool call that started the helper (2026-11-15), so a question's trace draws them where they happened.
SPAN_HEADER = "x-pramanyx-span"
_SPAN_NAME = re.compile(r"^[A-Za-z0-9:_.-]{1,80}$")

#: Request fields that belong to OpenAI's platform, not to the chat-completions wire other providers serve.
_OPENAI_PLATFORM_ONLY = frozenset({"store", "metadata", "service_tier", "prompt_cache_key", "safety_identifier",
                                   "prediction"})

#: A provider that has not answered in this long is not going to: the caller is a person waiting on a reply.
_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)


def _client() -> httpx.AsyncClient:
    """The upstream client. A seam, so a test answers for the provider."""
    return httpx.AsyncClient(timeout=_TIMEOUT)


def _plan_client() -> httpx.AsyncClient:
    """The upstream client for a sign-in backend — the ChatGPT plan: the request runs through the plan's own
    translation (Chat Completions in, its Responses API out, the answer back as chunks), with the person's token added
    there. A seam, so a test answers for the plan."""
    from pramanyx.llm.chatgpt_plan import AsyncPlanTransport
    return httpx.AsyncClient(timeout=_TIMEOUT, transport=AsyncPlanTransport())


def _said(status: int, message: str, kind: str) -> JSONResponse:
    """A refusal in the wire's own error shape, so the caller shows the sentence and not a parse failure."""
    return JSONResponse(status_code=status, content={"error": {"message": message, "type": kind, "code": kind}})


def _spent_said(primary: str, fallback: str = "", why: str = "") -> str:
    """What the caller is told when the organisation's model is out of allowance and nothing answered instead — a
    sentence a person can read, with what to do next, in the wire's error shape."""
    if not fallback:
        return (f"The organisation's model ({primary}) is out of its allowance, and no fallback model can answer "
                "right now. Nothing was answered. Ask again once the allowance resets, or an admin can set a "
                "fallback model in Settings ▸ Models.")
    return (f"The organisation's model ({primary}) is out of its allowance, and the fallback ({fallback}) did not "
            f"answer either ({why}). Nothing was answered. Ask again in a few minutes.")


def _off() -> Optional[JSONResponse]:
    """The refusal when the organisation has not allowed the door, or None when it has."""
    from pramanyx.orgsettings.allows import WHERE, allows
    if allows(SETTING):
        return None
    return _said(403, "The organisation has not allowed the coworker to ask its models through Pramanyx. "
                      f"An admin can allow it in {WHERE}. Nothing was sent.", "door_closed")


def _unkeyed(request: Request) -> Optional[JSONResponse]:
    """The refusal when a call does not carry the install's door key, or None when it does (audit 2026-12-08, R1).

    The door spends the organisation's model allowance, and it answered anyone who could reach the port — another
    machine while the API listened on the network, and a web page in the person's own browser at any time. The
    key is the install's (`security/install_keys.py`); the coworker is handed it when it starts."""
    from pramanyx.security import install_keys
    if install_keys.presented("door", request.headers.get("authorization")):
        return None
    return _said(401, "The model door takes the install's door key as a bearer, and this call carried none or "
                      "another. The coworker is given the key when it starts (coworker/start.sh); restart the "
                      "coworker after the API. Nothing was sent.", "door_key")


def _role_of(model: Any) -> str:
    name = str(model or "").strip()
    return name[len("pramanyx/"):] if name.startswith("pramanyx/") else name


def _binding(role: str):
    """`(backend, model, url, key)`, or the refusal that says why there is none."""
    from pramanyx.llm.provider import NoModelConfigured, NotOnTheDoorsWire, door_binding
    try:
        return door_binding(role), None  # type: ignore[arg-type]
    except NoModelConfigured as exc:
        return None, _said(409, f"{exc} Nothing was sent.", "no_model")
    except NotOnTheDoorsWire as exc:
        return None, _said(501, f"{exc} Nothing was sent.", "not_on_the_wire")
    except RuntimeError as exc:                      # a stored key that cannot be decrypted, said by name
        return None, _said(503, str(exc), "key_unreadable")


@router.get("/llm/door/key")
def door_key(request: Request):
    """The install's door key, for a coworker starting on this machine (`coworker/start.sh` asks once, before the
    shell starts). Given only to a caller on this machine that asked this machine by its own name: a page from
    elsewhere cannot read another origin's answer, and a name pointed at this machine is refused by the second
    check. On an install with sign-in the caller is a signed-in person too, as on every route — there the API
    starts each person's coworker itself and hands the key in its environment (`pramanyx/coworkers.py`)."""
    from pramanyx.security import install_keys
    from pramanyx.security.exposure import on_this_machine
    asked = request.url.hostname          # the name the caller used for this API, from its Host header
    if not on_this_machine(request.client.host if request.client else None) or not on_this_machine(asked):
        return _said(403, "The door key is given only to a coworker on this machine.", "not_this_machine")
    return {"key": install_keys.get("door")}


@router.get("/llm/door/v1/models")
def door_models():
    """The roles the door serves — what a caller may put in `model`. A role with no usable binding is not listed."""
    closed = _off()
    if closed is not None:
        return closed
    served = [role for role in ROLES if _binding(role)[0] is not None]
    return {"object": "list", "data": [{"id": role, "object": "model", "owned_by": "pramanyx"} for role in served]}


def _usage(found: Optional[dict]) -> tuple[Optional[int], Optional[int]]:
    if not isinstance(found, dict):
        return None, None
    prompt, completion = found.get("prompt_tokens"), found.get("completion_tokens")
    return (prompt if isinstance(prompt, int) else None), (completion if isinstance(completion, int) else None)


def _usage_on(line: bytes) -> Optional[dict]:
    """The usage block one line of a server-sent stream carries, or None.

    Most lines carry none, and some are not JSON at all (`data: [DONE]`, a keep-alive comment). That is the
    stream's ordinary shape, not a failure to hide: a line is asked whether it has a usage block, and the answer
    for nearly all of them is no."""
    if not line.startswith(b"data:") or b'"usage"' not in line:
        return None
    try:
        event = json.loads(line[5:].strip())
    except ValueError:
        return None
    usage = event.get("usage") if isinstance(event, dict) else None
    return usage if isinstance(usage, dict) else None


#: Response headers that say what answered a call, for a caller that reads headers rather than the body.
SERVED_MODEL_HEADER = "x-pramanyx-model"
SERVED_FALLBACK_HEADER = "x-pramanyx-fallback-of"


def _served_note(backend: str, model: str, stood_in: Optional[dict]) -> dict:
    """What the door adds to a reply: the model that answered it, and — when the door's own fallback answered because
    the role's model was out of allowance — the model it stood in for and why. The caller named a ROLE; without this
    its answer foot read "Answered by narrator." (the 2026-12-10 audit), and a fallback the door took was invisible."""
    note: dict = {"model": model, "backend": backend}
    if stood_in:
        note["fallback_of"] = dict(stood_in)
    return note


def _served_headers(note: dict) -> dict:
    heads = {SERVED_MODEL_HEADER: str(note.get("model") or "")}
    stood = note.get("fallback_of") or {}
    if stood.get("model"):
        heads[SERVED_FALLBACK_HEADER] = f"{stood.get('model')}; {stood.get('why') or 'did not answer'}"
    return heads


def _noted(raw: bytes, note: dict) -> bytes:
    """A whole (not streamed) reply with the door's note added, and its `model` the model that answered. A reply
    that is not a JSON object goes through untouched — the note rides the headers too."""
    try:
        reply = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(reply, dict):
        return raw
    reply["model"] = reply.get("model") or note["model"]
    reply["pramanyx"] = note
    return json.dumps(reply).encode()


def _noted_line(line: bytes, note: dict) -> bytes:
    """One line of a server-sent stream, with the door's note added when it is the chunk that carries the usage
    block — the last, which the door asks for (`stream_options.include_usage`). Every other line goes through as it
    came."""
    if not line.startswith(b"data:") or b'"usage"' not in line:
        return line
    try:
        event = json.loads(line[5:].strip())
    except ValueError:
        return line
    if not isinstance(event, dict):
        return line
    event["pramanyx"] = note
    return b"data: " + json.dumps(event).encode() + (b"\r" if line.endswith(b"\r") else b"")


class _StreamedUsage:
    """Reads the usage block out of a server-sent stream as it passes, without holding the stream.

    The bytes go to the caller untouched. A copy is cut into lines, and a `data:` line that carries `usage` is
    parsed; the provider sends it last, because the door asks for it (`stream_options.include_usage`)."""

    def __init__(self, signatures=None) -> None:
        self.signatures = signatures
        self._tail = b""
        self.found: Optional[dict] = None
        self.failed = False

    def feed(self, chunk: bytes) -> None:
        *lines, self._tail = (self._tail + chunk).split(b"\n")
        for line in lines:
            usage = _usage_on(line)
            if usage is not None:
                self.found = usage

    def relay(self, chunk: bytes, note: dict) -> bytes:
        """`feed`, and the bytes to hand on: every whole line so far, the usage chunk with the door's note added
        (`_noted_line`). A part line waits for the rest of itself; `rest` hands on what is left at the end."""
        *lines, self._tail = (self._tail + chunk).split(b"\n")
        out = []
        for line in lines:
            usage = _usage_on(line)
            if usage is not None:
                self.found = usage
            if line.startswith(b"data:") and b'"error"' in line:
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    event = None
                if isinstance(event, dict) and event.get("error"):
                    self.failed = True
            if self.signatures and line.startswith(b"data:"):
                self.signatures.capture(line[5:])
            out.append(_noted_line(line, note))
        return b"".join(part + b"\n" for part in out)

    def rest(self) -> bytes:
        tail, self._tail = self._tail, b""
        return tail


@router.post("/llm/door/v1/chat/completions")
async def door_chat(request: Request):
    """One chat-completions call, made by Pramanyx with the organisation's model for the role named in `model`."""
    from pramanyx.govern.outbound import OutboundBlocked, external_call
    from pramanyx.llm.provider import record_door_call

    unkeyed = _unkeyed(request)
    if unkeyed is not None:
        return unkeyed
    closed = _off()
    if closed is not None:
        return closed
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        return _said(400, "The door takes a chat-completions request: a JSON object with `messages`.", "bad_request")

    role = _role_of(body.get("model"))
    if role not in ROLES:
        return _said(404, f"The door serves the organisation's roles — {', '.join(ROLES)} — and `model` names one. "
                          f"It does not take a model's own name: the organisation chooses the model for each role.",
                     "unknown_role")
    bound, refusal = _binding(role)
    if refusal is not None:
        return refusal
    # One brain (2026-11-30): a role whose model is out of allowance is served by the platform's own fallback chain,
    # as every call of the platform's is — with the ChatGPT plan spent, every coworker turn failed with its 429 while
    # the platform's own answers went on.
    from pramanyx.llm.provider import door_fallback_bindings, door_quota_spent
    fallbacks = door_fallback_bindings(role)
    stood_in: Optional[dict] = None          # the role's own model, when a fallback answers in its place
    if fallbacks and door_quota_spent(bound[0], model=bound[1]):
        stood_in = {"backend": bound[0], "model": bound[1], "why": "quota_exhausted"}
        bound = fallbacks.pop(0)
    backend, model, url, key = bound

    caller = (request.headers.get(CALLER_HEADER) or "").strip()[:60]
    # The run this call belongs to, when the caller names one: a coworker turn (`cw-…`, and nothing else — a caller
    # cannot file its calls under a run of the platform's own). Unnamed, the call is recorded under no run, as before.
    from pramanyx.routers.coworker import TRACE_NAME
    turn = (request.headers.get(TRACE_HEADER) or "").strip()
    turn = turn if TRACE_NAME.match(turn) else ""
    turn_session = (request.headers.get(SESSION_HEADER) or "").strip()[:80] if turn else ""
    inside = (request.headers.get(SPAN_HEADER) or "").strip() if turn else ""
    inside = inside if _SPAN_NAME.match(inside) else ""
    streamed = bool(body.get("stream"))
    from pramanyx.llm.provider import door_request_shape
    shape = door_request_shape(body)
    system_text = ""
    try:
        from pramanyx.obs import prompt_window
        if prompt_window.consume():          # an operator's capture window: the instructions' words, as ours are kept
            system_text = "\n\n".join(str(m.get("content") or "") for m in body["messages"]
                                        if isinstance(m, dict) and m.get("role") in ("system", "developer"))
            # and what each tool's definition costs, largest first: the tools were 92k of a 105k request (2026-12-02)
            import json as _json
            shape["tools_by_size"] = sorted(
                ((str((t.get("function") or t).get("name") or "?"), len(_json.dumps(t, ensure_ascii=False)))
                 for t in (body.get("tools") or []) if isinstance(t, dict)), key=lambda x: -x[1])
    except Exception as exc:  # noqa: BLE001 — sizes are kept whatever the window says
        from pramanyx.kernel.errors import tolerate
        tolerate(exc, "model door: the prompt capture window could not be read", counter="model_door.capture")
    # What only OpenAI's own platform reads is not sent to anyone else: the shell asks in OpenAI's dialect and sets
    # `store`, and Gemini refuses a request that carries a field it does not know (2026-11-14: every coworker turn
    # failed with "Unknown name \"store\"" once the organisation's model became Gemini).
    upstream = {k: v for k, v in body.items() if backend == "openai" or k not in _OPENAI_PLATFORM_ONLY}
    upstream["model"] = model
    if streamed:
        # Asked for, so the call can be counted: without it a streamed reply says nothing of what it cost.
        upstream["stream_options"] = {**(body.get("stream_options") or {}), "include_usage": True}
    gate = gate_note = None
    started = time.monotonic()
    retry_deadline = started + 15.0

    def settle(*, ok: bool, usage: Optional[dict], error: Optional[BaseException] = None) -> None:
        """Record the call and close the outbound door — once, on every path."""
        from pramanyx import telemetry
        from pramanyx.org.context import reset_session_id, set_session_id

        prompt_tokens, completion_tokens = _usage(usage)
        gate_note.update({"role": role, "streamed": streamed, "prompt_tokens": prompt_tokens,
                     "completion_tokens": completion_tokens})
        # Bound here and not around the request: a streamed reply is settled from the response's own iterator, which
        # does not run in the context the request was read in.
        token = set_session_id(f"coworker:{turn_session}") if turn and turn_session else None
        try:
            with telemetry.bind_trace(turn), telemetry.bind_parent_span(inside):
                try:
                    record_door_call(backend=backend, model=model, role=role, prompt_tokens=prompt_tokens,
                                     completion_tokens=completion_tokens, ms=(time.monotonic() - started) * 1000.0,
                                     ok=ok, error_class=(type(error).__name__ if error else (None if ok else "upstream")),
                                     streamed=streamed, caller=caller, shape=shape, system_text=system_text)
                finally:
                    if error is not None:
                        gate.__exit__(type(error), error, error.__traceback__)
                    else:
                        gate.__exit__(None, None, None)
        finally:
            if token is not None:
                reset_session_id(token)

    from pramanyx.llm.provider import SIGN_IN_BACKENDS

    from pramanyx.llm.tool_signatures import ToolSignatures
    signatures = None

    async def send_once(target: tuple):
        nonlocal signatures
        b, m, u, k = target
        signatures = ToolSignatures(m, turn_session) if b == "gemini" else None
        body_out = {kk: v for kk, v in body.items() if b == "openai" or kk not in _OPENAI_PLATFORM_ONLY}
        body_out["model"] = m
        if signatures:
            from copy import deepcopy
            body_out["messages"] = deepcopy(body_out["messages"])
            signatures.restore(body_out["messages"])
        if streamed:
            body_out["stream_options"] = upstream.get("stream_options")
        heads = {"content-type": "application/json", **({"authorization": f"Bearer {k}"} if k else {})}
        c = _plan_client() if b in SIGN_IN_BACKENDS else _client()
        try:
            return c, await c.send(c.build_request("POST", u, json=body_out, headers=heads), stream=True)
        except BaseException:
            await c.aclose()
            raise

    async def send(target: tuple, spent: str = ""):
        """Retry only a refused inference request. Never replay a started stream."""
        nonlocal gate, gate_note, started
        from pramanyx.llm.provider import _retry_after_header
        attributes = {"role": role, "backend": backend, "model": model, "caller": caller or "unnamed"}
        if spent:
            attributes["fallback_of"] = role
        attempt = 0
        while True:
            gate = external_call("model_door", "chat.completions", attributes=attributes)
            try:
                gate_note = gate.__enter__()
            except OutboundBlocked as exc:
                return _said(429, f"A usage cap stopped this call before it was sent: {exc.reason}", "usage_cap")
            started = time.monotonic()
            try:
                client, answer = await send_once(target)
            except BaseException as exc:
                settle(ok=False, usage=None, error=exc)
                if not isinstance(exc, Exception):
                    raise
                if spent:
                    return _said(502, _spent_said(spent, model, type(exc).__name__), "fallback_unreachable")
                return _said(502, f"The organisation's model provider ({backend}) did not answer: {type(exc).__name__}.",
                             "provider_unreachable")
            if answer.status_code not in (502, 503, 504) or attempt >= 2:
                return client, answer
            refusal = httpx.HTTPStatusError("Provider unavailable", request=answer.request, response=answer)
            delay = max(_retry_after_header(refusal) or 0, 2 ** attempt + random.uniform(0, 0.5))
            if time.monotonic() + delay >= retry_deadline:
                return client, answer
            try:
                await answer.aclose()
                await client.aclose()
            finally:
                settle(ok=False, usage=None, error=refusal)
            attempt += 1
            await asyncio.sleep(delay)
            if await request.is_disconnected():
                return _said(499, "The caller disconnected.", "cancelled")
            if time.monotonic() >= retry_deadline:
                return _said(503, "The provider is temporarily unavailable.", "provider_unavailable")
            closed = _off()
            if closed is not None:
                return closed

    result = await send(bound)
    if isinstance(result, JSONResponse):
        return result
    client, answer = result

    # Refused for a spent allowance, before a byte was relayed: the next link of the chain answers instead — and when
    # none can, the caller is told so in a sentence. Until 2026-12-09 a spent primary with no usable fallback (none
    # set, or the fallback cooling down too) handed the coworker the provider's raw 429 — JSON on the person's screen,
    # saying "calls go to the fallback" over a turn no fallback had answered (the 2026-12-08 audit).
    retry_headers = {k: answer.headers[k] for k in ("retry-after", "retry-after-ms") if k in answer.headers}
    if answer.status_code in (402, 429):
        first_status = answer.status_code
        first_type = answer.headers.get("content-type", "application/json")
        try:
            refused = await answer.aread()
        finally:
            await answer.aclose()
            await client.aclose()
        settle(ok=False, usage=None)
        if not door_quota_spent(backend, refused, model):          # a throttle, not a spent allowance: the caller's to retry
            return StreamingResponse(iter([refused]), status_code=first_status, media_type=first_type,
                                     headers=retry_headers)
        spent_model = model
        if not fallbacks:
            return _said(429, _spent_said(spent_model), "allowance_spent")
        stood_in = {"backend": backend, "model": spent_model, "why": "quota_exhausted"}
        backend, model, url, key = fallbacks.pop(0)
        logger.info("model door: %s is out of allowance; the fallback %s answers", role, backend)
        result = await send((backend, model, url, key), spent_model)
        if isinstance(result, JSONResponse):
            return result
        client, answer = result
        if answer.status_code >= 400:
            status = answer.status_code
            try:
                await answer.aread()
            finally:
                await answer.aclose()
                await client.aclose()
            settle(ok=False, usage=None)
            return _said(429 if status in (402, 429) else 502, _spent_said(spent_model, model, f"HTTP {status}"),
                         "fallback_refused")

    if answer.status_code >= 400 or not streamed:
        try:
            raw = await answer.aread()
        finally:
            await answer.aclose()
            await client.aclose()
        ok = answer.status_code < 400
        usage = None
        if ok:
            if signatures:
                signatures.capture(raw)
            try:
                usage = json.loads(raw).get("usage")
            except (ValueError, AttributeError):
                usage = None
        settle(ok=ok, usage=usage)
        note = _served_note(backend, model, stood_in)
        return StreamingResponse(iter([_noted(raw, note) if ok else raw]), status_code=answer.status_code,
                                 media_type=answer.headers.get("content-type", "application/json"),
                                 headers=_served_headers(note) if ok else retry_headers)

    reader = _StreamedUsage(signatures)
    note = _served_note(backend, model, stood_in)

    async def relay() -> AsyncIterator[bytes]:
        failed: Optional[BaseException] = None
        try:
            # SSE framing applies to decoded text. Passing compressed wire bytes
            # through without Content-Encoding leaves clients waiting for a finish event.
            async for chunk in answer.aiter_bytes():
                handed = reader.relay(chunk, note)
                if handed:
                    yield handed
            rest = reader.rest()
            if rest:
                yield rest
        except BaseException as exc:                 # the caller hanging up counts: the call was made, in part
            failed = exc
            raise
        finally:
            await answer.aclose()
            await client.aclose()
            if isinstance(failed, Exception):
                settle(ok=False, usage=reader.found, error=failed)
            else:
                settle(ok=failed is None and not reader.failed, usage=reader.found)

    return StreamingResponse(relay(), status_code=answer.status_code,
                             media_type=answer.headers.get("content-type", "text/event-stream"),
                             headers=_served_headers(note))
