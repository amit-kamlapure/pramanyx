"""HubSpot CRM connector — contacts, companies, deals, tickets → DuckDB.

Objects synced:
  contacts    — email, firstname, lastname, createdate, lastmodifieddate, lifecyclestage
  companies   — name, domain, industry, city, country, numberofemployees
  deals       — dealname, amount, dealstage, closedate, pipeline
  tickets     — subject, hs_ticket_priority, hs_pipeline_stage, createdate

DSN:   hubspot://
Meta:  {"access_token": "pat-na1-…", "objects": "contacts,companies,deals,tickets"}

Auth:  Private App access token (OAuth) — generate at
       HubSpot → Settings → Integrations → Private Apps

Requires requests from the crm extra.
"""
from __future__ import annotations

from datetime import datetime

import requests

from pramanyx.connectors.api.base_sync import ScopedApiSync

_BASE = "https://api.hubapi.com"
_DEFAULT_OBJECTS = ["contacts", "companies", "deals", "tickets"]
_PAGE_SIZE = 100

# Properties to pull per object — extendable by user via meta["properties_{obj}"]
_DEFAULT_PROPS: dict[str, list[str]] = {
    "contacts": [
        "email", "firstname", "lastname", "phone", "company",
        "createdate", "lastmodifieddate", "lifecyclestage",
        "hs_lead_status", "hubspot_owner_id",
    ],
    "companies": [
        "name", "domain", "industry", "city", "country", "state",
        "numberofemployees", "annualrevenue", "createdate",
        "hs_lastmodifieddate", "hubspot_owner_id",
    ],
    "deals": [
        "dealname", "amount", "dealstage", "pipeline", "closedate",
        "createdate", "hs_lastmodifieddate", "hubspot_owner_id",
    ],
    "tickets": [
        "subject", "hs_ticket_priority", "hs_pipeline_stage",
        "createdate", "hs_lastmodifieddate", "hubspot_owner_id",
    ],
}


class HubSpotConnector(ScopedApiSync):
    """HubSpot CRM API v3 → DuckDB mirror."""

    provider = "HubSpot"
    allowed_objects = tuple(_DEFAULT_OBJECTS)
    # Use the original mirror key so existing tables can be updated in place.
    key_column = "hs_object_id"

    def __init__(self, dsn="hubspot://", schema_name=None, connection_id="", meta=None):
        meta = meta or {}
        self._token = meta.get("access_token", "")
        if not self._token:
            raise ValueError("HubSpot connector requires meta['access_token']")
        super().__init__(dsn, schema_name, connection_id, meta)
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        })

    def _get_props(self, obj: str) -> list[str]:
        key = f"properties_{obj}"
        custom = self._meta.get(key, "")
        if custom:
            return [p.strip() for p in custom.split(",") if p.strip()]
        return _DEFAULT_PROPS.get(obj, [])

    def _fetch_page(
        self,
        obj: str,
        after: str | None,
        since: datetime | None,
        *, limit: int = _PAGE_SIZE,
    ) -> tuple[list[dict], str | None]:
        self._check_object(obj)
        props = self._get_props(obj)

        if since:
            # Use search endpoint for incremental sync
            filter_prop = "lastmodifieddate" if obj == "contacts" else "hs_lastmodifieddate"
            payload = {
                "filterGroups": [{
                    "filters": [{
                        "propertyName": filter_prop,
                        "operator": "GTE",
                        "value": str(int(since.timestamp() * 1000)),  # milliseconds
                    }]
                }],
                "properties": props,
                "limit": limit,
            }
            if after:
                payload["after"] = after
            resp = self._session.post(
                f"{_BASE}/crm/v3/objects/{obj}/search",
                json=payload,
                timeout=30, allow_redirects=False,
            )
        else:
            params: dict = {"limit": limit, "properties": ",".join(props)}
            if after:
                params["after"] = after
            resp = self._session.get(
                f"{_BASE}/crm/v3/objects/{obj}",
                params=params,
                timeout=30, allow_redirects=False,
            )

        resp.raise_for_status()
        if resp.status_code != 200:
            raise ValueError("Expected a complete API page")
        data = resp.json()

        if data.get("status") == "error" or not isinstance(data["results"], list):
            raise ValueError("Invalid HubSpot results")
        records = []
        for item in data["results"]:
            if not isinstance(item.get("id"), str) or not item["id"].strip():
                raise ValueError("Missing HubSpot record ID")
            properties = item["properties"]
            if not isinstance(properties, dict):
                raise ValueError("Invalid HubSpot properties")
            records.append({**properties, self.key_column: item["id"]})

        paging = data.get("paging", {})
        if not isinstance(paging, dict):
            raise ValueError("Invalid HubSpot pagination")
        if "next" not in paging:
            return records, None
        cursor = paging["next"]["after"]
        if not records or type(cursor) not in (str, int) or not str(cursor).strip():
            raise ValueError("Invalid HubSpot pagination")
        return records, str(cursor)
