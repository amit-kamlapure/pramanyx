"""One stateless inference decision for a Coworker team stage.

The route verifies the loopback client and obtains per-run consent for the
personal CLI. Recheck the install, policy and run's binding on every call.
"""

from __future__ import annotations

import json
import time

from pydantic import BaseModel

from pramanyx.evals.enterprise import provider
from pramanyx.govern.outbound import OutboundBlocked, external_call
from pramanyx.llm import org_config
from pramanyx.org.context import current_org_id
from pramanyx.orgsettings.allows import allow_state, allows

personal = provider.personal


def _binding() -> provider.Binding | None:
    if allows("coworker_models"):
        return provider.configured_binding()
    if allow_state("coworker_models")["set"] or org_config.overlay_for(
        current_org_id()
    ).get("backend"):
        return None
    # Single-operator installs only. An explicit policy always takes precedence.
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
    except OutboundBlocked:
        raise RuntimeError("A usage cap blocked this team request.") from None
    return decision, usage
