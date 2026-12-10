"""Org / workspace settings — identity, localization, and appearance.

Pramanyx is single-tenant with a multi-Workspace model. These settings follow a
HYBRID scope: an app-wide ``OrgSettings`` singleton holds the defaults, and any
Workspace may override a subset (workspace override > app default > model default).
The same model shape is used for the singleton AND for the resolved *effective*
settings of a workspace.

Override-wins over inference: ``industry`` here, WHEN SET, is authoritative over the
per-connection value ``BusinessProfile`` infers from the data (the user's "org setting
is authoritative" choice). It defaults to ``""`` ( = "not set — use the inferred value")
so merely having a settings object never silently clobbers good inference.

``currency_code`` is the ONE exception, narrowed 2026-09-23. It stays authoritative for
everything that DESCRIBES the organisation — ``org_context`` still says "reports in EUR" —
but it no longer decides the symbol printed against a figure read out of a warehouse.
Nothing in this tree converts currency, so a reporting preference applied to an
unconverted number is a relabel, and a EUR workspace put euro signs on theLook's dollars.
``store.data_currency`` has the rule (a person's confirmation per dataset labels a figure); when a converter exists this can be revisited.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


class Priority(BaseModel):
    """CB-6 — one thing the organisation is trying to do this quarter, written by a person: the
    metric it names, the target, which way is good, by when. Triage counts a finding that bears
    on one; the Briefing says so. Never inferred — people write these (§6 item 20's rule)."""
    metric: str = Field(description="The metric the goal names, as people say it: 'return rate', 'net revenue'")
    target: str = Field(default="", description="The target, as written: '< 8%', '£1.2M', 'down 10%'")
    direction: Literal["", "up", "down"] = Field(default="", description="Which way is good")
    by: str = Field(default="", description="By when, as written: 'Q4', '2026-12-31'")
    note: str = Field(default="", description="Why it matters, one line")


class FeaturedThing(BaseModel):
    """One thing an Area's curators put first on its page (Discover D4, 2026-11-23): its kind as Discover names it and
    its id there."""
    kind: str
    ref: str


class AreaDeclaration(BaseModel):
    """An area of the business as the organisation declares it (the ontology study, Phase 1, 2026-11-17): a new one, or
    an industry package's own (named by its id) given owners or a place under another. Written by a curator, never
    inferred; an area is the glossary's word for a part of the business (`docs/GLOSSARY.md`)."""
    id: str = Field(description="A short id: an industry package's area id to annotate it, or a new one")
    name: str = Field(default="", description="What people call it; empty keeps the package's name")
    question: str = Field(default="", description="The question the area answers, as a person running it asks it")
    parent: str = Field(default="", description="The area it sits under, by id; empty at the top (at most five levels)")
    #: Its Business and Technical contacts (2026-11-25: named so on every page; the fields keep their names) — who
    #: answers for what it means and for its data, and who curates it with the organisation's admins.
    business_owners: list[str] = Field(default_factory=list, description="Its business contacts: who answers for what it means")
    technical_owners: list[str] = Field(default_factory=list, description="Its technical contacts: who answers for its data")
    description: str = Field(default="", description="What the area covers, in its curators' words; its question stays the line under its name")
    featured: list[FeaturedThing] = Field(default_factory=list, description="What its curators put first on its page, in their order")
    icon: str = Field(default="", max_length=32, pattern=r"^([a-z][a-z0-9-]*)?$",
                      description="The glyph its curators chose for it, by the app's icon role; empty keeps the package's")


class OrgSettings(BaseModel):
    """App-wide organization settings (the singleton) and the shape of a
    workspace's resolved effective settings."""

    # ── Identity ──
    company_name: str = Field(default="", description="Display name of the company/organization")
    website: str = Field(default="", description="Primary website URL, e.g. 'https://acme.com'")
    hq_location: str = Field(default="", description="HQ location, e.g. 'London, UK' or 'United States'")
    industry: str = Field(
        default="",
        description=(
            "Industry/vertical. When set, AUTHORITATIVE over the industry that "
            "BusinessProfile infers per connection. Empty = use the inferred value."
        ),
    )

    # ── Localization ──
    currency_code: str = Field(
        default="",
        description=(
            "ISO 4217 reporting currency, e.g. 'GBP'. Describes the ORGANISATION and is "
            "stated as such (org_context: 'reports in GBP'). It does NOT relabel figures "
            "read from a warehouse — nothing converts; a figure carries the currency a "
            "person confirmed for its dataset (store.data_currency). Empty = unset."
        ),
    )
    timezone: str = Field(default="", description="IANA timezone, e.g. 'Europe/London'. Empty = UTC.")
    date_format: str = Field(
        default="",
        description="Display date format token, e.g. 'DD/MM/YYYY', 'MM/DD/YYYY', 'YYYY-MM-DD'. Empty = auto.",
    )
    fiscal_year_start_month: int = Field(
        default=1, ge=1, le=12, description="Month the fiscal year starts (1=January)"
    )

    # ── Appearance ──
    chart_palette: str = Field(
        default="", description="Named chart palette (e.g. 'tableau', 'colorblind'); empty = theme default"
    )
    chat_first_home: bool = Field(
        default=False,
        description=(
            "Land on the conversation instead of the workbench (CA-5 / CI-6b). Off by "
            "default: an org that navigates by the workbench should not have its entry "
            "point moved out from under it by an upgrade."
        ),
    )


    # ── Exploration (the exploration principles §7, 2026-10-08) ──
    exploration_monthly_tokens: int = Field(
        default=0, ge=0,
        description=(
            "The organisation's monthly budget for what the Explorer spends on its own initiative, "
            "in model tokens; 0 = none. A connection may set its own; the tighter holds. A person's "
            "own Start is capped at what is left, and past it runs only when they say to run it anyway."
        ),
    )

    # ── The Briefing (Arc MC, MC-6) ──
    briefing_metric_cap: int = Field(
        default=0, ge=0, le=60,
        description=(
            "How many approved headline metrics a Briefing measures, read by area in the map's order; 0 = the "
            "platform's default, 24. Each metric costs three warehouse queries per Briefing."
        ),
    )

    # ── What Pramanyx may do (ROADMAP §3.65, 2026-10-28) ──
    # The choices an organisation rightly makes differently — data leaving the install, model work nobody asked for, a
    # governance posture. They were flags; an admin sets them here. Unset (None) reads the environment variable of the
    # flag each replaced (`pramanyx.orgsettings.allows`), so an install that ran one that way keeps it until an admin
    # decides; set, the setting is the answer.
    # Audit R11 (2026-12-10): named for what it does. Nothing sends the document to another install — there is no
    # transport; the setting lets this install's summary statistics be exported (`POST /ledger/v1/aggregates/export`),
    # for a person to pass on. It was labelled "Share … with other installs", which shared with nobody.
    share_aggregates: Optional[bool] = Field(
        default=None,
        description="Allow exporting this install's summary statistics — how often packs' claims held, never names, "
                    "ids or values. Nothing sends them anywhere: the export is read here, by a person. Off by default.",
    )
    outside_row_model: Optional[bool] = Field(
        default=None,
        description="Send row text to an outside, cheaper model (TypeSafe's Jev) to judge rows before your own strong "
                    "model. Row text leaves the install. Off by default.",
    )
    reason_to_read_runs: Optional[bool] = Field(
        default=None,
        description="Ask for a reason, recorded with who read it, before anyone reads a run's details or exports the "
                    "ledger. Off by default.",
    )
    scheduled_model_work: Optional[bool] = Field(
        default=None,
        description="Let Pramanyx make model calls nobody pressed for: nightly runs of each custom agent's checked test "
                    "questions, re-tests after reviews, and a Briefing guide redrafted after an exploration that "
                    "ran on its own. Off by default.",
    )
    # Arc NV-3 (ROADMAP §3.68, 2026-11-04) — a whole-workspace read of what everyone ran there is a connection
    # admin's choice, not the platform's: the SQL text of other people's statements is read, never their rows.
    read_query_history: Optional[bool] = Field(
        default=None,
        description="Read each warehouse's own query history — the SQL people ran there — and mine it for joins, "
                    "filters and formulas to propose. Statement text is read, never rows; nothing reaches a prompt "
                    "until a person confirms it and it binds. Off by default.",
    )
    # Track D1 (2026-11-06) — a cross-source join over a source the federation engine cannot read in place (an
    # upload, an API mirror, a bucket) COPIES that source's rows into DuckDB for the length of the session. Data
    # stays in the warehouse by default; a copy is an admin's choice, said on the result's door trail when taken.
    copy_rows_across_sources: Optional[bool] = Field(
        default=None,
        description="Copy a source's rows into the federation engine for cross-source joins, where it cannot be "
                    "read in place. Rows leave their source for the session. Off by default.",
    )

    # 2026-11-13 — the model door (`routers/model_door.py`). The coworker is another runtime: without this it has
    # a model key of its own, which Pramanyx neither counts nor caps. With it, its model calls are made by Pramanyx.
    coworker_models: Optional[bool] = Field(
        default=None,
        description="Let the coworker make its model calls through Pramanyx, with the organisation's models and "
                    "keys. A conversation there, and the answers in it, go to that provider. Each call is recorded "
                    "and counts against the usage caps. Off by default.",
    )

    # 2026-11-15 (the coworker plan) — `pramanyx/web_search.py`. Outside context only: never a figure about the
    # business, always cited. What is searched goes to the search provider the operator configured.
    web_search: Optional[bool] = Field(
        default=None,
        description="Let the coworker search the web for outside context (holidays, news, an announcement), cited "
                    "and never used as a figure about the business. The words searched go to the search provider. "
                    "Off by default.",
    )

    # 2026-11-23 — `pramanyx/training/`. Trained here, from what the organisation approved; nothing leaves the install.
    train_own_model: Optional[bool] = Field(
        default=None,
        description="Train the organisation's own model on what it settled — approved metrics, the glossary, "
                    "published Definitions and confirmed findings — on this install's own hardware. Nothing leaves "
                    "the install; a model answers only people who may see every connection it learned from. Off by "
                    "default.",
    )

    # Audit R10b (2026-12-09), a trial — `pramanyx/memory/person.py`. On, Hindsight REPLACES the platform's own store
    # for what a person asks the coworker to remember (one store per concept); governed stores never go there.
    coworker_memory_hindsight: Optional[bool] = Field(
        default=None,
        description="Keep what each person asks the coworker to remember in Hindsight, one bank per person, instead "
                    "of the platform's own store. The remembered words are sent to the Hindsight service at "
                    "hindsight_url and to the model it extracts facts with. Metrics, corrections, meanings and the "
                    "ontology never go there. Off by default.",
    )
    hindsight_url: str = Field(
        default="http://127.0.0.1:8888",
        description="Where the Hindsight service answers, read when coworker_memory_hindsight is on.",
    )

    #: Who answered each of the choices above, and when (audit R11, 2026-12-10) — Settings says "On — chosen by … on …".
    #: Written by the server when a choice is saved, never by a client: a body that carries it is ignored. A choice
    #: returned to the install's default (``None``) drops its entry.
    allows_chosen: dict[str, dict[str, str]] = Field(
        default_factory=dict,
        description="Server-kept: for each of what the organisation allows that an admin answered, who answered it "
                    "and when ({by, at}). Ignored on a write.",
    )

    # 2026-11-17 (the coworker as a two-way door, maps) — `pramanyx/orgsettings/base_map.py`. The answer's points and
    # shapes are drawn in the browser from its own rows; a base map under them is fetched square by square from a
    # tile server, so which squares a person views leave for that server. None by default: shapes on a blank ground.
    base_map: Literal["", "openfreemap", "own"] = Field(
        default="",
        description="The map drawn under a map answer: '' none (shapes on a blank ground), 'openfreemap' OpenFreeMap's "
                    "public tiles (free, no key; only which map squares are viewed leave), 'own' the organisation's "
                    "own tile server at base_map_url.",
    )
    base_map_url: str = Field(
        default="",
        description="The style URL of the organisation's own tile server, read when base_map is 'own'.",
    )

    @field_validator("base_map_url")
    @classmethod
    def _a_web_address(cls, v: str) -> str:
        """A style is fetched by the browser, so only a web address is one: a `javascript:` or `file:` URL is refused."""
        v = (v or "").strip()
        if v and not v.lower().startswith(("https://", "http://")):
            raise ValueError("the tile server's style URL must start with https:// or http://")
        return v

    # ── The areas of the business (the ontology study, Phase 1, 2026-11-17) ──
    areas: list[AreaDeclaration] = Field(
        default_factory=list,
        description="The areas the organisation declares, and the owners and places it gives an industry package's "
                    "own — written by a curator, never inferred.",
    )

    #: What a curator said is not an area of the business, of the areas the model suggested from its own labels for
    #: the data (punch list 87, 2026-11-18): not suggested again on that connection. By connection id, since a label is
    #: suggested from one connection's data (the user, 2026-11-25: "Commerce" said on theLook was hidden on every
    #: connection); ``"*"`` holds what was said before, for every connection. A model never writes it.
    not_areas: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Model-suggested area names a curator said are not areas of the business, by connection id — "
                    "not suggested again there. '*' is every connection.",
    )

    @field_validator("not_areas", mode="before")
    @classmethod
    def _by_connection(cls, v: object) -> object:
        """Until 2026-11-25 one list held every connection's: what it said stands for every connection."""
        if isinstance(v, list):
            return {"*": [str(x) for x in v if str(x).strip()]} if v else {}
        return v

    #: What the organisation tells every answer, on every connection (punch list 94, 2026-11-18): "fiscal year starts
    #: in February", "exclude test accounts". It leads each question's custom instructions; a connection's own follow
    #: and take precedence. Written by a person in Settings ▸ Organization, never by a model.
    instructions: str = Field(
        default="",
        description="Instructions for every answer on every connection, written by people; a connection's own take "
                    "precedence.",
    )

    # ── Working memory (CB-6) ──
    priorities: list[Priority] = Field(
        default_factory=list,
        description="What the organisation is trying to do this quarter — written by people, never inferred.",
    )
    @field_validator("priorities")
    @classmethod
    def _written(cls, v: list[Priority]) -> list[Priority]:
        """A row nobody wrote in is no priority. Saving the currency on 2026-10-02 stored the Settings
        page's empty row, and the Briefing's narrator was handed an empty "DECLARED PRIORITIES" block.
        Dropped wherever settings are read, so a stored one goes too."""
        return [p for p in v or [] if any(str(x).strip() for x in p.model_dump().values())]

    @field_validator("currency_code")
    @classmethod
    def _norm_currency(cls, v: str) -> str:
        v = (v or "").strip().upper()
        if v and (len(v) != 3 or not v.isalpha()):
            raise ValueError("currency_code must be a 3-letter ISO 4217 code (or empty)")
        return v

    @field_validator(
        "company_name", "website", "hq_location", "industry", "timezone", "date_format", "chart_palette", "instructions"
    )
    @classmethod
    def _strip(cls, v: str) -> str:
        return (v or "").strip()
