"""Synthetic, isolated operator drills, runnable with unittest discovery."""

import json
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from scripts import local_upgrade as lifecycle


class LocalUpgradeTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name).resolve()
        self.root = base / "instance"
        self.data = self.root / "data"
        self.data.mkdir(parents=True, mode=0o700)
        self.dest = base / "export"
        self.old, self.new = base / "v1", base / "v2"
        for release in (self.old, self.new):
            for name in ("pramanyx", "web"):
                (release / name).mkdir(parents=True)
        self.db = self.data / "incremental_pipelines.db"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(
                "CREATE TABLE incremental_state(owner,id,revision,state,PRIMARY KEY(owner,id))"
            )
            db.execute("INSERT INTO incremental_state VALUES ('o','i',1,'{}')")
        self.seed = self.db.read_bytes()

    def cli(self, command, *args, status=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = lifecycle.main([command, "--root", str(self.root), *map(str, args)])
        self.assertEqual(code, status, err.getvalue())
        if status:
            self.assertTrue(err.getvalue())
            return
        return json.loads(out.getvalue())

    def prepare(self):
        self.assertEqual(self.cli("prepare", "--release", self.old)["schema"], 0)

    def test_upgrade_and_rollback(self):
        self.prepare()
        self.assertEqual(self.cli("upgrade", "--release", self.new)["schema"], 1)
        with lifecycle.serving_lock(self.root) as release:
            self.assertEqual(release, self.new)
            self.cli("rollback", status=1)
            self.cli("export", "--export", self.dest, status=1)
            with closing(sqlite3.connect(self.db)) as db, db:
                self.assertEqual(
                    db.execute("SELECT revision FROM incremental_state").fetchone(),
                    (1,),
                )
                cols = db.execute("PRAGMA table_info(owned_table_steps)").fetchall()
                self.assertEqual(
                    [c[1] for c in cols],
                    "owner target operation seq intent receipt".split(),
                )
                self.assertEqual([c[5] for c in cols], [1, 2, 3, 0, 0, 0])
                insert = "INSERT INTO owned_table_steps VALUES('o','t',?,1,?,'')"
                db.execute(insert, ("first", '{"actor":"a"}'))
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(insert, ("second", "{}"))
                query = "SELECT operation FROM owned_table_steps INDEXED BY owned_table_steps_actor WHERE json_extract(intent,'$.actor')='a'"
                self.assertEqual(db.execute(query).fetchone(), ("first",))
        result = self.cli("rollback")
        self.assertEqual(self.db.read_bytes(), self.seed)
        self.assertEqual(result["version"], "v1")
        self.assertTrue((Path(result["displaced"]) / self.db.name).exists())
        self.cli("rollback", status=1)

    def test_completed_rollback_retains_current_access_and_requires_review(self):
        person = self.data / "user-state"
        person.write_text("active")
        self.prepare()
        self.cli("upgrade", "--release", self.new)
        person.write_text("disabled")
        result = self.cli("rollback")
        self.assertEqual(person.read_text(), "disabled")
        self.assertEqual(
            (Path(result["displaced"]) / person.name).read_text(), "disabled"
        )
        self.assertEqual(
            sorted(f.read_text() for f in self.root.glob(".data-*/user-state")),
            ["active", "disabled"],
        )
        with (
            self.assertRaisesRegex(ValueError, "review"),
            lifecycle.serving_lock(self.root),
        ):
            self.fail()
        self.cli("upgrade", "--release", self.new, status=1)
        self.cli("rollback", status=1)
        state = lifecycle.load(self.root, reviewing=True)
        self.assertEqual(state["review"]["generation"], result["review_generation"])
        self.assertEqual(state["review"]["status"], "pending")

    def test_interrupted_upgrade(self):
        self.prepare()
        self.cli("upgrade", "--release", self.new, "--fail-after-migration", status=75)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
        with self.assertRaises(ValueError), lifecycle.serving_lock(self.root):
            self.fail()
        self.cli("upgrade", "--release", self.new, status=1)
        self.cli("rollback")
        with lifecycle.serving_lock(self.root) as release:
            self.assertEqual(release, self.old)
            self.assertEqual(self.db.read_bytes(), self.seed)
        self.cli("upgrade", "--release", self.new)

    def test_verified_export_and_plan(self):
        self.prepare()
        self.cli("upgrade", "--release", self.new)
        args = ("--export", self.dest)
        result = self.cli("export", *args)
        self.assertTrue(result["verified"])
        self.assertEqual(len(result["retained_data"]), 1)
        self.cli("export", *args, status=1)
        before = lifecycle.tree(self.root)
        self.assertTrue(self.cli("retire-plan", *args)["dry_run"])
        self.assertEqual(before, lifecycle.tree(self.root))
        (self.data / "late").write_text("new")
        self.cli("retire-plan", *args, status=1)
        (self.dest / "data" / "late").write_text("wrong")
        self.cli("retire-plan", *args, status=1)

    def test_invalid_inputs(self):
        self.cli("rollback", status=1)
        self.cli("prepare", "--release", self.data, status=1)
        (self.data / "link").symlink_to(self.old)
        self.cli("prepare", "--release", self.old, status=1)
        (self.data / "link").unlink()
        self.db.write_bytes(b"damaged")
        self.cli("prepare", "--release", self.old, status=1)

    def test_stale_release_and_links(self):
        self.prepare()
        (self.new / "web" / "link").symlink_to(self.db)
        self.cli("upgrade", "--release", self.new, status=1)
        self.old.rename(self.old.with_name("moved"))
        for name in ("web", "pramanyx"):
            (self.old / name).mkdir(parents=True)
        self.cli("export", "--export", self.dest, status=1)

    def test_ordinary_connection_baseline_is_not_a_release_migration(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA user_version=1")
            db.execute(lifecycle.TABLE)
        self.prepare()
        self.assertEqual(self.cli("upgrade", "--release", self.new)["schema"], 1)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP INDEX owned_table_steps_actor")
        self.cli("export", "--export", self.dest, status=1)

    def test_stale_data(self):
        self.prepare()
        self.data.rename(self.root / "other")
        self.data.mkdir()
        self.cli("upgrade", "--release", self.new, status=1)

    def test_missing_journal(self):
        self.prepare()
        self.db.rename(self.data / "moved.db")
        self.cli("upgrade", "--release", self.new, status=1)
        self.assertFalse(self.db.exists())

    def test_fresh_journal_and_future_version(self):
        self.db.rename(self.data / "another.db")
        self.prepare()
        self.cli("upgrade", "--release", self.new)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA user_version=2")
        self.cli("export", "--export", self.dest, status=1)

    def test_changed_snapshot_blocks_rollback(self):
        self.prepare()
        self.cli("upgrade", "--release", self.new)
        saved = next(self.root.glob(".data-*"))
        (saved / "changed").write_text("changed")
        self.cli("rollback", status=1)
        with lifecycle.serving_lock(self.root) as release:
            self.assertEqual(release, self.new)
