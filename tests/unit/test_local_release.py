"""Synthetic trees only. No application imports, package installation or servers."""

from contextlib import redirect_stdout
import hashlib
import io
import stat
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import local_release as release


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value))


class LocalReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src = root / "clean"
        self.archive = root / "release.zip"
        self.modules = root / "external/node_modules"
        self.dest = root / "new"
        for name in release.REQUIRED:
            put(self.src / name, "{}")
        put(
            self.src / "pyproject.toml",
            """
[project]
version="2.0"
requires-python=">=3.11"
dependencies=["some_pkg>=1"]
""",
        )
        put(self.src / "pramanyx/store.py", 'rows = [_Migration(2, "column", add)]')
        put(self.src / "web/.next/server/app/page.js", "built")
        put(self.src / "web/.next/static/chunks/app.js", "built")
        put(self.src / "web/app/page.tsx", "source")
        web = {"dependencies": {"next": "1"}, "engines": {"node": ">=20.9.0"}}
        self.node = {"name": "next", "version": "1"}
        put(self.src / "web/package.json", web)
        put(
            self.src / "web/package-lock.json",
            {
                "packages": {
                    "": web,
                    "node_modules/next": self.node,
                    "node_modules/other": {"version": "2", "optional": True},
                }
            },
        )
        put(self.modules / "next/package.json", self.node)
        put(self.modules / "next/dist/bin/next", "stub")
        self.packages = {"some-pkg": "1.1"}
        for mock in [
            patch.object(release, "installed", return_value=self.packages),
            patch.object(release.shutil, "which", return_value="/fake/node"),
            patch.object(release.subprocess, "check_output", return_value="v20.9.0"),
        ]:
            mock.start()
            self.addCleanup(mock.stop)

    def build(self):
        return release.build(self.src, self.archive)["sha256"]

    def test_reproducible_and_install(self):
        sha = self.build()
        for name in (
            ".env",
            "data/private.py",
            "web/.env.local",
            "deploy/id.pem",
            "pramanyx/private.json",
            "web/public/private.json",
            "web/.next/cache/x.js",
            "web/.next/server/route-cache/page.html",
            "web/.next/dev/server/page.js",
            "web/.next/server/secret.json",
            "web/node_modules/x/index.js",
            "scripts/keys.db",
        ):
            put(self.src / name, "omit")
        other = self.archive.with_name("second.zip")
        self.assertEqual(release.build(self.src, other)["sha256"], sha)
        self.assertEqual(self.archive.read_bytes(), other.read_bytes())
        self.assertEqual(release.verify(other, sha)["version"], "2.0")
        release.verify(other, sha, self.modules, self.dest)
        doc = json.loads((self.dest / release.MANIFEST).read_bytes())
        self.assertEqual(
            doc["migrations"]["pramanyx/store.py"], [{"version": 2, "name": "column"}]
        )
        self.assertEqual(doc["python"]["packages"], self.packages)
        self.assertIn("node_modules/other", doc["web"]["packages"])
        for name in (
            "web/app/page.tsx",
            "pramanyx/export/chart_ssr.bundle.mjs",
            "web/.next/server/app/page.js",
            "pramanyx/ontology/operations.yaml",
        ):
            self.assertEqual(
                (self.dest / name).read_bytes(), (self.src / name).read_bytes()
            )
        self.assertFalse((self.dest / "web/node_modules").exists())
        with self.assertRaisesRegex(ValueError, "fresh"):
            release.verify(other, sha, self.modules, self.dest)

    def test_external_pin_and_internal_hashes(self):
        sha = self.build()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            release.verify(self.archive, "0" * 64)
        for replacement in (
            "pramanyx/api.py",
            "../outside.py",
            "scripts/../../x.py",
            "/scripts/x.py",
            "scripts/..\\x.py",
            "scripts/.env",
        ):
            other = self.archive.with_name("changed.zip")
            with ZipFile(self.archive) as src, ZipFile(other, "w") as out:
                for item in src.infolist():
                    if item.filename == "pramanyx/api.py":
                        release.write(out, replacement, 0o644, b"changed")
                    else:
                        out.writestr(item, src.read(item))
            pin = hashlib.sha256(other.read_bytes()).hexdigest()
            self.assertNotEqual(pin, sha)
            with self.assertRaisesRegex(ValueError, "manifest mismatch|Unsafe member"):
                release.verify(other, pin, self.modules, self.dest)
            self.assertFalse(self.dest.exists())

    def test_missing_or_wrong_runtime(self):
        pin = self.build()
        self.packages.clear()
        with self.assertRaisesRegex(ValueError, "some-pkg"):
            release.verify(self.archive, pin, self.modules, self.dest)
        self.packages["some-pkg"] = "1.1"
        put(self.modules / "next/package.json", dict(self.node, version="2"))
        with self.assertRaisesRegex(ValueError, "mismatch"):
            release.verify(self.archive, pin, self.modules, self.dest)
        with patch.object(release.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "node"):
                release.verify(self.archive, pin, self.modules, self.dest)
        self.assertFalse(self.dest.exists())

    def test_missing_build_and_source_link(self):
        (self.src / "web/.next/BUILD_ID").unlink()
        with self.assertRaisesRegex(ValueError, "BUILD_ID"):
            self.build()
        (self.src / "pramanyx/link").symlink_to(self.modules)
        with self.assertRaisesRegex(ValueError, "link"):
            self.build()
        self.assertFalse(self.archive.exists())

    def test_concurrent_destination_is_preserved(self):
        pin = self.build()
        publish = release.publish

        def race(stage, dest):
            dest.mkdir()
            publish(stage, dest)

        with patch.object(release, "publish", race), self.assertRaises(FileExistsError):
            release.verify(self.archive, pin, self.modules, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_link_member_even_with_matching_pin(self):
        self.build()
        other = self.archive.with_name("link.zip")
        with ZipFile(self.archive) as src, ZipFile(other, "w") as out:
            for item in src.infolist():
                data = src.read(item)
                if item.filename == "pramanyx/api.py":
                    item.external_attr = (stat.S_IFLNK | 0o644) << 16
                out.writestr(item, data)
        with self.assertRaisesRegex(ValueError, "link"):
            release.verify(other, hashlib.sha256(other.read_bytes()).hexdigest())

    def test_cli_contract(self):
        output = io.StringIO()
        with redirect_stdout(output):
            release.main(
                ["build", "--source", str(self.src), "--output", str(self.archive)]
            )
        info = json.loads(output.getvalue())
        self.assertEqual(
            info["sha256"], hashlib.sha256(self.archive.read_bytes()).hexdigest()
        )
        with redirect_stdout(io.StringIO()):
            for cmd in ("verify", "preflight", "install"):
                args = [cmd, str(self.archive), "--sha256", info["sha256"]]
                if cmd != "verify":
                    args.extend(["--node-modules", str(self.modules)])
                if cmd == "install":
                    args.extend(["--dest", str(self.dest)])
                release.main(args)
        self.assertTrue((self.dest / release.MANIFEST).is_file())

    def test_pilot_stages_the_verified_report_template(self):
        from scripts import local_api

        template = self.src / "web/lib/portableExample.json"
        template.unlink()
        with self.assertRaisesRegex(ValueError, "portableExample"):
            self.build()
        put(template, {"id": "example"})
        put(self.src / "pramanyx/record/__init__.py", "")
        sha = self.build()
        release.verify(self.archive, sha, self.modules, self.dest)
        stage = self.dest.parent / "runtime"
        local_api.stage_package(self.dest, stage)
        resource = Path("pramanyx/record/portableExample.json")
        self.assertEqual((stage / resource).read_bytes(), template.read_bytes())
        self.assertFalse((self.dest / resource).exists())

    def test_web_cache_is_disposable_and_release_stays_pinned(self):
        from scripts import local_web

        sha = self.build()
        release.verify(self.archive, sha, self.modules, self.dest)
        manifest = self.dest / release.MANIFEST
        pin = hashlib.sha256(manifest.read_bytes()).hexdigest()
        cache = Path(".next/server/route-cache/page.html")
        with local_web.staged_web(self.dest, pin) as web:
            put(web / cache, "temporary")
        self.assertFalse(web.exists())
        self.assertFalse((self.dest / "web" / cache).exists())
        put(self.dest / "web" / cache, "unexpected")
        with self.assertRaisesRegex(ValueError, "file list changed"):
            with local_web.staged_web(self.dest, pin):
                self.fail("Accepted a changed release")

    def test_optional_operator_files(self):
        names = {
            "deploy/local-only.sb",
            "docs/LOCAL_PILOT.md",
            "docs/OWNED_TABLES.md",
            "deploy/owned-tables/requirements.txt",
        }
        for name in names | {"deploy/other.sb", "docs/private.md"}:
            put(self.src / name, "fixture")
        self.build()
        with ZipFile(self.archive) as archive:
            files = json.loads(archive.read(release.MANIFEST))["files"]
            self.assertEqual(
                {n for n in files if n.startswith(("deploy/", "docs/"))}, names
            )
