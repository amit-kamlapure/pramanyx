"""Exercise real local SQLite, Iceberg manifests and Parquet in private roots."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch


class OwnedIcebergTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for package in ("pyiceberg", "pyarrow", "sqlalchemy"):
            if find_spec(package) is None:
                raise unittest.SkipTest(f"Optional Iceberg dependency {package} is missing")

    def setUp(self):
        from pramanyx.pipeline import owned_iceberg

        self.adapter = owned_iceberg
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.directory = self.root / "retail" / "orders"
        self.rows = [{"id": 7, "amount": -9}, {"id": 1, "amount": 0}]

    def metadata_path(self):
        with closing(sqlite3.connect(self.root / "catalog.db")) as db:
            [(uri,)] = db.execute(
                "SELECT metadata_location FROM iceberg_tables WHERE catalog_name='local' "
                "AND table_namespace='retail' AND table_name='orders'"
            ).fetchall()
        return Path(uri.removeprefix("file://"))

    def test_one_native_snapshot_per_replacement_and_exact_history(self):
        from pyiceberg.table import StaticTable

        self.assertIsNone(self.adapter.read(self.root))
        self.assertEqual(list(self.root.iterdir()), [])
        high, low = 2**63 - 1, -(2**63)
        limits = [{"id": high, "amount": low}, {"id": low, "amount": high}]
        results = []
        previous = None
        for index, rows in enumerate([limits, self.rows, [], [], self.rows]):
            operation = f"change-{index}"
            result = self.adapter.commit(self.root, operation, rows, previous)
            path = self.metadata_path()
            self.assertEqual(path.parent, self.directory / "metadata")
            table = StaticTable.from_metadata(path.as_uri())
            head = table.current_snapshot()
            self.assertEqual(table.location(), self.directory.as_uri())
            self.assertEqual(len(table.metadata.snapshots), index + 1)
            self.assertEqual(head.parent_snapshot_id, int(previous) if previous else None)
            self.assertEqual(head.summary["pramanyx.operation-id"], operation)
            self.assertEqual(
                result,
                {
                    "identity": str(table.metadata.table_uuid),
                    "version": str(head.snapshot_id),
                    "operation": operation,
                    "rows": sorted(rows, key=lambda row: row["id"]),
                },
            )
            results.append(result)
            previous = result["version"]
        self.assertEqual(self.adapter.read(self.root), results[-1])
        for result in results:
            self.assertEqual(result["identity"], results[0]["identity"])
            self.assertEqual(self.adapter.read(self.root, result["version"]), result)
            native = table.scan(snapshot_id=int(result["version"])).to_arrow()
            self.assertEqual(native.sort_by("id").to_pylist(), result["rows"])

    def test_create_empty_and_reject_wrong_preconditions(self):
        with self.assertRaises(ValueError):
            self.adapter.commit(self.root, "missing", self.rows, "123")
        first = self.adapter.commit(self.root, "empty", [], None)
        self.assertEqual(first["rows"], [])
        second = self.adapter.commit(self.root, "fill", self.rows, first["version"])
        for expected in (None, first["version"], "0" + second["version"]):
            with self.assertRaises(ValueError):
                self.adapter.commit(self.root, "stale", [], expected)
        for version in ("", "0" + second["version"], "unknown"):
            with self.assertRaises(ValueError):
                self.adapter.read(self.root, version)
        self.assertEqual(self.adapter.read(self.root), second)

    def test_expired_snapshot_never_falls_back(self):
        from pyiceberg.catalog.sql import SqlCatalog

        first = self.adapter.commit(self.root, "first", self.rows, None)
        second = self.adapter.commit(self.root, "second", [], first["version"])
        with SqlCatalog("local", uri=f"sqlite:///{self.root}/catalog.db") as catalog:
            table = catalog.load_table("retail.orders")
            table.maintenance.expire_snapshots().by_id(int(first["version"])).commit()
        with self.assertRaises(ValueError):
            self.adapter.read(self.root, first["version"])
        self.assertEqual(self.adapter.read(self.root), second)

    def test_crash_before_catalog_publication_on_create_and_replace(self):
        from pyiceberg.catalog.sql import SqlCatalog

        write = SqlCatalog._write_metadata

        def interrupt(**kwargs):
            write(**kwargs)
            raise RuntimeError("interrupted before SQLite publication")

        (self.root / "catalog.db").touch()
        self.assertIsNone(self.adapter.read(self.root))
        before = None
        for index, rows in enumerate([self.rows, self.rows[:1]]):
            expected = before["version"] if before else None
            operation = f"operation-{index}"
            with patch.object(SqlCatalog, "_write_metadata", staticmethod(interrupt)):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    self.adapter.commit(self.root, operation, rows, expected)
            self.assertEqual(self.adapter.read(self.root), before)
            before = self.adapter.commit(self.root, operation, rows, expected)
            self.assertEqual(self.adapter.read(self.root), before)
            meta = json.loads(self.metadata_path().read_bytes())
            self.assertEqual(len(meta["snapshots"]), index + 1)

    def test_lost_acknowledgement_leaves_operation_on_committed_snapshot(self):
        from pyiceberg.catalog.sql import SqlCatalog

        publish = SqlCatalog.commit_table

        def interrupt(*args, **kwargs):
            publish(*args, **kwargs)
            raise RuntimeError("lost acknowledgement")

        with patch.object(SqlCatalog, "commit_table", interrupt):
            with self.assertRaisesRegex(RuntimeError, "lost acknowledgement"):
                self.adapter.commit(self.root, "published", self.rows, None)
        head = self.adapter.read(self.root)
        self.assertEqual(head["operation"], "published")
        self.assertEqual(head["rows"], self.rows[::-1])
        with self.assertRaises(ValueError):
            self.adapter.commit(self.root, "published", self.rows, None)
        self.assertEqual(self.adapter.read(self.root), head)

    def test_refuse_ambiguous_metadata_and_wrong_schema_even_for_empty_rows(self):
        self.adapter.commit(self.root, "original", [], None)
        path = self.metadata_path()
        original = path.read_bytes()
        for case in (
            "nullable", "narrow", "rename", "duplicate", "marker", "schema", "uuid", "ref"
        ):
            meta = json.loads(original)
            field = meta["schemas"][0]["fields"][1]
            snap = meta["snapshots"][0]
            if case == "nullable":
                field["required"] = False
            elif case == "narrow":
                field["type"] = "int"
            elif case == "rename":
                field["name"] = "price"
            elif case == "duplicate":
                meta["snapshots"].append(snap)
            elif case == "marker":
                del snap["summary"]["pramanyx.operation-id"]
            elif case == "schema":
                snap["schema-id"] = 77
            elif case == "uuid":
                del meta["table-uuid"]
            else:
                meta["refs"]["main"]["snapshot-id"] += 1
            path.write_text(json.dumps(meta))
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.adapter.read(self.root)
        path.write_bytes(
            original.replace(b'"original"', b'"other","pramanyx.operation-id":"original"')
        )
        with self.assertRaises(ValueError):
            self.adapter.read(self.root)

    def test_swapped_manifest_lists_fail_closed(self):
        first = self.adapter.commit(self.root, "first", self.rows, None)
        self.adapter.commit(self.root, "second", self.rows, first["version"])
        path = self.metadata_path()
        meta = json.loads(path.read_bytes())
        previous, current = meta["snapshots"]
        previous["manifest-list"] = current["manifest-list"]
        path.write_text(json.dumps(meta))
        with self.assertRaises(ValueError):
            self.adapter.read(self.root, first["version"])

    def test_same_size_parquet_substitution_is_corruption(self):
        first = self.adapter.commit(self.root, "first", [{"id": 1, "amount": 2}], None)
        [old] = self.directory.rglob("*.parquet")
        head = self.adapter.commit(
            self.root, "second", [{"id": 1, "amount": 3}], first["version"]
        )
        [new] = set(self.directory.rglob("*.parquet")) - {old}
        self.assertEqual(old.stat().st_size, new.stat().st_size)
        old.write_bytes(new.read_bytes())
        with self.assertRaises(ValueError):
            self.adapter.read(self.root, first["version"])
        self.assertEqual(self.adapter.read(self.root), head)

    def test_missing_historical_data_and_broken_catalog_are_not_absence(self):
        first = self.adapter.commit(self.root, "first", self.rows, None)
        [old] = (self.directory / "data").glob("*.parquet")
        head = self.adapter.commit(self.root, "second", self.rows[:1], first["version"])
        old.unlink()
        with self.assertRaises(ValueError):
            self.adapter.read(self.root, first["version"])
        self.assertEqual(self.adapter.read(self.root), head)
        self.metadata_path().write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            self.adapter.read(self.root)
        with closing(sqlite3.connect(self.root / "catalog.db")) as db:
            db.execute("UPDATE iceberg_tables SET metadata_location=NULL")
            db.commit()
        with self.assertRaises(ValueError):
            self.adapter.read(self.root)
