"""Offline same-host release. Run this trusted script with the operator venv.

  build --source CLEAN_TREE --output release.zip
  verify release.zip --sha256 TRUSTED_SHA
  preflight release.zip --sha256 TRUSTED_SHA --node-modules /external/web/node_modules
  install release.zip --sha256 TRUSTED_SHA --node-modules /external/web/node_modules --dest NEW

Keep the printed archive SHA-256 separately. Use reviewed, secret-free sources and a
clean production Next build (values compiled into code cannot be filtered by path).
Use a private existing parent for output. Install only publishes files, including
release-manifest.json. Supply Python and Node dependencies externally at launch.
"""

from __future__ import annotations

import argparse
import ast
import ctypes
import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import unicodedata
from zipfile import BadZipFile, ZipFile, ZipInfo

MANIFEST = "release-manifest.json"
PACKAGE_DATA = {
    "pramanyx/apps/web.bundle.js",
    "pramanyx/apps/charts.bundle.js",
    "pramanyx/apps/sdk.js",
    "pramanyx/connectors/catalog.json",
    "pramanyx/ontology/operations.yaml",
    "pramanyx/export/chart_ssr.bundle.mjs",
    "pramanyx/dashboards/validate.bundle.mjs",
}
REQUIRED = PACKAGE_DATA | {
    "pyproject.toml",
    "uv.lock",
    "pramanyx/api.py",
    "pramanyx/db/migrate.py",
    "pramanyx/db/migrations.py",
    "web/lib/portableExample.json",
    "web/package.json",
    "web/package-lock.json",
    "web/.next/BUILD_ID",
    "web/.next/routes-manifest.json",
    "web/.next/prerender-manifest.json",
    "web/.next/build-manifest.json",
    "web/.next/server/pages-manifest.json",
    "web/.next/server/app-paths-manifest.json",
}
EXACT = REQUIRED | {
    "README.md",
    "LICENSE",
    "NOTICE",
    "docs/LOCAL_SETUP.md",
    "docs/LOCAL_PILOT.md",
    "docs/OWNED_TABLES.md",
    "deploy/local-only.sb",
    "deploy/owned-tables/requirements.txt",
    "deploy/api_entry.py",
    "web/next.config.ts",
    "web/tsconfig.json",
    "web/postcss.config.mjs",
    "web/next-env.d.ts",
    "web/pramanyx-v2/theme/tokens-v2.css",
    "web/lib/dashboards/premise.fixture.json",
    "web/components/brief/statedRanges.fixture.json",
    "web/public/geo/us-states.json",
    "web/public/geo/world.json",
    "web/.next/package.json",
    "web/.next/required-server-files.json",
    "web/.next/required-server-files.js",
    "web/.next/app-path-routes-manifest.json",
}
ROOTS = (
    "pramanyx",
    "scripts",
    "web/app",
    "web/components",
    "web/lib",
    "web/styles",
    "web/scripts",
    "web/public",
    "web/.next",
)
MEDIA = {".svg", ".ico", ".png", ".jpeg", ".jpg", ".webp", ".woff", ".woff2", ".ttf"}
SKIP = {"route-cache", "node_modules", "__pycache__", "cache", "uploads", "secrets", "credentials"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def allowed(name):
    path = PurePosixPath(name)
    parts = path.parts
    if (
        not parts
        or path.is_absolute()
        or str(path) != name
        or ".." in parts
        or re.search(r"[\\:\x00-\x1f]", name)
        or any(
            p.lower() in SKIP
            or p.endswith((" ", "."))
            or (
                p.startswith(".")
                and not (i == 1 and parts[0] == "web" and p == ".next")
            )
            for i, p in enumerate(parts)
        )
    ):
        return False
    if name in EXACT:
        return True
    if re.match(
        r"(?i)^(secrets?|passwords?|private[-_]key|api[-_]key|id_rsa)[.-]", path.name
    ):
        return False
    if parts[0] == "pramanyx":
        return path.suffix in {".py", ".mjs"}
    if parts[0] == "scripts":
        return path.suffix in {".py", ".sh", ".sql", ".mjs", ".cjs"}
    if parts[:2] == ("web", ".next"):
        if len(parts) == 3:
            return bool(re.fullmatch(r"[a-z-]+-manifest\.(json|js)", path.name))
        if len(parts) < 4 or parts[2] not in {"server", "static"}:
            return False
        if re.search(
            r"(?i)^(secrets?|credentials?|tokens?|passwords?|private)[.-]", path.name
        ):
            return False
        return path.suffix in MEDIA | {
            ".js",
            ".mjs",
            ".css",
            ".html",
            ".rsc",
            ".body",
            ".meta",
            ".wasm",
            ".json",
            ".txt",
            ".bin",
        }
    if name.startswith("web/public/"):
        return path.suffix in MEDIA
    return name.startswith(
        tuple(
            root + "/"
            for root in ROOTS
            if root.startswith("web/") and root != "web/.next"
        )
    ) and path.suffix in {
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".css",
        ".mjs",
        ".sh",
    }


def paths(root):
    # Walk only selected branches, checking every ancestor before descending.
    def walk(directory):
        for entry in directory.iterdir():
            name = entry.relative_to(root).as_posix()
            if entry.name.lower() in SKIP or (
                entry.name.startswith(".") and name != "web/.next"
            ):
                continue
            if not (
                any(
                    name == r or name.startswith(r + "/") or r.startswith(name + "/")
                    for r in ROOTS
                )
                or any(r == name or r.startswith(name + "/") for r in EXACT)
            ):
                continue
            if (
                directory == root / "web/.next"
                and entry.name not in {"server", "static"}
                and not allowed(name)
            ):
                continue
            check(not entry.is_symlink(), f"Unexpected link: {name}")
            if entry.is_dir():
                yield from walk(entry)
            elif allowed(name):
                check(
                    entry.is_file() and entry.stat().st_nlink == 1,
                    f"Unsafe file: {name}",
                )
                yield name

    check(not root.is_symlink() and root.is_dir(), "Expected a source directory")
    return sorted(walk(root))


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def installed():
    packages = {}
    for dist in metadata.distributions():
        name = normalize(dist.metadata["Name"])
        if name != "pramanyx":
            check(
                name not in packages or packages[name] == dist.version,
                f"Ambiguous package: {name}",
            )
            packages[name] = dist.version
    return packages


def migrations(data):
    if b"Migration" not in data:
        return []
    result = []
    for call in ast.walk(ast.parse(data)):
        if not isinstance(call, ast.Call) or getattr(call.func, "id", None) not in {
            "Migration",
            "_Migration",
        }:
            continue
        args = dict(zip(("version", "name"), call.args))
        args.update({k.arg: k.value for k in call.keywords})
        result.append({key: ast.literal_eval(args[key]) for key in ("version", "name")})
    return sorted(result, key=lambda row: row["version"])


def inventory(records, changes, config, python):
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet

    missing = REQUIRED - records.keys()
    check(not missing, f"Missing inputs: {sorted(missing)}")
    for prefix in ("web/.next/server/app/", "web/.next/static/"):
        check(
            any(n.startswith(prefix) and n.endswith(".js") for n in records),
            f"Missing JS: {prefix}",
        )
    check(config["web/.next/BUILD_ID"].strip(), "Empty Next build ID")
    project = tomllib.loads(config["pyproject.toml"].decode())["project"]
    check(
        python["version"] in SpecifierSet(project["requires-python"]),
        "Incompatible Python",
    )
    for spec in project["dependencies"]:
        req = Requirement(spec)
        version = python["packages"].get(normalize(req.name))
        check(
            version and version in req.specifier,
            f"Missing or incompatible Python package: {req.name}",
        )
    web = json.loads(config["web/package.json"])
    lock = json.loads(config["web/package-lock.json"])["packages"]
    check(web["dependencies"] == lock[""]["dependencies"], "Stale web lock")
    packages = {}
    for path, entry in lock.items():
        if not path:
            continue
        check(
            re.fullmatch(
                r"node_modules/(?:@[\w-][\w.-]*/)?[\w-][\w.-]*(?:/node_modules/(?:@[\w-][\w.-]*/)?[\w-][\w.-]*)*",
                path,
            )
            and all(part not in {"", ".", ".."} for part in path.split("/")),
            "Unsafe web lock path",
        )
        packages[path] = {
            "version": entry["version"],
            "required": not (entry.get("optional") or entry.get("dev")),
        }
    for dep in set(web["dependencies"]) | {"next"}:
        check(
            packages["node_modules/" + dep]["required"],
            f"Missing web dependency: {dep}",
        )
    return {
        "format": 1,
        "version": project["version"],
        "files": records,
        "migrations": changes,
        "python": python,
        "web": {"node": web["engines"]["node"], "packages": packages},
    }


def collect(items, python):
    records, changes, config = {}, {}, {}
    seen = set()
    for name, mode, data in items:
        key = unicodedata.normalize("NFC", name).casefold()
        check(
            allowed(name) and key not in seen and mode in (0o644, 0o755),
            f"Unsafe member: {name}",
        )
        seen.add(key)
        records[name] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "mode": mode,
            "size": len(data),
        }
        if name in REQUIRED:
            config[name] = data
        if name.startswith("pramanyx/") and name.endswith(".py"):
            if rows := migrations(data):
                changes[name] = rows
    return inventory(records, changes, config, python)


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def checksum(stream):
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def write(archive, name, mode, data):
    info = ZipInfo(name)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | mode) << 16
    archive.writestr(info, data)


def build(source, output):
    names = paths(source)
    check(
        not output.resolve().is_relative_to(source.resolve()),
        "Choose output outside source",
    )
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        target = Path(tmp) / "release.zip"
        with ZipFile(target, "x") as archive:

            def inputs():
                for name in names:
                    path = source / name
                    mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
                    data = path.read_bytes()
                    write(archive, name, mode, data)
                    yield name, mode, data

            manifest = collect(
                inputs(),
                {"version": platform.python_version(), "packages": installed()},
            )
            write(archive, MANIFEST, 0o644, encode(manifest))
        target.chmod(0o600)
        with target.open("rb") as stream:
            sha = checksum(stream)
        os.link(target, output)
    return summary(manifest, sha)


def summary(manifest, sha):
    return {
        "sha256": sha,
        "version": manifest["version"],
        "files": len(manifest["files"]),
    }


def runtime(manifest, modules):
    expected = manifest["python"]
    check(platform.python_version() == expected["version"], "Python version mismatch")
    current = installed()
    errors = [
        f"{name}=={v}"
        for name, v in expected["packages"].items()
        if current.get(name) != v
    ]
    check(not errors, f"Missing or mismatched Python packages: {errors}")
    web = manifest["web"]
    minimum = re.fullmatch(r">=(\d+\.\d+\.\d+)", web["node"])
    check(minimum, "Unsupported Node requirement")
    node = shutil.which("node")
    check(node, "Missing node executable")
    version = subprocess.check_output(
        [node, "--version"], text=True, env={}, timeout=10
    ).strip()
    check(
        re.fullmatch(r"v\d+\.\d+\.\d+", version)
        and tuple(map(int, version[1:].split(".")))
        >= tuple(map(int, minimum[1].split("."))),
        f"Requires Node {web['node']}",
    )
    check(
        modules.is_dir() and not modules.is_symlink(), "Missing or linked node_modules"
    )
    base = modules.resolve()
    for name, meta in web["packages"].items():
        package = base / name.removeprefix("node_modules/")
        path = package / "package.json"
        check(path.resolve() == path, f"Linked web dependency: {name}")
        if not meta["required"] and not package.exists():
            continue
        check(path.is_file(), f"Missing {name}")
        actual = json.loads(path.read_bytes())
        check(
            actual["name"] == name.split("node_modules/")[-1]
            and actual["version"] == meta["version"],
            f"Web package mismatch: {name}",
        )
    binary = base / "next/dist/bin/next"
    check(
        binary.resolve() == binary and binary.is_file(),
        "Missing or linked Next executable",
    )


def publish(stage, destination):
    # Plain POSIX rename can replace a concurrently created empty directory.
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(stage), os.fsencode(destination)
    if sys.platform == "darwin":
        status = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        status = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise ValueError("Exclusive publication requires macOS or Linux")
    if status:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), destination)


def verify(bundle, sha, modules=None, dest=None):
    check(
        not bundle.is_symlink() and bundle.is_file(), "Expected regular release archive"
    )
    with bundle.open("rb") as stream:
        check(checksum(stream) == sha, "Archive SHA-256 mismatch")
        with ZipFile(stream) as archive:
            entries = archive.infolist()
            check(
                entries
                and entries[-1].filename == MANIFEST
                and entries[-1].external_attr >> 16 == stat.S_IFREG | 0o644,
                "Missing release manifest",
            )
            for info in entries:
                check(
                    info.filename == info.orig_filename
                    and stat.S_ISREG(info.external_attr >> 16),
                    "Invalid member or link",
                )
            raw = archive.read(MANIFEST)
            manifest = collect(
                (
                    (i.filename, stat.S_IMODE(i.external_attr >> 16), archive.read(i))
                    for i in entries[:-1]
                ),
                json.loads(raw)["python"],
            )
            check(encode(manifest) == raw, "Release manifest mismatch")
            if modules is not None:
                runtime(manifest, modules)
            if dest is not None:
                check(
                    modules is not None and not os.path.lexists(dest),
                    "Expected fresh destination",
                )
                with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                    stage = Path(tmp) / "release"
                    stage.mkdir(mode=0o700)
                    for name, record in manifest["files"].items():
                        path = stage / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        data = archive.read(name)
                        check(
                            hashlib.sha256(data).hexdigest() == record["sha256"],
                            "File changed",
                        )
                        with path.open("xb") as output:
                            output.write(data)
                        path.chmod(record["mode"])
                    (stage / MANIFEST).write_bytes(raw)
                    publish(stage, dest)
    return summary(manifest, sha)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build")
    builder.add_argument("--source", type=Path, default=Path.cwd())
    builder.add_argument("--output", type=Path, required=True)
    for action in ("verify", "preflight", "install"):
        cmd = commands.add_parser(action)
        cmd.add_argument("bundle", type=Path)
        cmd.add_argument("--sha256", required=True)
        if action != "verify":
            cmd.add_argument("--node-modules", type=Path, required=True)
        if action == "install":
            cmd.add_argument("--dest", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            result = build(args.source, args.output)
        else:
            result = verify(
                args.bundle,
                args.sha256,
                getattr(args, "node_modules", None),
                getattr(args, "dest", None),
            )
    except (
        OSError,
        ValueError,
        BadZipFile,
        KeyError,
        TypeError,
        ImportError,
        SyntaxError,
        subprocess.SubprocessError,
        RuntimeError,
    ) as exc:
        parser.exit(1, f"Release refused: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
