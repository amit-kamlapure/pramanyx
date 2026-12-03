"""A page the platform refuses is a draft to fix, not a tool to stop (2026-12-02: the review's rebuild had two pages
refused before their test, the loop's two-refusal stop then silenced app_write, and the model wrote the whole page fifteen
times more, none of them read — and the build's frames said "refused, 1 point" without the point)."""
from pramanyx.apps import build


def _specs(frames):
    specs, _ = build.tools("c1", "local", prompt="p", approved_by="user:t", built_by={}, hear=frames.append)
    return {s.name: s for s in specs}


def test_a_written_page_and_a_kept_spec_are_never_stopped_for_their_refusals():
    assert _specs([])["app_write"].concludes
    specs, _ = build.compose_tools("c1", "local", approved_by="user:t", built_by={})
    assert {s.name: s for s in specs}["app_keep"].concludes


def test_a_refused_page_says_every_point_in_its_frame():
    frames: list = []
    out = _specs(frames)["app_write"].run({"title": "T", "html": "<div>no document</div>"})
    assert out["kept"] is False and out["refused"]
    refused = [f for f in frames if f["type"] == "refused"]
    assert refused and refused[0]["said"] == out["refused"] and refused[0]["points"] == len(out["refused"])
