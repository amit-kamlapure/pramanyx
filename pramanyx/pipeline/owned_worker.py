"""One bounded local native operation, isolated from the API's provider credentials."""

import importlib
import importlib.util
import json
from pathlib import Path
import sys


def main():
    data = json.load(sys.stdin)
    root = Path(data.pop("root"))
    fmt = data.pop("format")
    if (
        root != Path.cwd()
        or fmt not in ("iceberg", "delta")
        or any(p.is_symlink() for p in root.rglob("*"))
    ):
        raise ValueError("Invalid owned storage.")
    # Fail even on empty reads before reserving a write in a missing installation.
    importlib.import_module("pyarrow")
    importlib.import_module("deltalake" if fmt == "delta" else "pyiceberg.catalog.sql")
    spec = importlib.util.spec_from_file_location(
        "adapter", Path(__file__).with_name("owned_" + fmt + ".py")
    )
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    if "operation" in data:
        result = adapter.commit(root, **data)
    else:
        result = adapter.read(root, **data)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
