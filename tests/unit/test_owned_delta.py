"""Exercise actual Delta transactions in a fresh private directory per test."""

import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory


@unittest.skipIf(find_spec("deltalake") is None, "optional deltalake package missing")
@unittest.skipIf(find_spec("pyarrow") is None, "optional pyarrow package missing")
class TestOwnedDelta(unittest.TestCase):
    def setUp(self):
        from pramanyx.pipeline import owned_delta

        self.read = owned_delta.read
        self.commit = owned_delta.commit
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.orders = self.root / "orders"
        self.logs = self.orders / "_delta_log"
        self.rows = [{"id": 9, "amount": -(2**63)}, {"id": -3, "amount": 2**63 - 1}]

    def test_native_snapshots_and_operation_ids(self):
        from deltalake import DeltaTable

        self.assertIsNone(self.read(self.root))
        self.assertFalse(self.orders.exists())
        first = self.commit(self.root, "create", self.rows, None)
        more = self.rows + [{"id": 0, "amount": 0}]
        second = self.commit(self.root, "append", more, "0")
        last = self.commit(self.root, "replace", self.rows[:1], "1")
        self.assertEqual(self.read(self.root), last)
        self.assertEqual(len(list(self.logs.glob("*.json"))), 3)

        # Reopen independently, after all writes, including version zero.
        snapshots = [
            (first, "create", self.rows),
            (second, "append", more),
            (last, "replace", self.rows[:1]),
        ]
        for n, (snapshot, operation, rows) in enumerate(snapshots):
            native = DeltaTable(self.orders, version=n)
            ordered = sorted(rows, key=lambda row: row["id"])
            self.assertEqual(native.metadata().id, first["identity"])
            expected = {
                "identity": native.metadata().id,
                "version": str(n),
                "operation": operation,
                "rows": ordered,
            }
            self.assertEqual(snapshot, expected)
            self.assertEqual(self.read(self.root, str(n)), snapshot)
            data = native.to_pyarrow_table(engine="datafusion")
            self.assertEqual(sorted(data.to_pylist(), key=lambda row: row["id"]), ordered)
            log = self.logs / f"{n:020d}.json"
            actions = [json.loads(line) for line in log.read_text().splitlines()]
            infos = [action["commitInfo"] for action in actions if "commitInfo" in action]
            self.assertEqual([info["pramanyxOperationId"] for info in infos], [operation])

    def test_empty_snapshots_keep_required_schema(self):
        from deltalake import DeltaTable

        for n, rows in enumerate([[], self.rows, [], []]):
            result = self.commit(self.root, f"op-{n}", rows, str(n - 1) if n else None)
            self.assertEqual(result["version"], str(n))
            self.assertEqual(result["rows"], sorted(rows, key=lambda row: row["id"]))
        fields = DeltaTable(self.orders).schema().fields
        self.assertEqual(
            [(f.name, f.type.type, f.nullable) for f in fields],
            [("id", "long", False), ("amount", "long", False)],
        )
        self.assertEqual(self.read(self.root, "1")["rows"], self.rows[::-1])

    def test_version_conflicts_do_not_write(self):
        with self.assertRaises(ValueError):
            self.commit(self.root, "missing", [], "0")
        self.assertFalse(self.orders.exists())
        self.commit(self.root, "create", self.rows, None)
        head = self.commit(self.root, "change", [], "0")
        for expected in (None, "0", "2", "01"):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                self.commit(self.root, "conflict", self.rows, expected)
        self.assertEqual(self.read(self.root), head)

    def test_invalid_and_missing_versions_never_fall_back(self):
        self.commit(self.root, "create", self.rows, None)
        for version in ("", "-1", "00", "+0", " 0", "1", str(2**63 - 1), str(2**63), 0):
            with self.subTest(version=version), self.assertRaises(ValueError):
                self.read(self.root, version)

    def test_expired_parquet_only_breaks_its_snapshot(self):
        self.commit(self.root, "create", self.rows, None)
        old_file, = self.orders.glob("*.parquet")
        head = self.commit(self.root, "replace", self.rows[:1], "0")
        old_file.unlink()
        with self.assertRaises(ValueError):
            self.read(self.root, "0")
        self.assertEqual(self.read(self.root), head)

    def test_missing_log_is_not_a_new_table(self):
        self.commit(self.root, "create", self.rows, None)
        (self.logs / f"{0:020d}.json").unlink()
        with self.assertRaises(ValueError):
            self.read(self.root)
        with self.assertRaises(ValueError):
            self.commit(self.root, "recreate", [], None)

    def test_rejects_foreign_schema_even_when_empty(self):
        import pyarrow as pa
        from deltalake import write_deltalake

        for field in (pa.field("amount", pa.int64()), pa.field("amount", pa.int32(), False)):
            with self.subTest(field=field), TemporaryDirectory() as directory:
                root = Path(directory)
                schema = pa.schema([pa.field("id", pa.int64(), False), field])
                write_deltalake(root / "orders", pa.Table.from_pylist([], schema=schema))
                with self.assertRaisesRegex(ValueError, "schema"):
                    self.read(root)
                with self.assertRaisesRegex(ValueError, "schema"):
                    self.commit(root, "overwrite", [], "0")

    def test_rejects_ambiguous_or_missing_metadata(self):
        self.commit(self.root, "create", self.rows, None)
        log = self.logs / f"{0:020d}.json"
        lines = log.read_text().splitlines()
        info = next(line for line in lines if "commitInfo" in json.loads(line))
        metadata = next(line for line in lines if "metaData" in json.loads(line))
        duplicate = info.replace(
            '"pramanyxOperationId":', '"pramanyxOperationId":"other","pramanyxOperationId":'
        )
        self.assertNotEqual(duplicate, info)
        for actions in (
            lines + [info], lines + [metadata],
            [line for line in lines if line != info],
            [duplicate if line == info else line for line in lines],
            ['{"broken":'],
        ):
            log.write_text("\n".join(actions))
            with self.assertRaises(ValueError):
                self.read(self.root)

    def test_readable_but_replaced_file_is_corrupt(self):
        self.commit(self.root, "create", [{"id": 1, "amount": 5}], None)
        original, = self.orders.glob("*.parquet")
        self.commit(self.root, "change", [{"id": 1, "amount": 8}], "0")
        replacement, = set(self.orders.glob("*.parquet")) - {original}
        original.write_bytes(replacement.read_bytes())
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.read(self.root, "0")

    def test_invalid_input_cannot_be_silently_coerced(self):
        for rows in (
            self.rows * 2, [{"id": 1, "amount": None}], [{"id": True, "amount": 4}],
            [{"id": 1, "amount": 2**63}], [{"id": 1, "amount": 2, "extra": 3}],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.commit(self.root, "invalid", rows, None)
        with self.assertRaises(ValueError):
            self.commit(self.root, "", self.rows, None)
        self.assertFalse(self.orders.exists())
