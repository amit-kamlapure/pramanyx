"""Every industry package the repository ships can be read as its industry — a draft too.

Found 2026-12-08: `packs/banking` (a draft, written by the IP-4 generator) shipped with the full typed anatomy and no
`industry.json`, so Settings listed it "invalid" ("an industry package needs industry.json (an object)"). The resolver
skips a draft, so nothing at runtime said so — and the person whose review would have activated it (§3.17 gate 6) would
have activated a package no agent could read as an industry. A draft is held to the same file an active package is.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from pramanyx.packs import knowledge
from pramanyx.packs.validate import validate_pack

PACKS = Path(__file__).resolve().parents[2] / "packs"


def _industry_packages() -> list[Path]:
    found = []
    for manifest in sorted(PACKS.glob("*/pack.yaml")):
        if (yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}).get("layer") == "industry":
            found.append(manifest.parent)
    return found


def test_the_population_is_the_shipped_industry_packages():
    names = {p.name for p in _industry_packages()}
    assert {"airline", "banking", "saas"} <= names, names      # active ones and the one draft


@pytest.mark.parametrize("directory", _industry_packages(), ids=lambda p: p.name)
def test_a_shipped_industry_package_validates_and_names_the_files_it_carries(directory):
    report = validate_pack(directory)
    assert report.ok, f"{directory.name}: {report.errors}"
    curated = json.loads((directory / "industry.json").read_text(encoding="utf-8"))
    assert curated.get("industry") and curated.get("aliases"), "an industry nobody can name is matched by nothing"
    carried = sorted(p.stem for p in (directory / "kb").glob("*.json"))
    assert sorted(curated.get("kb_files") or []) == carried


def test_banking_once_activated_is_read_as_its_industry_with_its_typed_metrics(tmp_path, monkeypatch):
    """What the reviewer's activation would do: the resolver takes it, with no problem named, and the twelve
    recipes come from `metrics/*.yaml` (cited, gate-measured) — `industry.json` repeats none of them."""
    from pramanyx.business_profile import metric_kb

    root = tmp_path / "packs"
    shutil.copytree(PACKS / "banking", root / "banking")
    manifest = root / "banking" / "pack.yaml"
    text = manifest.read_text(encoding="utf-8")
    assert "\nstatus: draft\n" in text
    manifest.write_text(text.replace("\nstatus: draft\n", "\nstatus: active\n"), encoding="utf-8")
    monkeypatch.setenv("PRAMANYX_PACKS_DIR", str(root))
    monkeypatch.setenv("PRAMANYX_IMPORTED_PACKS_DIR", str(tmp_path / "imported"))
    knowledge.reset()
    try:
        assert knowledge.problems() == ()
        assert [kb["id"] for kb in knowledge.industry_kbs()] == ["banking"]
        assert (metric_kb.match_industry("Retail Banking") or {}).get("id") == "banking"
        names = {m["name"] for m in metric_kb.curated_metrics("banking")}
        assert len(names) == 12 and "Net interest margin" in names, names
    finally:
        knowledge.reset()
