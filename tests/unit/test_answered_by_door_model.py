"""An answer names the model that wrote it, not the role a model door was asked for (deep-analysis audit 2026-12-10).

The scratch install's models ran through another install's model door, bound by ROLE (`narrator`), and every answer
foot read "Answered by narrator." The door now says what answered (`routers/model_door._served_note`); the provider
records that name, and the door's own fallback, where the receipt reads it (`kernel.metering.answered_by`).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from pramanyx.kernel import metering
from pramanyx.llm import provider


@pytest.fixture
def run():
    token = metering.start()
    yield
    metering.reset(token)


def _answered(raw, model="narrator", backend="live-plan-door"):
    provider._record_llm_call(backend=backend, model=model, role="narrator", prompt_tokens=3, completion_tokens=2,
                              ms=5.0, raw=raw)
    return metering.answered_by()


def test_a_role_bound_binding_names_the_model_the_reply_names(run):
    said = _answered(SimpleNamespace(model="gpt-6-luna", model_extra={}))
    assert said["id"] == "gpt-6-luna" and said["said"] == "Answered by gpt-6-luna."


def test_the_doors_note_names_the_model_and_its_fallback(run):
    note = {"model": "nvidia/nemotron-3-ultra-550b-a55b", "backend": "nvidia-nim",
            "fallback_of": {"backend": "chatgpt", "model": "gpt-6-luna", "why": "quota_exhausted"}}
    said = _answered(SimpleNamespace(model="nvidia/nemotron-3-ultra-550b-a55b", model_extra={"pramanyx": note}))
    assert said["id"] == "nvidia/nemotron-3-ultra-550b-a55b" and said["fallback"] is True
    assert said["said"] == ("Answered by nvidia/nemotron-3-ultra-550b-a55b — the fallback; gpt-6-luna is out of its "
                            "allowance.")


def test_a_streamed_chunk_as_a_dict_is_read_too():
    assert provider.served_by({"model": "gpt-6-luna"}, "coder") == ("gpt-6-luna", None)


def test_a_binding_to_a_real_model_keeps_its_configured_name(run):
    """A provider's dated alias for the same model is not another model: only a role is replaced."""
    said = _answered(SimpleNamespace(model="gpt-4o-2024-08-06", model_extra={}), model="gpt-4o", backend="openai")
    assert said["id"] == "gpt-4o"


def test_no_reply_keeps_the_binding(run):
    assert _answered(None)["id"] == "narrator"


def test_the_door_roles_are_the_providers_roles():
    from pramanyx.routers import model_door
    assert tuple(model_door.ROLES) == provider.DOOR_ROLES == ("coder", "narrator", "fast")
