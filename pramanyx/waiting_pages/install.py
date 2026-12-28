"""What the install's own pages held in their "Needs you" boxes — read into the one list (audit R9, 2026-12-09).

Each reader below is one page's box, by the SAME rule the page used (its component is named on each), calling the same
functions the page's routes call. The page keeps its rows and their buttons (as "To act on here", `clarity/kit.tsx
ToActOn`, or in its own content); the list says what waits and opens the page.

WHO SEES WHAT. The install-wide admin items — the models, the integrations' apps and Slack supervisor, spend, access,
the query log, the organisation's owners — are listed only for an organisation admin (``scope.curator``): a viewer can
open none of those doors, and a list that names work nobody in view can do teaches them to ignore it. What is a
person's own (their integration grant that expired, a provider set up that they have not connected) and what a viewer
can act on (a metric off target, a failing delivery, a dataset waiting for its layer, search being down) is listed for
everyone in view of its connection.

A FEW, OR MANY. A few named things (three or fewer of a kind) are a row each; more are one row that says its count, its
id the `set_key` of what it stands for, so it comes back unread when one is added or settled.

KEPT CHEAP. The rail's badge reads the list every minute. Four boxes cost seconds or touch a warehouse — Health runs
every targeted metric's governed query, Security reads each connection's latest 500 checks, the Catalog's datasets read
each connection's tables, and the search status makes one embedding call — so those are read in the background, at most once per `_Behind.life_s` per key, and the list
reads the last one made, saying when it was read. Until the first reading of any connection lands the source is named
in the lane's ``not_read`` (withheld is said, never implied); a connection whose first reading is still being made is
left out until it lands, a minute later at most.

NOT HERE, ON PURPOSE. A box row that only the browser knows stays on its page: Integrations' "remove the grant on the
account's own page too" (a revoke made in that tab), and the Catalog's "how far it is explored could not be read" (a
read the browser made that failed). The Catalog's "documents can't be searched" is the same fact as Documents' "the
index and the list disagree" and is said once, by Documents. The Organization owners box stays on its page (its
component is another workstream's); its reader is here.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Hashable, Iterable, Optional

from pramanyx.record.needs_you_pages import NotReadYet, PageSource, set_key, register, row

logger = logging.getLogger(__name__)

#: More of one kind than this is one row that says its count.
MANY = 3


def _admin(scope) -> bool:
    return bool(getattr(scope, "curator", False))


def _org() -> str:
    try:
        from pramanyx.org.context import current_org_id
        return current_org_id() or ""
    except Exception:  # noqa: BLE001 — no org in context reads as the single-tenant default
        return ""


def _n(count: int, one: str, many: Optional[str] = None) -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


def _names(items: Iterable[str], top: int = 3) -> str:
    items = [str(i) for i in items if i]
    return ", ".join(items[:top]) + (f" and {len(items) - top} more" if len(items) > top else "")


def _at(mono: float) -> str:
    """When a kept reading was made, as wall-clock UTC."""
    return (datetime.now(timezone.utc) - timedelta(seconds=max(0.0, time.monotonic() - mono))).strftime("%H:%M UTC")


class _Behind:
    """A reading too slow for the badge's minute, made in the background at most once per ``life_s`` per key; the list
    reads the last one made. The first read of a key waits ``wait_s`` for it (a fast one is simply read), then says it
    is not read yet. A failed reading keeps the last good one and is tried again on the next read. Each reading runs in
    a copy of the asking request's context (its organisation), and the key names the organisation."""

    def __init__(self, name: str, life_s: float, wait_s: float = 1.0):
        self.name = name
        self.life_s = float(life_s)
        self.wait_s = float(wait_s)
        self._kept: dict[Hashable, tuple[float, Any]] = {}
        self._making: dict[Hashable, Future] = {}
        self._lock = threading.Lock()
        self._pool = None

    def _submit(self, key: Hashable, make: Callable[[], Any]) -> Future:
        from pramanyx.kernel.concurrency import ContextThreadPoolExecutor
        if self._pool is None:
            self._pool = ContextThreadPoolExecutor(max_workers=2, thread_name_prefix=f"needs-you-{self.name}")

        def run():
            try:
                value = make()
            except Exception:
                logger.warning("needs-you: %s could not be read for %r", self.name, key, exc_info=True)
                raise
            with self._lock:
                self._kept[key] = (time.monotonic(), value)
            return value
        return self._pool.submit(run)

    def start(self, key: Hashable, make: Callable[[], Any]) -> None:
        """Begin a reading of ``key`` when none is kept fresh and none is under way."""
        with self._lock:
            kept = self._kept.get(key)
            making = self._making.get(key)
            stale = kept is None or time.monotonic() - kept[0] >= self.life_s
            if stale and (making is None or making.done()):
                self._making[key] = self._submit(key, make)

    def get(self, key: Hashable, deadline: float) -> tuple[Any, str]:
        """``(value, read_at)`` — the last reading kept, or the one under way if it lands before ``deadline``."""
        with self._lock:
            kept = self._kept.get(key)
            making = self._making.get(key)
        if kept is not None:
            return kept[1], _at(kept[0])
        if making is None:
            raise NotReadYet(f"{self.name}: no reading of {key!r} was started")
        try:
            value = making.result(timeout=max(0.0, deadline - time.monotonic()))
        except FutureTimeout:
            raise NotReadYet(f"{self.name}: the first reading of {key!r} is still being made") from None
        return value, _at(time.monotonic())

    def read(self, key: Hashable, make: Callable[[], Any]) -> tuple[Any, str]:
        self.start(key, make)
        return self.get(key, time.monotonic() + self.wait_s)

    def forget(self) -> None:
        with self._lock:
            self._kept.clear()
            self._making.clear()


#: A busy connection's latest 500 query checks take a second; the Catalog's datasets read each connection's tables (~0.9 s each); the search status makes
#: one embedding call (~0.8 s).
_AUDIT = _Behind("query checks", 5 * 60)
_DATASETS = _Behind("catalog datasets", 10 * 60)
_SEARCH = _Behind("search status", 5 * 60)


def _read_each(behind: _Behind, makes: dict[Hashable, Callable[[], Any]]) -> tuple[dict, list]:
    """Every key's reading, started side by side; ``(read, unread)`` — unread the keys not read yet or that failed."""
    for key, make in makes.items():
        behind.start(key, make)
    deadline = time.monotonic() + behind.wait_s
    got, unread = {}, []
    for key in makes:
        try:
            got[key] = behind.get(key, deadline)
        except Exception:  # noqa: BLE001 — not read yet, or failed (logged where it ran)
            unread.append(key)
    return got, unread


# ── Security & Audit — `components/SecurityAuditPanel.tsx`, was `audit-needs`, now `audit-to-review` ──────────────────


#: The page reads the latest this-many checks (`SecurityAuditPanel.tsx` WINDOW), and the blocked ones on their own read.
AUDIT_WINDOW = 500
AUDIT_BLOCKED_READ = 50
#: The platform's own background reads (`web/lib/auditFold.ts::isPlatformCaller`): a flag on one is the platform
#: talking to itself, not somebody probing the data.
_PLATFORM_CALLERS = frozenset({"profile-calibrate", "cb2_review"})


def platform_caller(hypothesis_id: Any) -> bool:
    k = str(hypothesis_id or "").strip()
    return (len(k) > 4 and k.startswith("__") and k.endswith("__")) or k in _PLATFORM_CALLERS


def _checks(conn_id: str) -> dict:
    """One connection's checks as the page reads them: its latest checks, and its blocked ones on their own read."""
    from pramanyx.security.audit import AuditLogger
    from pramanyx.security.authz import tenant_scope
    org = tenant_scope()
    return {"latest": AuditLogger.recent(limit=AUDIT_WINDOW, connection_id=conn_id, org_id=org),
            "blocked": AuditLogger.recent(limit=AUDIT_BLOCKED_READ, verdict="blocked", connection_id=conn_id,
                                          org_id=org)}


def _security(scope, allowed: set) -> list[dict]:
    """Per connection in view — the page reads the connection chosen — flagged queries from people or agents among its
    latest checks, and its queries blocked in the last seven days. The latest 500 of a busy connection take a second to
    read (1.2 s measured on PostgreSQL, 2026-12-09), so they are read in the background."""
    if not _admin(scope):
        return []
    org = _org()
    got, unread = _read_each(_AUDIT, {(org, cid): (lambda cid=cid: _checks(cid)) for cid in sorted(allowed)})
    if not got and unread:
        raise NotReadYet("no connection's query checks are read yet")
    floor = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")
    out = []
    for (_, cid), (checks, at) in got.items():
        name = scope.connections.get(cid, cid)
        asked = [r for r in checks.get("latest") or []
                 if r.get("verdict") == "suspicious" and not platform_caller(r.get("hypothesis_id"))]
        blocked = [r for r in checks.get("blocked") or []
                   if r.get("verdict") == "blocked" and str(r.get("ts") or "")[:19] >= floor]
        if asked:
            out.append(row("security_audit", f"flagged:{cid}:" + set_key(r.get("id") for r in asked),
                           f"{_n(len(asked), 'flagged query', 'flagged queries')} on {name} from people or agents",
                           tab="security", connection_id=cid, since=asked[0].get("ts"), count=len(asked), conn=cid,
                           detail=f"Flagged before they ran, in its latest {AUDIT_WINDOW:,} checks · read at {at}"))
        if blocked:
            reason = next((str(r.get("error")) for r in blocked if r.get("error")), "")
            out.append(row("security_audit", f"blocked:{cid}:" + set_key(r.get("id") for r in blocked),
                           f"{_n(len(blocked), 'query', 'queries')} on {name} blocked this week",
                           tab="security", connection_id=cid, since=blocked[0].get("ts"), count=len(blocked), conn=cid,
                           detail="Refused before running" + (f" · {reason}" if reason else "")))
    return out


# ── Health — `components/ProcessHealthPanel.tsx`, was `health-needs`, now `health-attention` ─────────────────


def _scorecard(conn_id: str) -> tuple[str, list[dict]]:
    """The scorecard the Health page last made for this connection (`routers/metrics.SCORED`), and when — never one made
    here: scoring runs each targeted metric's query on the warehouse, and a list a person did not ask to score must not
    (a read never builds). An unscored target links to Health until the first reading."""
    from pramanyx.routers.metrics import SCORED
    got = SCORED.get((_org(), conn_id))
    if got is None:
        raise NotReadYet(f"{conn_id}: Health has not scored it since the API started")
    return got


def _targeted(conn_id: str) -> bool:
    from pramanyx.semantic.metrics import list_metrics
    return any(m.target_value is not None for m in list_metrics(connection_id=conn_id))


_STATUS_WORDS = {"red": "is off target", "yellow": "is past its warning line"}


def _health(scope, allowed: set) -> list[dict]:
    """Per connection in view, the targeted metrics scored red (off target) or yellow (past the warning line), from the
    scorecard Health last made there."""
    org = _org()
    got, unread = {}, []
    for cid in sorted(allowed):
        if not _targeted(cid):
            continue
        try:
            at, items = _scorecard(cid)
        except NotReadYet:
            unread.append(cid)
            continue
        got[(org, cid)] = (items, at.replace("T", " ")[:16] + " UTC")
    out = []
    for cid in unread:
        out.append(row("health", f"{cid}:unscored", "Check metric health", tab="health",
                       connection_id=cid, conn=cid,
                       detail=f"{scope.connections.get(cid, cid)} · Open Health to score targets"))
    for (_, cid), (items, at) in got.items():
        name = scope.connections.get(cid, cid)
        bad = sorted((m for m in items if m.get("status") in _STATUS_WORDS),
                     key=lambda m: (m.get("status") != "red", str(m.get("label") or m.get("name"))))
        if not bad:
            continue
        if len(bad) <= MANY:
            for m in bad:
                label = str(m.get("label") or m.get("name"))
                out.append(row("health", f"{cid}:{m.get('name')}:{m.get('status')}",
                               f"{label} {_STATUS_WORDS[m['status']]}", tab="health", connection_id=cid,
                               detail=f"{name} · scored at {at}", conn=cid))
        else:
            reds = sum(1 for m in bad if m.get("status") == "red")
            out.append(row("health", f"{cid}:" + set_key(f"{m.get('name')}:{m.get('status')}" for m in bad),
                           f"{_n(len(bad), 'metric')} on {name} off target or at a warning", tab="health",
                           connection_id=cid, count=len(bad), conn=cid,
                           detail=f"{reds:,} off target · " + _names(str(m.get('label') or m.get('name')) for m in bad)
                                  + f" · scored at {at}"))
    return out


# ── Spend — `components/SpendPanel.tsx`, was `spend-needs`, now `spend-to-set` ──────────────────────────────────


def _usage_by_model() -> dict:
    """The usage rollup the Spend and Models pages read (`GET /usage?by=provider,model`), prices asked for first."""
    from pramanyx.obs.usage import ensure_catalogue_prices, usage_report
    try:
        ensure_catalogue_prices()
    except Exception:  # noqa: BLE001 — an unreachable catalogue leaves its models unpriced, which is said
        logger.warning("needs-you: the price catalogue could not be read", exc_info=True)
    return usage_report(axes=("provider", "model")).to_dict()


def _spend(scope, allowed: set) -> list[dict]:
    """Calls with no price, so the real spend is unknown; no spend cap set, so nothing stops a runaway run."""
    if not _admin(scope):
        return []
    from pramanyx.govern.cap_store import list_caps
    out = []
    report = _usage_by_model()
    unpriced = sorted((r for r in report.get("rows") or [] if int(r.get("unpriced_calls") or 0) > 0),
                      key=lambda r: -int(r["unpriced_calls"]))
    if unpriced:
        calls = sum(int(r["unpriced_calls"]) for r in unpriced)
        out.append(row("spend", "unpriced:" + set_key(f"{r.get('provider')}/{r.get('model')}" for r in unpriced),
                       f"{_n(calls, 'call')} {'has' if calls == 1 else 'have'} no price, so the real spend is unknown",
                       tab="spend", count=calls,
                       detail=_names(f"{r.get('model')} · {_n(int(r['unpriced_calls']), 'call')}" for r in unpriced)))
    if not list_caps():
        out.append(row("spend", "no-cap", "No spend cap is set — nothing stops a runaway run", tab="spend"))
    return out


# ── Settings ▸ Access — `components/RolesPanel.tsx`, was `access-needs`, now `access-to-set-up` ────────────────────


#: Below this share of recorded calls carrying a person, attribution is something to set up (audit R11, 2026-12-10): the
#: rule asked for exactly 0%, so 0.2% (10 of 4,484) read as "every call carries a person".
ATTRIBUTED_ENOUGH = 0.5


def attribution_said(users: dict) -> Optional[tuple[str, str]]:
    """``(title, detail)`` when most recorded calls carry no person — the real counts, said plainly — else None.
    Settings ▸ Access says the same sentence (`RolesPanel.tsx`, `attributionSaid`)."""
    total = int(users.get("total_calls") or 0)
    if total <= 0 or float(users.get("coverage") or 0) >= ATTRIBUTED_ENOUGH:
        return None
    none = int(users.get("unattributed_calls") if users.get("unattributed_calls") is not None else total)
    title = (f"No recorded call carries a person ({total:,} recorded)" if none >= total
             else f"{none:,} of {total:,} recorded calls carry no person")
    why = ("Identity is configured, but most callers have not signed in." if users.get("oidc_configured")
           else "Attribution starts once sign-in (OIDC) is configured and callers present tokens.")
    return title, f"{total - none:,} carry one. {why}"


def _access(scope, allowed: set) -> list[dict]:
    """Most recorded calls carry no person; a function group with no members."""
    if not _admin(scope):
        return []
    from pramanyx.rbac.groups import list_groups, list_members
    from pramanyx.routers.admin import list_users
    out = []
    users = list_users(scan=5000)
    said = attribution_said(users)
    if said:
        out.append(row("access", "attribution", said[0], tab="settings", layer="access", detail=said[1]))
    org = _org()
    empty = [g for g in list_groups(org) if not list_members(org, g.id)]
    if len(empty) <= MANY:
        out += [row("access", f"empty-group:{g.id}", f"{g.name} has no members", tab="settings", layer="access",
                    since=getattr(g, "created_at", None), detail="A question routed to it reaches nobody")
                for g in empty]
    else:
        out.append(row("access", "empty-groups:" + set_key(g.id for g in empty),
                       f"{_n(len(empty), 'function group')} have no members", tab="settings", layer="access",
                       count=len(empty), detail=_names(g.name for g in empty)))
    return out


# ── Settings ▸ Models — `components/InferencePanel.tsx`, was `models-needs`, now `models-to-set-right` ──────────────

#: A provider's name as Settings says it (`web/lib/llmMeta.ts BACKEND_LABEL`); an added provider says its own.
_BACKEND_WORD = {"ollama": "Ollama (local)", "lmstudio": "LM Studio (local)", "groq": "Groq", "together": "Together AI",
                 "anthropic": "Anthropic", "gemini": "Google Gemini", "openrouter": "OpenRouter", "openai": "OpenAI",
                 "chatgpt": "ChatGPT plan"}
_ROLES = ("coder", "narrator", "fast")
_ROLE_WORD = {"coder": "Coder", "narrator": "Narrator", "fast": "Fast"}


def _models(scope, allowed: set) -> list[dict]:
    """Of the SAVED binding: the plan not signed in; the provider's key unset or undecryptable; a role with no model;
    the fallback with no model or no usable key; the fallback answering; a bound model the ledger saw with no price."""
    if not _admin(scope):
        return []
    from pramanyx.llm.provider import current_config
    cfg = current_config()
    added = {str(p.get("id")): p for p in cfg.get("providers") or []}

    def word(b: str) -> str:
        return str((added.get(b) or {}).get("name") or _BACKEND_WORD.get(b) or b)

    def state(b: str) -> str:
        return str((cfg.get("keys_state") or {}).get(b) or ("set" if (cfg.get("keys_set") or {}).get(b) else "unset"))

    def at(**params: str) -> dict:
        return {"tab": "settings", "layer": "models", **params}

    live = str(cfg.get("backend") or "")
    needs_key = list(cfg.get("needs_key") or [])
    out = []
    plan = cfg.get("chatgpt_plan") or {}
    if live in (cfg.get("sign_in_backends") or []) and not plan.get("plan_usage"):
        out.append(row("models", "sign-in", "ChatGPT is signed in, but plan use was not allowed" if plan.get("signed_in")
                       else "Nobody is signed in to the ChatGPT plan", **at(),
                       detail="Every call to it fails until someone signs in and allows plan use"
                              + (f" · the last session: {plan['ended']}" if plan.get("ended") else "")))
    if live in needs_key and state(live) == "unset":
        out.append(row("models", f"key:{live}:unset", f"{word(live)} has no API key", **at(),
                       detail="Every call to it fails until a key is pasted."))
    if live in needs_key and state(live) == "unreadable":
        out.append(row("models", f"key:{live}:unreadable", f"{word(live)}'s stored key cannot be decrypted", **at(),
                       detail="PRAMANYX_SECRET_KEY is missing or has changed since it was saved; the key itself may be fine."))
    if (added.get(live) or {}).get("key_state") == "unreadable":
        out.append(row("models", f"added-key:{live}", f"{word(live)}'s stored key cannot be decrypted", **at(),
                       detail="PRAMANYX_SECRET_KEY is missing or has changed since it was saved; the key itself may be fine."))
    saved = {r: str((cfg.get("models") or {}).get(r) or "").strip() for r in _ROLES}
    empty = [r for r in _ROLES if not saved[r]]
    if empty:
        out.append(row("models", "roles:" + ",".join(empty),
                       f"{_n(len(empty), 'role')} {'has' if len(empty) == 1 else 'have'} no model · "
                       + ", ".join(_ROLE_WORD[r] for r in empty), **at(),
                       detail="Nothing is assumed: a blank role fails its calls, saying so."))
    fb = cfg.get("fallback") or {}
    chosen = bool(fb.get("backend")) and fb.get("backend") != "none"
    if chosen and not fb.get("model"):
        out.append(row("models", f"fallback-model:{fb['backend']}", f"The fallback, {word(fb['backend'])}, has no model",
                       **at(), detail="Without one this link is skipped, so the fallback does nothing."))
    chain = [str(b) for b in fb.get("chain") or []]
    no_key = [b for b in chain if b in needs_key and state(b) != "set"]
    if no_key:
        out.append(row("models", "fallback-key:" + ",".join(no_key),
                       f"The fallback {'provider has' if len(no_key) == 1 else 'providers have'} no usable key · "
                       + ", ".join(word(b) for b in no_key), **at(),
                       detail="Choose it as the provider to paste its key."))
    if fb.get("active"):
        out.append(row("models", "fallback-active", "The primary is spent — calls are landing on the fallback", **at(),
                       detail=f"Answering on {' → '.join(word(b) for b in chain)}." if chain else ""))
    bound = list(dict.fromkeys([(live, saved[r]) for r in _ROLES if saved[r]]
                               + ([(str(fb["backend"]), str(fb["model"]))] if chosen and fb.get("model") else [])))
    report = _usage_by_model()
    no_price = []
    for backend, model in bound:
        calls = sum(int(r.get("unpriced_calls") or 0) for r in report.get("rows") or []
                    if str(r.get("model") or "") == model and ("provider" not in r or str(r.get("provider")) == backend))
        if calls > 0:
            no_price.append((model, calls))
    if no_price:
        out.append(row("models", "price:" + set_key(m for m, _ in no_price),
                       f"{no_price[0][0]} has no price" if len(no_price) == 1 else f"{len(no_price)} bound models have no price",
                       **at(), detail="  ·  ".join(f"{m} · {_n(c, 'call')} unpriced" for m, c in no_price)
                                      + " — its spend is unknown, not zero"))
    return out


# ── Settings ▸ Integrations — `components/IntegrationsPanel.tsx`, now `integrations-to-set-right` ───────────────────


def _catalog(scope) -> list[dict]:
    """The providers as `GET /integrations/catalog` lists them for this request (its callback decides OAuth readiness)."""
    from pramanyx.routers.integrations import catalog
    request = getattr(scope, "request", None)
    if request is None:
        raise RuntimeError("the integrations catalog needs the asking request")
    return list(catalog(request).get("providers") or [])


def _slack_state() -> dict:
    """The Slack bots, the supervisor and its key, and the agents the bots answer as — as their routes read them."""
    from pramanyx.routers.agents import list_user_agents
    from pramanyx.routers.slackbots import list_slack_bots, managed_supervisor_status, supervisor_key_status
    return {"bots": list(list_slack_bots().get("bots") or []), "supervisor": managed_supervisor_status(),
            "key_issued": bool(supervisor_key_status().get("issued")), "agents": list(list_user_agents())}


def binding_problem(bot: dict, agents: list[dict], name_of: Callable[[str], str]) -> str:
    """Why a bot's @mentions are refused, or "" — `web/lib/slackBots.ts::bindingProblem`, the one rule."""
    agent_id = str(bot.get("agent_id") or "")
    if not agent_id:
        return ""
    agent = next((a for a in agents if str(a.get("id")) == agent_id), None)
    if agent is None:
        return f"Answers as an agent that no longer exists ({agent_id}) — @mentions are refused until another is chosen."
    if agent.get("enabled") is False:
        return f"{agent.get('name')} is disabled — @mentions are refused until the agent is enabled."
    if agent.get("connection_id") and str(bot.get("connection_id") or "") != str(agent["connection_id"]):
        asks = name_of(str(bot["connection_id"])) if bot.get("connection_id") else "no connection"
        return (f"{agent.get('name')} is bound to {name_of(str(agent['connection_id']))} but this bot asks on {asks} — "
                "@mentions are refused (409) until the two match.")
    return ""


def _integrations(scope, allowed: set) -> list[dict]:
    """A grant to renew and a provider set up but not connected (the person's own); a stored client id the provider
    will refuse, the Slack supervisor stopped, waiting or deaf, a bot refusing @mentions, not listening or switched
    off, and no supervisor key (an admin's)."""
    admin = _admin(scope)

    def at(**params: str) -> dict:
        return {"tab": "settings", "layer": "integrations", **params}

    out = []
    providers = _catalog(scope)
    for p in providers:
        if not p.get("oauth_ready") and p.get("alt_door") == "slack_app":
            continue        # reached by its Slack app, said below
        conn = p.get("connection") or {}
        # an integration provider's offerings, by the catalog's own key (the field's name, not an industry's noun)
        offered = p.get("products") or []
        name = str(p.get("name") or p.get("id"))
        if conn.get("status") == "needs_reconnect":
            out.append(row("integrations", f"reconnect:{p['id']}", f"{name} needs reconnecting", **at(),
                           since=conn.get("updated_at"),
                           detail="Its grant expired or was withdrawn — nothing reaches it until it is renewed"))
        elif p.get("configured") and p.get("client_id_problem"):
            if admin:
                out.append(row("integrations", f"client:{p['id']}", f"{name}'s stored client id is wrong", **at(),
                               detail=str(p["client_id_problem"])))
        elif p.get("configured") and conn.get("status") != "active" and not any(x.get("connected") for x in offered):
            out.append(row("integrations", f"half:{p['id']}", f"{name} is set up, but nothing is connected", **at(),
                           detail=f"{len(offered)} ready to connect" if offered
                           else "Its app is registered — connect an account to use it"))
    if not admin or not any(p.get("alt_door") == "slack_app" for p in providers):
        return out
    s = _slack_state()
    bots, sup, agents = s["bots"], s["supervisor"] or {}, s["agents"]
    enabled = [b for b in bots if b.get("enabled")]
    heartbeat = sup.get("heartbeat") or None
    down = bool(sup.get("managed")) and sup.get("state") in ("failed", "stopped")
    deaf = sup.get("state") == "running" and bool(heartbeat) and not heartbeat.get("fresh")
    waiting = sup.get("state") == "waiting"
    if sup and (bots or sup.get("managed")):
        why = "; ".join(sup.get("preconditions") or [])
        if down:
            out.append(row("integrations", "supervisor-down", "The Slack supervisor stopped — no bot is answering",
                           **at(), detail=str(sup.get("last_error") or why or "no reason recorded")))
        elif waiting and enabled:
            out.append(row("integrations", "supervisor-waiting",
                           "The Slack supervisor is waiting on its setup — no bot is answering", **at(),
                           detail=str(sup.get("waiting_on") or why or "no reason recorded")))
        elif deaf:
            out.append(row("integrations", "supervisor-deaf", "The Slack supervisor is not listening", **at(),
                           since=heartbeat.get("last_seen_at"), detail=f"Last heard {heartbeat.get('last_seen_at')}"))
    for b in bots:
        name = str(b.get("name") or b.get("id"))
        problem = binding_problem(b, agents, lambda cid: scope.connections.get(cid, cid))
        if problem:
            out.append(row("integrations", f"bot-refused:{b['id']}", f"{name}: @mentions are refused", **at(),
                           detail=problem))
        if b.get("enabled") and not b.get("listening") and not down and not deaf and not waiting:
            out.append(row("integrations", f"bot-deaf:{b['id']}", f"{name} is not listening", **at(),
                           detail=str(b.get("liveness_hint") or "Start the supervisor")))
        if not b.get("enabled") and b.get("disabled_reason"):
            out.append(row("integrations", f"bot-off:{b['id']}", f"{name} was switched off", **at(),
                           detail=str(b["disabled_reason"])))
    if sup and not sup.get("managed") and enabled and not s["key_issued"]:
        out.append(row("integrations", "no-supervisor-key", "No supervisor key", **at(),
                       detail="A supervisor run by hand needs one to open the bots' sockets"))
    return out


# ── Delivery — `components/ActionHubPanel.tsx`, was `notification-needs`, now on each trigger's row ───────────

#: The page reads the latest this-many sends (`ActionHubPanel.tsx` LOG_LIMIT).
DELIVERY_LOG_WINDOW = 50
_FAILED = ("failed", "timeout")


def _delivery(scope, allowed: set) -> list[dict]:
    """A trigger that is on and whose latest send (among the latest the page reads) failed or timed out."""
    from pramanyx.notifications.store import list_logs, list_triggers
    logs = list_logs(limit=DELIVERY_LOG_WINDOW)
    latest: dict[str, dict] = {}
    for log in logs:
        seen = latest.get(log.get("trigger_id"))
        if seen is None or str(log.get("fired_at") or "") >= str(seen.get("fired_at") or ""):
            latest[log.get("trigger_id")] = log
    failing = [t for t in list_triggers() if t.enabled and (latest.get(t.id) or {}).get("status") in _FAILED]

    def streak(tid: str) -> int:
        n = 0
        for log in sorted((x for x in logs if x.get("trigger_id") == tid), key=lambda x: str(x.get("fired_at") or ""),
                          reverse=True):
            if log.get("status") not in _FAILED:
                break
            n += 1
        return n

    if len(failing) > MANY:
        return [row("delivery", "failing:" + set_key(f"{t.id}:{latest[t.id].get('id')}" for t in failing),
                    f"{_n(len(failing), 'trigger')} that are on failed their last send", tab="actions",
                    count=len(failing), since=max(str(latest[t.id].get("fired_at") or "") for t in failing),
                    detail=_names(t.name for t in failing))]
    out = []
    for t in failing:
        last, n = latest[t.id], streak(t.id)
        out.append(row("delivery", f"{t.id}:{last.get('id')}",
                       f"{t.name} · {f'its last {n} sends failed' if n > 1 else 'its last send failed'}",
                       tab="actions", since=last.get("fired_at"),
                       detail=str(last.get("error") or last.get("status") or "")[:200]))
    return out


# ── Catalog — `catalog/CatalogHome.tsx`, `CatalogScope.tsx` — now `catalog-home-to-look-at`, `catalog-scope-to-look-at`


def _catalog_reading(conn_id: str) -> dict:
    """A connection's datasets as `GET /exploration/{id}/datasets` makes them (its own kept reading), and its schemas
    with their tables' row counts as the Catalog lists them (`quick_schemas`, kept per connection — the datasets read
    has just listed them, so this is no second round trip). The Catalog's tree is not read here: it also writes the
    metastore's schema rows, and a read never writes."""
    from pramanyx.routers.datasets import DATASETS_KEPT as _DATASETS_KEPT, datasets, schemas_of as _schemas_of
    return {"view": _DATASETS_KEPT.read(conn_id, lambda: datasets(conn_id))[0], "schemas": _schemas_of(conn_id)}


def explored_percent(view: dict) -> Optional[int]:
    """How far a connection is explored — `web/lib/catalogSummary.ts::explored`: its schemas' numbers weighted by their
    tables, the schemas turned off and those with no number left out; None with none given."""
    on = [s for s in view.get("schemas") or [] if not s.get("off")]
    given = [s for s in on if (s.get("maturity") or {}).get("percent") is not None]
    if not given:
        return None
    weight = [max(1, len(s.get("tables") or [])) for s in given]
    return round(sum(s["maturity"]["percent"] * w for s, w in zip(given, weight)) / sum(weight))


def _bare(name: Any) -> str:
    return str(name or "").split(".")[-1].strip().strip('"').lower()


def find_duplicates(entries: list[dict], percent: Callable[[str], Optional[int]]) -> list[dict]:
    """Schemas of two connections of one type that list the same table names with the same row counts — the copy is the
    connection explored less (with neither read, listed later). `web/lib/catalogSummary.ts::findDuplicates`, the rule."""
    def listing(tables: list) -> Optional[str]:
        if not tables or any(t.get("row_count") is None for t in tables):
            return None
        if not sum(float(t["row_count"]) for t in tables) > 0:
            return None
        return "|".join(sorted(f"{_bare(t.get('name'))}={int(float(t['row_count']))}" for t in tables))

    def rank(i: int, e: dict) -> tuple:
        p = percent(e["conn_id"])
        return (-(p if p is not None else -1), i)

    ranked = sorted(enumerate(entries), key=lambda ie: rank(*ie))
    first: dict[str, tuple[dict, str]] = {}
    pairs: dict[tuple, dict] = {}
    for _, e in ranked:
        for s in e.get("schemas") or []:
            sig = listing(s.get("tables") or [])
            if not sig:
                continue
            key = f"{e.get('conn_type')}\0{sig}"
            had = first.get(key)
            if had is None:
                first[key] = (e, s.get("name"))
                continue
            if had[0]["conn_id"] == e["conn_id"]:
                continue
            d = pairs.setdefault((e["conn_id"], had[0]["conn_id"]), {
                "copy": {"id": e["conn_id"], "name": e.get("name"), "schemas": []},
                "of": {"id": had[0]["conn_id"], "name": had[0].get("name"), "schemas": []}, "tables": 0})
            d["copy"]["schemas"].append(s.get("name"))
            d["of"]["schemas"].append(had[1])
            d["tables"] += len(s.get("tables") or [])
    return list(pairs.values())


def _entries(listed: dict[str, list]) -> list[dict]:
    """The catalogs read, in the Catalog's own order (the registry's), each with its type and the schemas it lists."""
    from pramanyx.db.registry import list_connections
    return [{"conn_id": str(c["id"]), "name": c.get("name") or c["id"], "conn_type": c.get("conn_type", ""),
             "schemas": listed[str(c["id"])]} for c in list_connections() if str(c.get("id") or "") in listed]


def _catalog_rows(scope, allowed: set) -> list[dict]:
    """A catalog listed twice; datasets waiting for their layer; exploration held; the month's budget spent."""
    org = _org()
    makes = {(org, cid): (lambda cid=cid: _catalog_reading(cid)) for cid in sorted(allowed)}
    got, unread = _read_each(_DATASETS, makes)
    if not got and unread:
        raise NotReadYet("no connection's datasets are read yet")
    views = {cid: reading["view"] for (_, cid), (reading, _when) in got.items()}
    listed = {cid: reading["schemas"] for (_, cid), (reading, _when) in got.items()}
    out = []
    for d in find_duplicates(_entries(listed), lambda cid: explored_percent(views[cid]) if cid in views else None):
        copy, of = d["copy"], d["of"]
        out.append(row("catalog", f"twice:{copy['id']}:{of['id']}",
                       f"{copy['name']} lists the same {'table' if d['tables'] == 1 else str(d['tables']) + ' tables'} "
                       f"as {of['name']}, with the same row count{'' if d['tables'] == 1 else 's'}",
                       tab="catalog", connection_id=copy["id"], detail="Counted once in every figure", conn=copy["id"]))
    spent: dict[str, list[str]] = {}
    for cid, view in views.items():
        name = scope.connections.get(cid, cid)
        on = [s for s in view.get("schemas") or [] if not s.get("off")]
        waiting = [s["name"] for s in on if not (s.get("layer") or {}).get("set")
                   and ((s.get("layer") or {}).get("proposed") or {}).get("layer")]
        if waiting:
            out.append(row("catalog", f"layers:{cid}:" + set_key(waiting),
                           f"1 dataset on {name} waits for its layer" if len(waiting) == 1
                           else f"{len(waiting):,} datasets on {name} wait for their layers",
                           tab="catalog", connection_id=cid, count=len(waiting), conn=cid,
                           detail=f"{_names(waiting)} — questions start once a person sets a layer"))
        held = next((str(((s.get("program") or {}).get("held") or {}).get("why") or "") for s in on
                     if ((s.get("program") or {}).get("held") or {}).get("why")), "")
        if held:
            out.append(row("catalog", f"held:{cid}:" + set_key([held]), f"Exploration of {name} is held",
                           tab="catalog", connection_id=cid, detail=held, conn=cid))
        budget = view.get("budget") or {}
        if budget.get("spent_out"):
            spent.setdefault(str(budget.get("sentence") or ""), []).append(cid)
    # The organisation's budget is one budget: spent, it is said once, not once per connection it holds.
    for sentence, cids in spent.items():
        only = cids[0] if len(cids) == 1 else ""
        out.append(row("catalog", "budget:" + set_key([sentence, *cids]), "This month's exploration budget is spent",
                       tab="catalog", connection_id=only, conn=only,
                       detail=sentence + ("" if only else f" · {_names(scope.connections.get(c, c) for c in cids)}")))
    return out


# ── Documents — `components/documents/DocumentsPage.tsx`, was `documents-needs`, now `documents-to-set-right` ───────


def _search_status() -> dict:
    from pramanyx.knowledge.health import knowledge_status
    return knowledge_status()


def _documents(scope, allowed: set) -> list[dict]:
    """Search unavailable; the index and the document list disagreeing; chunks the index holds that no document owns;
    the index not compared with the list."""
    status, at = _SEARCH.read((_org(),), _search_status)
    out = []
    if not status.get("ready"):
        reason = str(status.get("reason") or "no reason given")
        out.append(row("documents", "search:" + set_key([reason]), f"Search is unavailable — {reason}",
                       tab="documents", detail=f"Nothing can be indexed or searched until this is resolved · read at {at}"))
    consistency = status.get("consistency") or {}

    def in_view(doc_id: str) -> bool:
        parts = doc_id.split("::")
        return not (doc_id.startswith("doctree::") and len(parts) > 1 and parts[1]) or parts[1] in allowed

    drift = {k: v for k, v in (consistency.get("mismatched_documents") or {}).items() if in_view(k)}
    if drift:
        indexed = sum(int(v.get("store") or 0) for v in drift.values())
        claimed = sum(int(v.get("registry") or 0) for v in drift.values())
        out.append(row("documents", "drift:" + set_key(f"{k}:{v.get('store')}:{v.get('registry')}"
                                                            for k, v in drift.items()),
                       f"The index and the document list disagree on {_n(len(drift), 'document')}", tab="documents",
                       count=len(drift), detail=f"The index holds {indexed:,} of their {_n(claimed, 'listed chunk')}; "
                                                f"search sees the index · read at {at}"))
    orphans = int(consistency.get("orphan_chunks") or 0)
    if orphans > 0:
        out.append(row("documents", "orphans:" + set_key(consistency.get("orphans") or [orphans]),
                       f"{_n(orphans, 'chunk')} across {_n(int(consistency.get('orphan_documents') or 0), 'document')} "
                       "are in the index but not listed", tab="documents", count=orphans,
                       detail="Search still finds them; no document here owns them."))
    if consistency.get("error"):
        out.append(row("documents", "unchecked", "The index was not compared with the document list", tab="documents",
                       detail=str(consistency["error"])))
    return out


# ── Settings ▸ Organization — the owners box in `components/OrgSettingsPanel.tsx` (`org-needs`) ────────────────────


def _owners(scope, allowed: set) -> list[dict]:
    """Owners the declarations name that resolve to nobody — a question for them has nowhere to go."""
    if not _admin(scope):
        return []
    from pramanyx.rbac.owners import owner_inventory
    unresolved = [o for o in owner_inventory(_org(), connection_ids=sorted(allowed)) if not o.get("resolved")]
    if not unresolved:
        return []
    return [row("owners", "unresolved:" + set_key(o.get("owner_key") or o.get("owner_text") for o in unresolved),
                f"{_n(len(unresolved), 'owner')} {'is' if len(unresolved) == 1 else 'are'} unresolved", tab="settings",
                layer="organization", count=len(unresolved),
                detail=_names(str(o.get("owner_text")) for o in unresolved)
                       + f" — a question for {'it' if len(unresolved) == 1 else 'them'} has nowhere to go")]


register(
    PageSource("security_audit", "security", "Query checks", _security),
    PageSource("health", "health", "Metric health", _health),
    PageSource("spend", "spend", "Model spend", _spend, concurrent=True),
    PageSource("access", "settings", "Access", _access),
    PageSource("models", "settings", "Models", _models),
    PageSource("integrations", "settings", "Integrations", _integrations),
    PageSource("delivery", "actions", "Deliveries", _delivery),
    PageSource("catalog", "catalog", "Catalog", _catalog_rows, concurrent=True),
    PageSource("documents", "documents", "Document search", _documents, concurrent=True),
    PageSource("owners", "settings", "Owners", _owners),
)

__all__ = ["AUDIT_WINDOW", "DELIVERY_LOG_WINDOW", "MANY", "NotReadYet", "binding_problem", "explored_percent",
           "find_duplicates", "platform_caller"]
