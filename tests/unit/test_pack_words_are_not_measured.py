"""An object's question words are the vocabulary people ask with, not a claim a package's measurement covers: adding
them leaves the package's fingerprint — and its measurement receipts — as they were (2026-12-01: the airline and
banking packs' words were reverted once because the fingerprint hashed every byte of ontology.yaml)."""
from __future__ import annotations

import shutil
from pathlib import Path

from pramanyx.packs.gate4 import package_fingerprint

REPO = Path(__file__).resolve().parents[2]


def test_words_lines_do_not_change_a_packages_fingerprint_and_a_real_change_does(tmp_path):
    pack = tmp_path / "airline"
    shutil.copytree(REPO / "packs" / "airline", pack)
    before = package_fingerprint(pack)
    text = (pack / "ontology.yaml").read_text()
    stripped = "\n".join(line for line in text.split("\n") if not line.strip().startswith("words:"))
    (pack / "ontology.yaml").write_text(stripped)
    assert package_fingerprint(pack) == before, "the words are not what was measured"
    (pack / "ontology.yaml").write_text(stripped.replace("aliases:", "aliases: [renamed_table]\n    old_aliases:", 1))
    assert package_fingerprint(pack) != before, "a change to what is measured still moves it"
