"""Serve the verified Next build without writing route caches into the release."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_api
import local_upgrade


@contextmanager
def staged_web(release, pin):
    release = local_upgrade.canonical(release)
    local_api.check_payload(release, pin)
    with tempfile.TemporaryDirectory(prefix="pilot-web-") as tmp:
        web = Path(tmp).resolve() / "web"
        local_upgrade.require(not web.is_relative_to(release), "Use external TMPDIR")
        shutil.copytree(release / "web", web)
        yield web


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--node-modules", type=Path, required=True)
    args = parser.parse_args()
    modules = local_upgrade.canonical(args.node_modules)
    binary = local_upgrade.canonical(modules / "next/dist/bin/next")
    os.umask(0o077)
    with staged_web(args.release, args.manifest_sha256) as web:
        env = dict(
            PATH=os.environ["PATH"],
            HOME=str(web.parent),
            TMPDIR=str(web.parent),
            NODE_PATH=str(modules),
            NEXT_TELEMETRY_DISABLED="1",
            PRAMANYX_API_BASE="http://127.0.0.1:18381",
            PRAMANYX_CHAT_ORIGIN="http://localhost:3001",
        )
        proc = subprocess.Popen(
            ["node", binary, "start", "-H", "127.0.0.1", "-p", "3001"], cwd=web, env=env
        )
        try:
            signal.signal(signal.SIGTERM, lambda *_: proc.terminate())
            return proc.wait()
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    sys.exit(main())
