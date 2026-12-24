"""One stateless inference decision for a Coworker team stage.

The route verifies the loopback client and obtains per-run consent for the
personal CLI. Recheck the install, policy and run's binding on every call.
"""

from __future__ import annotations

import json
import time
from contextvars import ContextVar

from pydantic import BaseModel

from pramanyx.evals.enterprise import provider
from pramanyx.govern.outbound import OutboundBlocked, external_call
from pramanyx.llm import org_config
from pramanyx.llm import provider as llm_provider
from pramanyx.org.context import current_org_id
from pramanyx.orgsettings.allows import allow_state, allows
from pramanyx.security.authz import require_identity_enabled
from pramanyx.security.exposure import bind_host, on_this_machine
from pramanyx.security.oidc import hosted

scheduled_team = ContextVar("scheduled_team", default=False)


def personal(label: str) -> bool:
    # A signed-in plan is personal even when its model is also available
    # through a separate organization API key.
    return provider.personal(label) or label.startswith("chatgpt/")


class TeamInferenceUnavailable(RuntimeError):
    """Only sanitized, actionable provider diagnostics can reach a conversation."""


def _organization_key(binding: provider.Binding) -> bool:
    """Never take the installation's personal fallback key into an unattended task."""
    import secrets
    from pramanyx.secretvault import decrypt_secret, is_encrypted

    org = current_org_id()
    config = org_config._row(org) if org else None
    if not config or config["backend"] != binding.backend or config["updated_at"] != org_config.config_stamp(org):
        return False
    sealed = config["keys"].get(binding.backend)
    if not is_encrypted(sealed):
        return False
    expected = decrypt_secret(sealed)
    return bool(expected and secrets.compare_digest(expected, binding.key.get_secret_value()))


def _binding() -> provider.Binding | None:
    if allows("coworker_models"):
        binding = provider.configured_binding()
        if scheduled_team.get() and (
            not binding or personal(binding.label)
            or (binding.key and not _organization_key(binding))
            or binding.backend in llm_provider.SIGN_IN_BACKENDS
            or not allows("scheduled_model_work")
        ):
            return None
        return binding
    if scheduled_team.get():
        return None
    if allow_state("coworker_models")["set"] or org_config.overlay_for(
        current_org_id()
    ).get("backend"):
        return None
    # Single-operator installs only. An explicit policy always takes precedence.
    if hosted() or require_identity_enabled() or not on_this_machine(bind_host()):
        return None
    # Use the operator's selected plan only on the same computer as the
    # signed-in operator. Never silently change accounts if it expires.
    if llm_provider.active_backend() == "chatgpt":
        return provider.configured_binding()
    return provider.local_binding()


def model() -> str:
    """The exact label to pin to a run, or an empty string when unavailable."""
    try:
        binding = _binding()
        return binding.label if binding else ""
    except Exception:
        return ""


def ask(
    system: str, payload: dict, schema: type[BaseModel], expected_model: str
) -> tuple[BaseModel, dict]:
    """Send only this stage's input, using the same binding checked here."""
    started = time.monotonic()
    try:
        binding = _binding()
    except Exception:
        binding = None
    if not binding or binding.label != expected_model:
        raise RuntimeError(
            "Inference access or model changed. Refresh and plan a new run."
        )
    try:
        prompt = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("The team request contains invalid input.") from None

    try:
        with external_call(
            "model_door",
            "responses",
            attributes={
                "backend": binding.backend,
                "model": binding.name,
                "caller": "coworker",
            },
        ):
            _, decision, usage = provider.structured(
                binding, system, prompt, schema, role="coworker_team", started=started
            )
    except provider.LocalInferenceError as exc:
        raise TeamInferenceUnavailable(
            f"{exc} Check the local CLI sign-in or ask an administrator to enable "
            "organization models for Coworker."
        ) from None
    except OutboundBlocked:
        raise RuntimeError("A usage cap blocked this team request.") from None
    return decision, usage
