"""Test-owned group leader and loopback listener; no engine or model code."""

import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path == "/health":
            body = {"status": "ok"}
        elif self.path == "/v1/models":
            body = {"data": [{"id": "fixture-target"}]}
        else:
            self.send_error(404)
            return
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def serve(ready: Path) -> None:
    with HTTPServer(("127.0.0.1", 0), Handler) as server:

        def watch_parent() -> None:
            # This control pipe also survives termination of the group leader.
            sys.stdin.buffer.read(1)
            server.shutdown()

        Thread(target=watch_parent, daemon=True).start()
        pending = ready.with_suffix(".tmp")
        pending.write_text(
            json.dumps({"pid": os.getpid(), "port": server.server_port}),
            encoding="utf-8",
        )
        pending.replace(ready)
        server.serve_forever(poll_interval=0.01)


def main() -> int:
    mode, ready = sys.argv[1:]
    if mode == "listener":
        serve(Path(ready))
        return 0
    if mode != "leader":
        return 2
    child = subprocess.Popen([sys.executable, "-I", "-B", __file__, "listener", ready])
    return child.wait()


if __name__ == "__main__":
    raise SystemExit(main())
