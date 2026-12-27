"""Stripe connector — syncs revenue, customer, and subscription data into DuckDB.

Objects synced:
  charges          — payment attempts (amount, currency, status, customer, created)
  customers        — customer records (email, name, created, metadata)
  subscriptions    — recurring billing (status, plan, amount, interval, customer)
  invoices         — billing invoices (amount_due, paid, status, customer, lines)
  payment_intents  — payment intent lifecycle (amount, status, customer, metadata)

DSN format:  stripe://  (sentinel)
Meta fields: {"secret_key": "<restricted read key>", "objects": "invoices,subscriptions"}

Requires requests from the crm extra.
"""
from __future__ import annotations

from datetime import datetime

import requests

from pramanyx.connectors.api.base_sync import ScopedApiSync

_STRIPE_BASE = "https://api.stripe.com/v1"
_DEFAULT_OBJECTS = ["charges", "customers", "subscriptions", "invoices", "payment_intents"]
_PAGE_SIZE = 100


def _without_secrets(value):
    """Apply the provider exclusion before any nested value becomes opaque JSON."""
    if isinstance(value, dict):
        return {k: _without_secrets(v) for k, v in value.items() if k != "client_secret"}
    if isinstance(value, list):
        return [_without_secrets(v) for v in value]
    return value


class StripeConnector(ScopedApiSync):
    """Stripe REST API → DuckDB mirror."""

    provider = "Stripe"
    allowed_objects = tuple(_DEFAULT_OBJECTS)
    _json_fields = ("metadata",)
    _column_translation = str.maketrans(".", "_")
    # created[gte] misses updates to existing invoices, refunds and cancellations.
    # Reconcile complete lists, including canceled subscriptions, on every run.
    supports_incremental = False

    def __init__(self, dsn="stripe://", schema_name=None, connection_id="", meta=None):
        meta = meta or {}
        self._secret_key = meta.get("secret_key", "")
        if not self._secret_key:
            raise ValueError("Stripe connector requires meta['secret_key']")
        super().__init__(dsn, schema_name, connection_id, meta)
        self._session = requests.Session()
        self._session.auth = (self._secret_key, "")  # Stripe uses HTTP basic auth
        self._session.headers.update({"Stripe-Version": "2023-10-16"})

    def _fetch_page(
        self,
        obj: str,
        after: str | None,
        since: datetime | None,
        *, limit: int = _PAGE_SIZE,
    ) -> tuple[list[dict], str | None]:
        self._check_object(obj)
        params: dict = {"limit": limit}
        if after:
            params["starting_after"] = after
        if obj == "subscriptions":
            params["status"] = "all"

        resp = self._session.get(f"{_STRIPE_BASE}/{obj}", params=params, timeout=30, allow_redirects=False)
        resp.raise_for_status()
        if resp.status_code != 200:
            raise ValueError("Expected a complete API page")
        data = resp.json()

        records = data["data"]
        if (data.get("object") != "list" or not isinstance(records, list)
                or not isinstance(data.get("has_more"), bool) or (data["has_more"] and not records)):
            raise ValueError("Invalid Stripe list")
        for record in records:
            if not isinstance(record.get("id"), str) or not record["id"].strip():
                raise ValueError("Missing Stripe record ID")
        next_cursor = records[-1]["id"] if data["has_more"] else None
        return records, next_cursor

    def _flatten(self, record: dict, prefix: str = "", *, origins=None, path=()) -> dict:
        if not path:
            record = _without_secrets(record)
        return super()._flatten(record, prefix, origins=origins, path=path)
