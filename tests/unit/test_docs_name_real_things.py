"""The documents a newcomer reads first name only things that exist.

The audit of 2026-12-08 found FEATURES.md describing the platform of four months earlier: five files that were
gone, routes and switches that had been removed, and `docs/` files cited from three documents that the repository
does not hold. Nothing checked, so nothing failed.

This holds FEATURES.md, README.md, AGENTS.md and ROADMAP.md to three rules:

* every repository path they name exists (a path in backticks, or the target of a relative link);
* every `docs/…` file they cite exists, in backticks or not;
* every HTTP route FEATURES.md names as `METHOD /path` is in the app's route table.

What it cannot check is whether a sentence about a file is TRUE; that stays a reader's job. A path that is
generated at run time (an install's state, a log, a build's output) is not a claim about the tree and is skipped
by prefix, each prefix with its reason below.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: The documents held to the rules, and the ones whose routes are checked.
DOCS = ("FEATURES.md", "README.md", "AGENTS.md", "ROADMAP.md")
ROUTE_DOCS = ("FEATURES.md",)

#: A token is read as a repository path when it starts with one of these…
_TOP = ("pramanyx/", "web/", "tests/", "evals/", "scripts/", "docs/", "packs/", "coworker/", "bots/",
        ".github/", "data/shipped/")
#: …or ends with one of these and holds a slash.
_EXT = (".py", ".ts", ".tsx", ".mjs", ".js", ".md", ".json", ".jsonl", ".yml", ".yaml", ".sh", ".toml", ".css",
        ".plist", ".png", ".mp4", ".txt")
#: Named at the root with no slash.
_ROOT_FILES = {"FEATURES.md", "README.md", "AGENTS.md", "ROADMAP.md", "CONTRIBUTING.md", "SECURITY.md", "SKILL.md",
               "CHANGELOG.md", "CODE_OF_CONDUCT.md", "LICENSE", "NOTICE", "llms.txt", ".env.example",
               "docker-compose.yml", "pyproject.toml", "uv.lock", "install.sh", "install.ps1", "start.sh"}
#: Where a short path may be rooted: the docs write `kernel/flags.py` for `pramanyx/kernel/flags.py`.
_ROOTS = ("", "pramanyx/", "web/")
#: Generated at run time, so absent from a clean checkout by design.
_GENERATED = (
    "data/",                 # an install's own state — all but data/shipped/, which _TOP names
    ".pramanyx/",            # the installer's logs and private Node.js
    "backups/",              # inside the state folder
    "qdrant/",               # the embedded vector store
    "web/.next/", ".next/",  # the web build
    ".venv/",
)

_BACKTICK = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_SRC = re.compile(r"(?:src|srcset|href)=\"([^\"]+)\"")
_DOCS_FILE = re.compile(r"(?<![\w/.-])docs/[A-Za-z0-9_./-]+\.(?:md|json|html|plist)")
_ROUTE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE) (/[A-Za-z0-9_{}/.\-]*)")


def _text(name: str) -> str:
    return (REPO / name).read_text(encoding="utf-8")


def _clean(token: str) -> str:
    """The path inside a backticked token: no symbol after it, no line number, no query, no trailing dot."""
    token = token.strip().split(" ")[0]
    token = token.split("#")[0].split("?")[0]
    token = re.sub(r":[A-Za-z_0-9.:-]*$", "", token)     # `file.py:func`, `file.py:12`, `pkg/trust:verify`
    return token.rstrip(".,;")


def _is_path(token: str) -> bool:
    if not token or any(c in token for c in "<>*{}…$~ ") or "://" in token or token.startswith(("/", "@", "-")):
        return False
    if token in _ROOT_FILES:
        return True
    if token.startswith(_GENERATED) and not token.startswith("data/shipped/"):
        return False
    if token.startswith(_TOP):
        return True
    return "/" in token and token.endswith(_EXT)


def _exists(token: str) -> bool:
    return any((REPO / (root + token)).exists() for root in _ROOTS)


def named_paths(text: str) -> set[str]:
    """Every repository path ``text`` names: in backticks, as a relative link's target, or as an image's source."""
    found: set[str] = set()
    for raw in _BACKTICK.findall(text) + _LINK.findall(text) + _SRC.findall(text):
        for part in raw.split(","):                       # a srcset, or two paths in one pair of backticks
            token = _clean(part)
            if _is_path(token):
                found.add(token)
    found.update(m.group(0) for m in _DOCS_FILE.finditer(text))
    return found


def missing_paths(text: str) -> list[str]:
    return sorted(p for p in named_paths(text) if not _exists(p))


def named_routes(text: str) -> set[tuple[str, str]]:
    return {(m.group(1), m.group(2).rstrip(".")) for m in _ROUTE.finditer(text)}


def _shape(path: str) -> str:
    """A route with its parameter names dropped: a document may call `{inv_id}` what the code calls `{id}`."""
    return re.sub(r"\{[^}]*\}", "{}", path.rstrip("/") or "/")


@pytest.fixture(scope="module")
def route_table() -> set[tuple[str, str]]:
    # tests/conftest.py has already pointed every store, and the data home, at a scratch directory. This names
    # the data home again so the import below cannot open a person's install even if that ever changes.
    home = os.environ.get("PRAMANYX_HOME", "")
    assert home and Path.home() / ".pramanyx" not in Path(home).parents and Path(home) != Path.home() / ".pramanyx", (
        "PRAMANYX_HOME must name a scratch directory before the app is imported")
    from pramanyx.api import app
    return {(m, _shape(r.path)) for r in app.routes for m in (getattr(r, "methods", None) or ())}


@pytest.mark.parametrize("name", DOCS)
def test_every_path_a_document_names_exists(name: str) -> None:
    assert (REPO / name).exists(), f"{name} is cited by AGENTS.md and must exist"
    missing = missing_paths(_text(name))
    assert not missing, (
        f"{name} names {len(missing)} path(s) the repository does not hold: {missing}. "
        "Point each at the file that holds it now, or take the citation out.")


@pytest.mark.parametrize("name", ROUTE_DOCS)
def test_every_route_a_document_names_is_served(name: str, route_table: set[tuple[str, str]]) -> None:
    routes = named_routes(_text(name))
    assert routes, f"{name} names no route at all — the pattern stopped matching"
    gone = sorted(f"{m} {p}" for m, p in routes if (m, _shape(p)) not in route_table)
    assert not gone, f"{name} names route(s) the app does not serve: {gone}"


def test_the_documents_name_enough_to_be_worth_checking() -> None:
    """A pattern that quietly matched nothing would pass every test above."""
    assert len(named_paths(_text("FEATURES.md"))) >= 60
    assert len(named_routes(_text("FEATURES.md"))) >= 25
    assert len(named_paths(_text("README.md"))) >= 10


# ── the checks themselves, each shown to fail on what it exists to catch ──────────────────────────────────────

def test_a_file_that_does_not_exist_is_caught() -> None:
    text = "See `pramanyx/agent/no_such_module.py` and [the plan](docs/NO_SUCH_PLAN_2026-01-01.md)."
    assert missing_paths(text) == ["docs/NO_SUCH_PLAN_2026-01-01.md", "pramanyx/agent/no_such_module.py"]


def test_a_docs_file_cited_without_backticks_is_caught() -> None:
    assert missing_paths("the study (docs/NO_SUCH_STUDY.md) says so") == ["docs/NO_SUCH_STUDY.md"]


def test_a_short_path_is_found_under_the_package() -> None:
    assert missing_paths("`kernel/flags.py` and `lib/format.ts`") == []
    assert missing_paths("`kernel/no_such_file.py`") == ["kernel/no_such_file.py"]


def test_a_symbol_after_a_path_is_not_part_of_it() -> None:
    assert named_paths("`pramanyx/kernel/flags.py:651` `pramanyx/sql/safety.py:preflight_repair`") == {
        "pramanyx/kernel/flags.py", "pramanyx/sql/safety.py"}


def test_generated_state_and_placeholders_are_not_claims_about_the_tree() -> None:
    assert named_paths("`data/agents.db` `.pramanyx/logs/` `packs/*/kb/*.json` `~/pramanyx` `data/qdrant`") == set()
    assert named_paths("`data/shipped/ontology_overrides/`") == {"data/shipped/ontology_overrides/"}


def test_a_route_the_app_does_not_serve_is_caught(route_table: set[tuple[str, str]]) -> None:
    routes = named_routes("`POST /ask` and `GET /no/such/route/{id}` and `GET /receipt/{id}`.")
    assert routes == {("POST", "/ask"), ("GET", "/no/such/route/{id}"), ("GET", "/receipt/{id}")}
    gone = {(m, p) for m, p in routes if (m, _shape(p)) not in route_table}
    assert gone == {("GET", "/no/such/route/{id}")}
