"""Run the lab on loopback, or export a self-contained interactive replay."""

from __future__ import annotations

import argparse
import itertools
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from engine import DEFAULT, HERE, OPTIONS, Lab


def collect(lab, path):
    records = []
    for values in itertools.product(*OPTIONS.values()):
        cfg = dict(zip(OPTIONS, values))
        if cfg["metric"] == "Median" and cfg["width"] != DEFAULT["width"]:
            continue
        if cfg["filter"] == "DuckDB" and (
            not cfg["floor"] or cfg["metric"] == "Median"
        ):
            continue
        records.append(lab.run(cfg))
        if len(records) % 18 == 0:
            print(f"Measured {len(records)} plans", flush=True)
    path.write_text(
        json.dumps(
            {"runs": records, "time": datetime.now(timezone.utc).isoformat()},
            separators=(",", ":"),
        )
    )


def page(data=None):
    raw = json.dumps(data, separators=(",", ":")).replace("<", r"\u003c")
    return (HERE / "lab.html").read_text().replace("/*DATA*/null", raw).encode()


class Handler(BaseHTTPRequestHandler):
    def send(self, status, data, mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "connect-src 'self'; img-src data:; frame-ancestors 'none'",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return (
            self.headers.get("Host") == host
            and self.headers.get("Origin", "http://" + host) == "http://" + host
        )

    def do_GET(self):
        if self.allowed() and self.path == "/":
            return self.send(200, page(), "text/html")
        self.send(404, b"{}")

    def do_POST(self):
        if (
            not self.allowed()
            or self.path != "/run"
            or self.headers.get("Content-Type") != "application/json"
        ):
            return self.send(403, b"{}")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 512:
                raise ValueError("Plan size out of range")
            config = json.loads(self.rfile.read(length))
            result = self.server.lab.run(config)
        except (ValueError, ArithmeticError) as exc:
            return self.send(400, json.dumps({"error": str(exc)}).encode())
        except Exception:
            self.send(500, b'{"error":"Engine error. No result verified."}')
            raise
        self.send(200, json.dumps(result).encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--record", type=Path, help="Measure the plan matrix and save JSON"
    )
    parser.add_argument(
        "--replay", type=Path, help="Use a recorded matrix to generate HTML"
    )
    parser.add_argument("--output", type=Path, default=HERE / "Engine-Lab.html")
    args = parser.parse_args()
    if args.replay:
        args.output.write_bytes(page(json.loads(args.replay.read_text())))
        return
    lab = Lab()
    try:
        if args.record:
            collect(lab, args.record)
            args.output.write_bytes(page(json.loads(args.record.read_text())))
        else:
            with HTTPServer(("127.0.0.1", args.port), Handler) as server:
                server.lab = lab
                print(f"http://127.0.0.1:{server.server_port}/", flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        lab.close()


if __name__ == "__main__":
    main()
