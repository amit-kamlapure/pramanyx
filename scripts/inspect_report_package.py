"""Inspect a report/1 package offline with Python's standard library.

    python -I inspect_report_package.py report.json [--extract NEW_DIRECTORY]

Checksums detect corruption, not authenticity. Treat extracted files as untrusted.
This checks the container and JSON syntax, not report semantics or SQL safety.
"""

import argparse
import hashlib
import json
import math
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path


MAX_BYTES = 2 * 1024 * 1024
DOCUMENTS = {
    "definition.json": ("sources", "metrics", "joins", "access"),
    "dashboard.json": ("filters", "bindings", "tiles"),
    "dependencies.json": ("nodes", "edges"),
    "evidence.json": ("entries",),
}
FIXED = set(DOCUMENTS) | {"README.txt"}
QUERY = re.compile(r"queries/[a-z][a-z0-9_]{0,47}\.sql")
NOTICE = "Checksums detect corruption, not authenticity."


class PackageError(ValueError):
    """Only fixed, safe-to-print diagnostics belong here."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PackageError("Duplicate JSON key.")
        result[key] = value
    return result


def _finite_number(token):
    number = float(token)
    if not math.isfinite(number):
        raise PackageError("Non-finite JSON number.")
    return number


def _check_strings(value):
    # json.loads accepts escaped lone surrogates even in otherwise valid UTF-8.
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, list):
        for item in value:
            _check_strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            key.encode("utf-8")
            _check_strings(item)


def _parse(data, label):
    try:
        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_finite_number,
            parse_float=_finite_number,
        )
        _check_strings(value)
        return value
    except PackageError:
        raise
    except (ValueError, RecursionError):
        raise PackageError(f"Invalid UTF-8 or JSON in {label}.") from None


def read_package(path):
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise PackageError("Expected a regular package file.")
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise PackageError("Package exceeds 2 MiB.")

    package = _parse(raw, "package")
    if not isinstance(package, dict) or set(package) != {"format", "files", "sha256"}:
        raise PackageError("Expected exactly format, files and sha256.")
    if package["format"] != "report/1":
        raise PackageError("Expected report/1 format.")
    files, hashes = package["files"], package["sha256"]
    if not isinstance(files, dict) or not isinstance(hashes, dict) or files.keys() != hashes.keys():
        raise PackageError("Expected matching file and checksum maps.")
    queries = files.keys() - FIXED
    if not FIXED.issubset(files) or not 1 <= len(queries) <= 8:
        raise PackageError("Expected five fixed files and 1-8 SQL files.")
    if not all(QUERY.fullmatch(name) for name in queries):
        raise PackageError("Unexpected file path.")

    contents = {}
    for name, text in files.items():
        if not isinstance(text, str):
            raise PackageError("File contents must be text.")
        data = text.encode("utf-8")
        # Exact comparison also enforces 64 lowercase hexadecimal characters.
        if hashlib.sha256(data).hexdigest() != hashes[name]:
            raise PackageError("SHA-256 checksum mismatch.")
        contents[name] = data
    documents = {name: _parse(contents[name], name) for name in DOCUMENTS}
    return contents, documents


def _structure(name, document):
    if isinstance(document, list):
        return f"array, items={len(document)}"
    if not isinstance(document, dict):
        return "JSON scalar"
    counts = ["object", f"fields={len(document)}"]
    for key in DOCUMENTS[name]:
        if isinstance(document.get(key), (dict, list)):
            counts.append(f"{key}={len(document[key])}")
    return ", ".join(counts)


@contextmanager
def _directory(path, *, parent=None, create=False):
    # Open each component separately so a link cannot redirect a later write.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if create:
        os.mkdir(path, 0o700, dir_fd=parent)
    fd = os.open(path, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _extract(contents, destination):
    if not {os.open, os.mkdir} <= os.supports_dir_fd or not all(
        hasattr(os, flag) for flag in ("O_DIRECTORY", "O_NOFOLLOW")
    ):
        raise PackageError("Safe extraction requires no-follow directory descriptors.")
    if destination.name in ("", ".."):
        raise PackageError("Expected a new extraction directory.")

    with ExitStack() as stack:
        parent = None
        for part in destination.parent.parts:
            parent = stack.enter_context(_directory(part, parent=parent))
        root = stack.enter_context(_directory(destination.name, parent=parent, create=True))
        queries = stack.enter_context(_directory("queries", parent=root, create=True))
        for name, data in contents.items():
            folder = root if name in FIXED else queries
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = os.open(name.removeprefix("queries/"), flags, 0o600, dir_fd=folder)
            with os.fdopen(fd, "wb") as output:
                output.write(data)


def main():
    parser = argparse.ArgumentParser(
        description="Inspect a report/1 package offline without executing SQL.",
        epilog=NOTICE,
        allow_abbrev=False,
    )
    parser.add_argument("package", type=Path)
    parser.add_argument(
        "--extract",
        type=Path,
        metavar="DIR",
        help="write untrusted files to a new directory under an existing, link-free path",
    )
    args = parser.parse_args()
    try:
        contents, documents = read_package(args.package)
    except PackageError as error:
        parser.error(str(error))
    except OSError:
        parser.error("Cannot read package. Supply a regular file.")

    if args.extract:
        try:
            _extract(contents, args.extract)
        except PackageError as error:
            parser.error(str(error))
        except OSError:
            parser.error("Cannot extract safely. Use a fresh directory without links.")

    print(f"report/1  |  {len(contents)} files  |  SHA-256 checksums verified")
    for name, document in documents.items():
        print(f"  {name}: {_structure(name, document)}")
    print(f"  README.txt: {len(contents['README.txt'])} bytes")
    print(f"  SQL files: {len(contents) - len(FIXED)} (not executed)")
    print(NOTICE)
    if args.extract:
        print("Extracted untrusted files. Review before use.")


if __name__ == "__main__":
    main()
