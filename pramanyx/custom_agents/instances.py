"""Personal, revision-pinned metric sessions. Workspace publications reference one result only."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from fastapi import HTTPException

from pramanyx.agent import team_metrics
from pramanyx.custom_agents.context import activate_agent, release_agent
from pramanyx.custom_agents.models import UserAgent
from pramanyx.db.metric_snapshot import source_fingerprint
from pramanyx.evals.benchmark_history import Access
from pramanyx.kernel.ledger import Ledger
from pramanyx.secretvault import decrypt_secret, encrypt_secret, is_encrypted


@dataclass
class Instances:
    agent: UserAgent
    reader: Access
    catalog: list[dict]

    @classmethod
    def open(cls, agent, reader):
        token = activate_agent(agent)
        try:
            return cls(agent, reader, team_metrics.catalog(agent.connection_id))
        finally:
            release_agent(token)

    @property
    def audience(self):
        org, workspace, _, policy = self.reader.scope
        return source_fingerprint([org, workspace, policy, self.agent.id, self.agent.connection_id])

    @property
    def owner(self):
        return source_fingerprint([self.audience, self.reader.scope[2]])

    def _prefix(self, kind):
        return f"{kind}:{self.audience if kind == 'agent_publication' else self.owner}:"

    def _write(self, kind, data, relation, ref, key=""):
        # The generic artifact and lineage readers must never provide a back door
        # into a transcript, even to someone who knows its artifact id.
        sealed = encrypt_secret(json.dumps(data))
        return Ledger.default().artifact_write(
            kind, self._prefix(kind) + (key or uuid.uuid4().hex), {"sealed": sealed},
            conn_id=self.agent.connection_id, lineage=[(relation, ref, "")])

    def _read(self, row, kind):
        if (not row or row["org_id"] != self.reader.scope[0] or row["kind"] != kind
                or row["conn_id"] != self.agent.connection_id or not row["natural_key"].startswith(self._prefix(kind))):
            raise HTTPException(404, "Record unavailable.")
        sealed = row["payload"]["sealed"]
        if not is_encrypted(sealed) or not (plain := decrypt_secret(sealed)):
            raise HTTPException(409, "Record could not be decrypted.")
        return dict(json.loads(plain), id=row["id"], at=row["created_at"])

    def _rows(self, kind):
        rows = Ledger.default().artifacts_by_key_prefix(self._prefix(kind), kind=kind)
        return sorted((self._read(r, kind) for r in rows), key=lambda r: r["at"], reverse=True)

    def create(self, name, revision):
        if not name.strip() or revision != self.agent.config_rev:
            raise HTTPException(409, "Name the instance and refresh its definition.")
        return self._write("agent_instance", dict(name=name.strip(), revision=revision), "definition", self.agent.id)

    def run(self, instance_id, metric_id, revision, note):
        instance = self._read(Ledger.default().artifact_by_id(instance_id), "agent_instance")
        if instance["revision"] != self.agent.config_rev:
            raise HTTPException(409, "Definition changed. Create a new instance to use it.")
        token = activate_agent(self.agent)
        try:
            if metric_id:
                try:
                    result = team_metrics.measure(self.agent.connection_id, metric_id, revision)
                except ValueError as exc:
                    raise HTTPException(409, "Metric changed or unavailable. Refresh the approved metrics.") from exc
                value, unit = result["value"], result["unit"]
                steps = [f"Selected {metric_id}", f"Executed plan {result['plan_id']}", result["sql"]]
            else:
                value, unit = len(self.catalog), "available approved metrics"
                steps = ["Checked metric eligibility under the pinned definition", *[c["id"] for c in self.catalog]]
        finally:
            release_agent(token)
        data = dict(instance=instance_id, revision=instance["revision"], metric=metric_id,
                    evidence=self._evidence(metric_id), value=value, unit=unit, transcript=[note, *steps])
        return self._write("agent_metric_session", data, "instance", instance_id)

    def _evidence(self, metric):
        # Recheck eligibility and definition on every read. The catalog revision
        # includes the individual reader, so only the owner can replay a transcript.
        return source_fingerprint(sorted((c["id"], c["definition"], c["dataset"])
                                         for c in self.catalog if not metric or c["id"] == metric))

    def _current(self, row):
        return row["revision"] == self.agent.config_rev and row["evidence"] == self._evidence(row["metric"])

    def _session(self, session):
        row = self._read(Ledger.default().artifact_by_id(session), "agent_metric_session")
        if not self._current(row):
            raise HTTPException(409, "Result withheld because access or the definition changed.")
        return row

    def transcript(self, session):
        if not self.reader.traces:
            raise HTTPException(403, "Operator access required.")
        return self._session(session)["transcript"]

    @staticmethod
    def _result(row):
        return {k: row[k] for k in ("metric", "value", "unit")}

    def publish(self, session):
        row = self._session(session)
        data = dict(self._result(row), revision=row["revision"], evidence=row["evidence"], measured=row["at"])
        return self._write("agent_publication", data, "result_of", session, key=session)

    def view(self):
        sessions, publications = [], []
        for row in self._rows("agent_metric_session"):
            item = {k: row[k] for k in ("id", "at", "instance", "revision")}
            sessions.append(dict(item, result=self._result(row) if self._current(row) else None))
        for row in self._rows("agent_publication"):
            if self._current(row):
                publications.append(dict(self._result(row), id=row["id"], measured=row["measured"]))
        return dict(instances=self._rows("agent_instance"), sessions=sessions, publications=publications,
                    metrics=[{k: c[k] for k in ("id", "label", "revision")} for c in self.catalog],
                    traces=self.reader.traces)
