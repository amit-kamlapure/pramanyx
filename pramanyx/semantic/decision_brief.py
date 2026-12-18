"""Versioned annotations for independently verified answers. Never copy a receipt to another user."""
from datetime import datetime, timezone
import json

from fastapi import HTTPException
from pydantic import BaseModel, Field

from pramanyx.db.connection import result_cache_tenancy
from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.kernel.ledger import Ledger
from pramanyx.ontology.edit_lock import exclusive
from pramanyx.org.context import current_org_id
from pramanyx.secretvault import decrypt_secret, encrypt_secret
from pramanyx.semantic.answer_comparison import receipt_owner, visibility
from pramanyx.workspace.context import current_workspace_id


class BriefEdit(BaseModel):
    revision: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=300)
    note: str = Field(max_length=1800)
    next_step: str = Field(max_length=900)


def annotations(connection, receipt, shared, edit=None):
    ledger = Ledger.default()
    owner = receipt_owner()
    row = ledger.artifact_by_id(receipt)
    if not visibility()(row) or row["conn_id"] != connection or row["payload"].get("answer_owner") != owner:
        raise HTTPException(404, "This receipt is unavailable.")
    payload = row["payload"]
    plan = payload.get("semantic_plan") or {}
    evidence = ledger.kv_get("answer_values_" + owner, receipt, {})
    value = evidence.get("groups", {}).get("[]")
    from pramanyx.semantic.execution_plan import matches_receipt
    if (not matches_receipt(plan, payload, connection)
            or not plan.get("sql") or plan["sql"] != payload.get("sql")
            or evidence.get("count") != 1 or value is None or evidence.get("partial")):
        raise HTTPException(409, "Reopen a verified scalar answer to save notes.")
    if shared and not evidence.get("version"):
        raise HTTPException(409, "Workspace editing needs a matching source snapshot.")
    # A workspace editor must have their own authorized receipt for identical evidence.
    # Never use the client-supplied version or the label to establish a match.
    key = source_fingerprint([current_org_id(), current_workspace_id(), connection, result_cache_tenancy(),
                              ["workspace"] if shared else ["private", owner, receipt],
                              plan["id"], plan.get("definition_digest"), plan.get("cut"),
                              evidence.get("version"), value])
    with exclusive("decision-briefs", key):
        store = "answer_briefs_v1"
        sealed = ledger.kv_get(store, key)
        versions = json.loads(decrypt_secret(sealed)) if sealed else []
        revision = versions[0]["revision"] if versions else 0
        if edit is not None:
            if not edit.title.strip():
                raise HTTPException(422, "Enter a title.")
            if edit.revision != revision:
                raise HTTPException(409, "Another version was saved. Review it before saving again.")
            versions = [{**edit.model_dump(), "revision": revision + 1, "by": owner,
                         "at": datetime.now(timezone.utc).isoformat()}, *versions[:19]]
            ledger.kv_put(store, key, encrypt_secret(json.dumps(versions)))
    return {"versions": [{k: v for k, v in item.items() if k != "by"} | {"mine": item["by"] == owner}
                         for item in versions]}
