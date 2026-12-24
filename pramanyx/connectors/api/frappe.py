"""Read selected Frappe v15 resource lists into the API mirror."""

from __future__ import annotations

import json
import os
import re
import socket
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
from ipaddress import ip_address
from urllib.parse import quote, urlsplit

import requests

from pramanyx.connectors.api.base_sync import ScopedApiSync

_LOCAL = "http://127.0.0.1:18085"
_LOCAL_ENV = "PRAMANYX_FRAPPE_LOCAL_ORIGIN"
_RESOURCES = {
    "deals": ("CRM Deal", ("name", "status", "deal_value", "organization", "currency")),
    "leads": ("CRM Lead", ("name", "status", "source")),
    "customers": ("Customer", ("name", "customer_group", "territory")),
    "invoices": ("Sales Invoice", ("name", "status", "currency", "customer", "grand_total",
                                  "outstanding_amount", "docstatus", "due_date", "posting_date")),
    "issues": ("Issue", ("name", "status", "priority", "customer")),
}
_AMOUNTS = {"deal_value", "grand_total", "outstanding_amount"}
_TYPES = {**dict.fromkeys(_AMOUNTS, "DECIMAL(38,9)"),
          "docstatus": "SMALLINT", "due_date": "DATE", "posting_date": "DATE"}


def _value(field, value):
    if value is None or value == "":
        return None
    if isinstance(value, (list, dict, bool)):
        raise ValueError("Invalid Frappe field")
    if field == "docstatus" and str(value) not in ("0", "1", "2"):
        raise ValueError("Invalid Frappe document status")
    if field in _AMOUNTS:
        try:
            amount = Decimal(value)
        except InvalidOperation:
            raise ValueError("Invalid Frappe amount") from None
        # Never let an implicit cast silently round an invoice balance.
        with localcontext(prec=38):
            if not amount.is_finite() or amount.adjusted() >= 29 or amount != round(amount, 9):
                raise ValueError("Invalid Frappe amount precision")
        return amount
    return value


def _site(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter the Frappe site URL")
    origin = value.removesuffix("/")
    if origin == _LOCAL:
        if os.environ.get(_LOCAL_ENV) != _LOCAL:
            raise ValueError(f"Local Frappe requires the operator to set {_LOCAL_ENV}={_LOCAL}")
        return origin
    # Only a bare authority. Reject userinfo, encoded hosts, paths, queries and fragments.
    if not re.fullmatch(r"https://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?", origin):
        raise ValueError("Enter a public HTTPS Frappe site URL without a path")
    site = urlsplit(origin)
    host = site.hostname
    if not host or site.port == 0 or host.rstrip(".").split(".")[-1] == "localhost":
        raise ValueError("Invalid Frappe site")
    try:
        address = ip_address(host)
    except ValueError:
        if "." not in host or not host.rstrip(".").split(".")[-1].isalpha():
            raise ValueError("Enter a public Frappe hostname") from None
    else:
        _require_public(address)
    return origin


def _require_public(address):
    if not address.is_global or address.is_multicast or address.is_reserved or address.is_link_local:
        raise ValueError("Frappe requires a public address")


class _PublicHTTPS(requests.adapters.HTTPAdapter):
    """Dial a checked address, retaining the site hostname for TLS and HTTP."""

    def __init__(self, hostname):
        super().__init__()
        self.poolmanager.connection_pool_kw.update(server_hostname=hostname, assert_hostname=hostname)

    def send(self, request, **kwargs):
        site = urlsplit(request.url)
        answers = socket.getaddrinfo(site.hostname, site.port or 443, type=socket.SOCK_STREAM)
        if not answers:
            raise ValueError("Frappe site could not be resolved")
        addresses = [ip_address(answer[4][0]) for answer in answers]
        for address in addresses:
            _require_public(address)
        # A second hostname lookup between validation and connect could rebind to a private IP.
        address = addresses[0]
        host = f"[{address}]" if address.version == 6 else str(address)
        request.headers["Host"] = site.netloc
        request.url = site._replace(netloc=f"{host}:{site.port or 443}").geturl()
        return super().send(request, **kwargs)


class FrappeConnector(ScopedApiSync):
    provider = "Frappe"
    allowed_objects = tuple(_RESOURCES)
    snapshot_fields = {
        obj: {field: _TYPES.get(field, "VARCHAR") for field in fields}
        for obj, (_, fields) in _RESOURCES.items()
    }
    key_column = "name"
    # Full reads reconcile deletes and permission changes without guessing the site's time zone.
    supports_incremental = False

    def __init__(self, dsn="frappe://", schema_name=None, connection_id="", meta=None):
        meta = meta or {}
        self._origin = _site(meta.get("base_url", ""))
        key, secret = meta.get("api_key"), meta.get("api_secret")
        if not all(isinstance(v, str) and re.fullmatch(r"[!-~]+", v) and ":" not in v for v in (key, secret)):
            raise ValueError("Enter a Frappe API key and API secret")
        super().__init__(dsn, schema_name, connection_id, meta)
        self._session = requests.Session()
        self._session.trust_env = False  # No ambient proxy or netrc credentials.
        if self._origin != _LOCAL:
            self._session.mount("https://", _PublicHTTPS(urlsplit(self._origin).hostname))
        self._session.headers.update({"Authorization": f"token {key}:{secret}", "Accept": "application/json"})

    def _fetch_page(
        self, obj: str, after: str | None, since: datetime | None, *, limit: int = 100,
    ) -> tuple[list[dict], str | None]:
        self._check_object(obj)
        doctype, fields = _RESOURCES[obj]
        params = {"fields": json.dumps(fields), "order_by": "name asc", "limit_page_length": limit}
        # Keyset pagination avoids skips if an earlier row disappears. A site can cap
        # page size, so only an explicit empty page establishes the end of the list.
        if after is not None:
            params["filters"] = json.dumps([["name", ">", after]])
        if self._origin == _LOCAL:
            _site(self._origin)  # The operator may have revoked access since the handle was pooled.
        self._session.cookies.clear()
        response = self._session.get(
            f"{self._origin}/api/resource/{quote(doctype)}",
            params=params, timeout=(5, 30), allow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Expected a complete Frappe page")
        page = response.json(parse_float=Decimal)
        if not isinstance(page, dict) or any(k in page for k in ("exc", "exception", "exc_type", "error")):
            raise ValueError("Invalid Frappe response")
        rows = page.get("data")
        if not isinstance(rows, list) or len(rows) > limit:
            raise ValueError("Invalid Frappe page")
        records = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
                raise ValueError("Missing Frappe record name")
            records.append({k: _value(k, row.get(k)) for k in fields})
        return records, records[-1]["name"] if records else None
