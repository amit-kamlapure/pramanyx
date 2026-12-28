"""Repeat the sending job's existing checks at the network boundary."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy

from pramanyx.org.context import current_org_id


class Held(ValueError):
    """A safe reason to record on the departure, without destination secrets."""


def grant_current(reserved, *, charged: bool) -> bool:
    """Recheck the exact grant, including a final use charged by this dispatch."""
    from pramanyx.actions.grants import get_grant

    live = get_grant(reserved.id)
    counters = {"use_count", "last_used_at"}
    if (not live or live.org_id != current_org_id()
            or live.model_dump(exclude=counters) != reserved.model_dump(exclude=counters)):
        return False
    if not charged:
        return not live.spent()
    if live.use_count <= reserved.use_count:
        return False
    # Discount just this dispatch in memory. Expiry and the use limit still apply.
    return not live.model_copy(update={"use_count": live.use_count - 1}).spent()


def _current_row(store, key):
    # LedgerListStore.get can fall back to a legacy file after a read failure.
    # That file cannot establish that the destination is still authorized.
    ledger = store._ledger()
    return ledger.kv_get(store._store_id, key)


def review_trigger(trigger_id):
    from pramanyx.notifications import store

    row = _current_row(store._triggers, trigger_id)
    return store._load_decrypted(row) if row else None


def review_bot(bot_id):
    from pramanyx.slackbots import store
    from pramanyx.slackbots.models import SlackBot, decrypt_secrets

    row = _current_row(store._STORE, bot_id)
    return decrypt_secrets(SlackBot(**row)) if row else None


def check_trigger(expected) -> None:
    live = review_trigger(expected.id)
    if not live or not live.enabled or live != expected:
        raise Held("The delivery trigger was removed, disabled or changed.")


def bot_binding(bot) -> tuple:
    fields = ("id", "bot_token", "team_id", "bot_user_id", "slack_app_id", "workspace_id",
              "owner", "agent_id", "connection_id", "rehearse")
    return tuple(getattr(bot, k, None) for k in fields)


def check_bot(bot_id, expected) -> None:
    live = review_bot(bot_id)
    if not live or not live.enabled or bot_binding(live) != bot_binding(expected):
        raise Held("The Slack bot was removed, disabled or changed.")


def before_attempt(*, conn_id: str, eligible: Callable[[], bool], trigger=None,
                   bot_id: str = "", bot=None, grant=None) -> Callable[[], None]:
    """Bind the destination at dispatch. Never borrow permissions from the schedule creator."""
    from pramanyx.govern import departure
    from pramanyx.metastore.sync import require_visible
    from pramanyx.security.authz import org_visible_conn_ids

    org = current_org_id()
    destination = deepcopy(bot if bot_id else trigger)
    charged = False

    def check():
        nonlocal charged
        try:
            if current_org_id() != org or departure._authority(org).outcome == departure.HOLDS:
                raise Held("The job no longer has permission to send this notification.")
            if conn_id:
                require_visible(conn_id)
                visible = org_visible_conn_ids()
                if visible is not None and conn_id not in visible:
                    raise Held("The source is unavailable in this organization.")
            if not eligible():
                raise Held("The schedule, audience or permission changed before delivery.")
            if bot_id:
                check_bot(bot_id, destination)
            else:
                check_trigger(destination)
            if grant is not None:
                # Rejected destinations, departure holds and transport replays
                # never spend a grant. HTTP retries share this dispatch's use.
                if not charged:
                    from pramanyx.actions.grants import bump_use
                    if not grant_current(grant, charged=False):
                        raise Held("The standing grant no longer permits this delivery.")
                    bump_use(grant.id)
                    charged = True
                if not grant_current(grant, charged=True):
                    raise Held("The standing grant no longer permits this delivery.")
        except Held:
            raise
        except Exception as exc:
            raise Held("Cannot verify current delivery permissions.") from exc

    return check


def record_hold(departure_id: str, reason: Held) -> None:
    from pramanyx.govern.departure_store import hold_before_transport

    if departure_id:
        hold_before_transport(departure_id, str(reason))


def record_replay(departure_id: str, reason: str) -> None:
    """This fresh receipt did not send. The original receipt retains its result."""
    from pramanyx.govern.departure_store import record_delivery
    from pramanyx.notifications import sent_once

    if departure_id and sent_once.stopped(reason):
        record_delivery(departure_id, sent_once.NOT_DELIVERED)


def record_trigger_replay(departure_id: str, log) -> None:
    reason = getattr(log, "not_sent_again", "")
    if getattr(log, "status", "") == "timeout":
        reason = getattr(log, "error", "")
    record_replay(departure_id, reason)
