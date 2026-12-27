"""Only loaded inside the disposable verify_reader_scope copy. No Google credentials."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

assert Path.cwd().name.startswith("reader-scope-")
from google.cloud import bigquery

from pramanyx.connectors.api import gsheets


def export_csv(url, dest):
    assert "privateFixture" in url
    dest.write_text("marker\nSHEET_RESULT\n")


class Rows(list):
    schema = (bigquery.SchemaField("marker", "STRING"),)


class Client:
    def __init__(self, project, **_):
        assert project == "warehouse-fixture"

    def list_tables(self, *args, **kwargs):
        return [SimpleNamespace(table_id="warehouse_orders")]

    def get_table(self, ref):
        return SimpleNamespace(schema=Rows.schema, num_rows=1)

    def query(self, sql, **kwargs):
        assert "warehouse_orders" in sql and "marker" in sql, "Unexpected fixture SQL"
        return SimpleNamespace(
            job_id="private_" + uuid4().hex,
            query_plan=[],
            result=lambda **_: Rows([{"marker": "WAREHOUSE_RESULT"}]),
        )

    def close(self):
        pass


bigquery.Client = Client
gsheets._download_csv = export_csv
from pramanyx.api import app


@app.middleware("http")
async def slow_responses(request, call_next):
    response = await call_next(request)
    if request.method != "OPTIONS" and request.url.path.endswith(
        ("/schema/rich", "/query/run")
    ):
        await asyncio.sleep(0.45)
    if request.method == "GET" and request.url.path.endswith("/chat-sessions"):
        await asyncio.sleep(0.75)
    return response
