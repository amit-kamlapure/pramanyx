"""Independent, tool-free inference requests and the enterprise eval planning policy."""

from __future__ import annotations

import json
import logging
import os
from contextlib import nullcontext
import subprocess
import time
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from pramanyx.kernel import metering
from pramanyx.llm import chatgpt_plan, org_config, provider
from pramanyx.org.context import current_org_id

__all__ = [
    "model",
    "decide",
    "Binding",
    "configured_binding",
    "local_binding",
    "structured",
]

_LOCAL = "personal-cli"


@dataclass(frozen=True)
class Binding:
    backend: str
    name: str
    key: SecretStr = field(default=SecretStr(""), repr=False)

    @property
    def label(self) -> str:
        return f"{self.backend}/{self.name}"


class _Action(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: int
    action: str
    tools: list[str]
    message: str


class _Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    actions: list[_Action]


def personal(label: str) -> bool:
    return label.startswith(_LOCAL + "/")


def configured_binding() -> Binding | None:
    """Resolve the active provider only. Never reach into other saved accounts."""
    backend = provider.active_backend()
    if backend == "chatgpt" and not chatgpt_plan.is_signed_in():
        return None
    if backend in provider.NEEDS_KEY and not provider.usable_key(backend):
        return None
    for role in ("fast", "narrator", "coder"):
        try:
            name = provider.require_model(backend, role)
            break
        except provider.NoModelConfigured:
            logging.getLogger(__name__).debug("No evaluation model configured for %s", role)
    else:
        return None
    if backend == "openai":
        base, key = provider.endpoint_for(backend)
        if base.rstrip("/") == chatgpt_plan.API_BASE and key.strip():
            return Binding(backend, name, SecretStr(key))
    return Binding(backend, name)


def local_binding() -> Binding | None:
    """Discover the CLI without reading any provider configuration or credentials."""
    return Binding(_LOCAL, "plan default") if _local_cli() else None


def _binding() -> Binding | None:
    """An organisation pin forbids personal inference."""
    pinned = bool(org_config.overlay_for(current_org_id()).get("backend"))
    binding = configured_binding()
    if pinned or binding:
        return binding
    return local_binding()


def model() -> str:
    """Configured provider/model, without a network probe or token refresh."""
    try:
        binding = _binding()
        return binding.label if binding else ""
    except Exception:
        return ""


def _complete(
    name: str,
    token: str,
    system: str,
    prompt: str,
    output_schema: dict,
    format_name: str,
) -> tuple[str, dict]:
    # Use the plan's native Responses wire for both bindings. The Chat Completions
    # translation generates a local id in place of the original response id.
    body = {
        "model": name,
        "stream": True,
        "store": False,
        "instructions": system,
        "input": [{"role": "user", "content": prompt}],
        "text": {
            "format": {
                "type": "json_schema",
                "name": format_name,
                "strict": True,
                "schema": output_schema,
            }
        },
    }
    effort = os.getenv("PRAMANYX_REASONING_EFFORT", "").strip().lower()
    if effort in {"low", "medium", "high"}:
        body["reasoning"] = {"effort": effort}
    headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}
    deadline = time.monotonic() + 60
    chunks = []
    with httpx.stream(
        "POST",
        f"{chatgpt_plan.API_BASE}/responses",
        json=body,
        headers=headers,
        timeout=httpx.Timeout(60, connect=10),
        follow_redirects=False,
    ) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if time.monotonic() > deadline:
                raise TimeoutError
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            event = json.loads(data)
            kind = event.get("type")
            if kind == "response.output_text.delta":
                chunks.append(event["delta"])
            elif kind in ("response.output_item.added", "response.output_item.done"):
                if event["item"]["type"] not in ("message", "reasoning"):
                    raise ValueError("Unexpected tool call")
            elif kind == "response.completed":
                return "".join(chunks), event["response"]
            elif kind in (
                "error",
                "response.failed",
                "response.incomplete",
                "response.refusal.done",
            ):
                break
    raise ValueError("Incomplete planning response")


def decide(system: str, prompt: str) -> tuple[str, dict]:
    """Return the unmodified, validated JSON and usage for this request only."""
    started = time.monotonic()
    try:
        binding = _binding()
    except Exception:
        binding = None
    if not binding:
        raise RuntimeError(
            "Inference unavailable. Check the configured model and spending limits."
        )
    raw, _, usage = structured(
        binding, system, prompt, _Plan, role="enterprise_eval", started=started
    )
    return raw, usage


class LocalInferenceError(RuntimeError):
    """Only fixed, user-facing CLI diagnostics may cross the request boundary."""


def _respond(binding, system, prompt, output_schema, evaluation, role, started):
    """One tool-free decision. A gateway refusal before SSE can be retried once."""
    from pramanyx.govern.outbound import external_call
    from pramanyx.kernel import cancellation

    prefix = "Independent evaluation" if evaluation else "Independent request"
    instructions = f"{prefix} {uuid4().hex}.\n{system}"
    for attempt in range(2):
        if attempt:
            cancellation.checkpoint()
            metering.check_budget()
            if configured_binding() != binding:
                raise RuntimeError("Inference binding changed")
        gate = external_call("model_door", "responses.retry", attributes={
            "backend": binding.backend, "model": binding.name, "caller": role,
        }) if attempt else nullcontext()
        token = (chatgpt_plan.access_token() if binding.backend == "chatgpt"
                 else binding.key.get_secret_value())
        try:
            with gate:
                raw, response = _complete(binding.name, token, instructions, prompt, output_schema,
                                          "actions_plan" if evaluation else "structured_output")
                return raw, response, attempt
        except httpx.HTTPStatusError as exc:
            if attempt or exc.response.status_code not in (502, 503, 504):
                raise
            delay = max(1.0, provider._retry_after_header(exc) or 0.0)
            if time.monotonic() + delay >= started + 15:
                raise
            time.sleep(delay)


def structured(
    binding: Binding,
    system: str,
    prompt: str,
    schema: type[BaseModel],
    *,
    role: str,
    started: float,
) -> tuple[str, BaseModel, dict]:
    """Use one pinned binding. Keep the original JSON for enterprise replay."""
    retries = 0
    try:
        backend, name = binding.backend, binding.name
        metering.check_budget()
        evaluation = role == "enterprise_eval"
        if backend not in (_LOCAL, "chatgpt") and not binding.key.get_secret_value():
            # The shared structured completion path owns metering and validation.
            # Never fail over to another provider inside a pinned workflow.
            if backend != provider.active_backend():
                raise RuntimeError
            client = provider.LLMProvider(backend, "fast", model=name)
            decision = client.complete_pinned(system, prompt, schema)
            return (
                decision.model_dump_json(),
                decision,
                {
                    "model": binding.label,
                    "duration_ms": round((time.monotonic() - started) * 1000),
                    "input_tokens": None,
                    "output_tokens": None,
                },
            )
        if evaluation:
            output_schema = schema.model_json_schema()
        else:
            # Match the SDK's strict format, including nested models and optional fields.
            from openai.lib._pydantic import to_strict_json_schema

            output_schema = to_strict_json_schema(schema)
        if backend == _LOCAL:
            raw, response = _local_plan(
                name, system, prompt, output_schema, personal=not evaluation
            )
        elif backend in ("chatgpt", "openai"):
            raw, response, retries = _respond(binding, system, prompt, output_schema, evaluation, role, started)
        else:
            raise RuntimeError
        duration = round((time.monotonic() - started) * 1000)
        counts = response.get("usage") or {}
        served = response.get("model") or name
        usage = {
            "model": f"{backend}/{served}",
            "duration_ms": duration,
            "input_tokens": counts.get("input_tokens"),
            "output_tokens": counts.get("output_tokens"),
        }
        if retries:
            usage["gateway_retries"] = retries
        if response.get("id") or not evaluation:
            usage["response_id"] = response.get("id")
        metering.record_llm(
            usage["input_tokens"] or 0, usage["output_tokens"] or 0, duration
        )
        if evaluation:
            metering.record_model(backend, served, role)
        else:
            # The door record also attributes the answering model to the current run.
            provider.record_door_call(
                backend=backend,
                model=served,
                role=role,
                caller="coworker",
                prompt_tokens=usage["input_tokens"],
                completion_tokens=usage["output_tokens"],
                ms=duration,
                streamed=backend != _LOCAL,
            )
        metering.check_budget()
        return raw, schema.model_validate_json(raw), usage
    except LocalInferenceError:
        raise
    except RuntimeError:
        raise RuntimeError(
            "Inference unavailable. Check the configured model and spending limits."
        ) from None
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"Inference planning request failed (HTTP {exc.response.status_code})."
        ) from None
    except (TimeoutError, httpx.TimeoutException, subprocess.TimeoutExpired):
        raise RuntimeError("Inference planning request timed out.") from None
    except (ValidationError, ValueError):
        result = "action plan" if role == "enterprise_eval" else "structured response"
        raise RuntimeError(
            f"Inference did not return a complete, valid {result}."
        ) from None
    except Exception:
        raise RuntimeError(
            "Inference planning is unavailable. Check the configured model and access."
        ) from None


def _local_cli():
    """Only on a loopback-only, single-operator installation. No credentials read by Pramanyx."""
    import shutil
    from pramanyx.security.authz import require_identity_enabled
    from pramanyx.security.exposure import bind_host, on_this_machine

    if require_identity_enabled() or not on_this_machine(bind_host()):
        return None
    return shutil.which("codex")


def _local_plan(
    name: str, system: str, prompt: str, output_schema: dict, *, personal: bool
) -> tuple[str, dict]:
    import os
    import tempfile
    from pathlib import Path

    cli = _local_cli()
    if not cli:
        raise RuntimeError("Personal inference is unavailable here.")
    with tempfile.TemporaryDirectory(prefix="enterprise-plan-") as folder:
        schema = Path(folder) / "schema.json"
        schema.write_text(json.dumps(output_schema))
        args = [
            cli,
            "exec",
            "--ignore-user-config",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--json",
            "--output-schema",
            str(schema),
            "-c",
            "features.shell_tool=false",
            "-c",
            "features.apps=false",
            "-c",
            "features.multi_agent=false",
            "-c",
            'web_search="disabled"',
        ]
        if personal:
            # Use the operator's ChatGPT sign-in only. Do not inherit a provider,
            # API key, previous session, or a user-configured tool integration.
            for setting in (
                'model_provider="openai"',
                'forced_login_method="chatgpt"',
                'history.persistence="none"',
            ):
                args.extend(["-c", setting])
        args.append("-")
        env = {
            k: os.environ[k]
            for k in ("PATH", "HOME", "TMPDIR", "LANG", "CODEX_HOME")
            if k in os.environ
        }
        result = subprocess.run(
            args,
            input="Only return structured decisions. Do not invoke tools.\n"
            + system
            + "\n"
            + prompt,
            cwd=folder,
            env=env,
            capture_output=True,
            text=True,
            timeout=100,
            check=False,
        )
    if result.returncode:
        msg = (result.stderr + " " + result.stdout).lower()
        for key, hint in [
            ("not supported when", "model unavailable for the current plan"),
            ("not supported with", "model unavailable for the current plan"),
            ("unexpected argument", "CLI version mismatch"),
            ("invalid schema", "action schema rejected"),
            ("unsupported value", "model settings unsupported"),
            ("no api key", "sign in required"),
            ("not logged in", "sign in required"),
            ("401", "sign in required"),
            ("requires authentication", "sign in required"),
            ("failed to refresh", "sign in expired"),
            ("403", "request forbidden"),
            ("model_not_found", "model unavailable"),
            ("configuration", "configuration rejected"),
            ("operation not permitted", "OS permission denied"),
            ("stream disconnected", "connection interrupted"),
            ("failed to connect", "cannot reach Inference"),
            ("error sending request", "Inference network error"),
            ("unrecognized", "unsupported option"),
            ("400", "invalid request"),
            ("invalid type", "CLI configuration mismatch"),
        ]:
            if key in msg:
                raise LocalInferenceError(f"Personal inference · {hint}.")
        if "limit" in msg or "429" in msg:
            raise LocalInferenceError(
                "Inference usage limit reached. Check your plan before retrying."
            )
        raise LocalInferenceError(
            "Personal inference did not finish. Check its sign-in and model access."
        )
    answer, usage, ref = None, None, None
    for line in result.stdout.splitlines():
        event = json.loads(line)
        kind = event.get("type")
        if kind == "thread.started":
            ref = event.get("thread_id")
        if kind in ("item.started", "item.updated", "item.completed"):
            item = event.get("item", {})
            if item.get("type") not in ("agent_message", "reasoning"):
                raise ValueError("Unexpected tool call")
            if kind == "item.completed" and item["type"] == "agent_message":
                answer = item["text"]
        if kind == "turn.completed":
            usage = event.get("usage")
    if not answer or not usage or not ref:
        raise ValueError("No completed Inference turn")
    import re

    actual = re.search(r"(?m)^model: (gpt-[a-zA-Z0-9.\-]+)", result.stderr)
    return answer, dict(id=ref, usage=usage, model=actual[1] if actual else name)
