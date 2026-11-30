"""Weightless loopback backend for launcher qualification, never a model server."""

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time


class FixtureState:
    def __init__(self, directory, model, port):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", model):
            raise ValueError("invalid fixture model name")
        self.directory = Path(directory)
        self.path = self.directory / (model + ".json")
        self.ready_path = self.directory / (model + ".ready")
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.data = {
            "model": model,
            "port": port,
            "pid": os.getpid(),
            "identity": secrets.token_hex(16),
            "control_token": secrets.token_urlsafe(32),
            "running": True,
            "started_at": time.monotonic(),
            "active": 0,
            "cancelled": 0,
            "requests": 0,
        }
        self.save()

    def save(self):
        with self.lock:
            temporary = self.path.with_suffix(".tmp")
            fd = os.open(temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as handle:
                json.dump(self.data, handle)
            os.replace(temporary, self.path)

    def snapshot(self, *, private=False):
        with self.lock:
            return {
                k: v for k, v in self.data.items() if private or k != "control_token"
            }

    def change(self, **deltas):
        with self.lock:
            for key, value in deltas.items():
                self.data[key] += value
            self.save()


class FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def log_message(self, *_args):
        pass  # Never log request bodies or authentication headers.

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        state = self.server.state
        if self.path == "/health":
            ready = state.ready_path.is_file()
            self.reply(200 if ready else 503, {"status": "ok" if ready else "loading"})
        elif self.path == "/fixture/state":
            self.reply(200, state.snapshot())
        elif self.path == "/v1/models":
            self.reply(200, {"data": [{"id": state.data["model"]}]})
        else:
            self.reply(404, {"error": {"type": "not_found"}})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= length <= 16384:
                self.close_connection = True
                self.reply(413, {"error": {"type": "fixture_body_limit"}})
                return
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("object required")
        except (ValueError, TimeoutError):
            self.close_connection = True
            self.reply(400, {"error": {"type": "invalid_request"}})
            return
        state = self.server.state
        if self.path == "/fixture/shutdown":
            token = body.get("control_token")
            if not isinstance(token, str) or not hmac.compare_digest(
                token, state.data["control_token"]
            ):
                self.reply(403, {"error": {"type": "forbidden"}})
                return
            self.reply(200, {"stopping": True})
            state.stop.set()
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if self.path != "/v1/chat/completions":
            self.reply(501, {"error": {"type": "unsupported_fixture_protocol"}})
            return
        if not state.ready_path.is_file():
            self.reply(503, {"error": {"type": "model_not_ready"}})
            return
        state.change(active=1, requests=1)
        cancelled = False
        try:
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                while not state.stop.is_set():
                    self.wfile.write(
                        b'data: {"choices":[{"delta":{"content":"fixture"}}]}\n\n'
                    )
                    self.wfile.flush()
                    if state.stop.wait(0.05):
                        break
            else:
                self.reply(
                    200,
                    {
                        "model": state.data["model"],
                        "seen_model": body.get("model"),
                        "choices": [
                            {
                                "message": {"role": "assistant", "content": "FIXTURE"},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                )
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            cancelled = True
        finally:
            state.change(active=-1, cancelled=int(cancelled))


def make_server(directory, model, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), FixtureHandler)
    server.daemon_threads = True
    server.state = FixtureState(directory, model, server.server_address[1])
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    if not args.state_dir.is_dir() or not 1 <= args.port <= 65535:
        parser.error(
            "an existing private state directory and valid TCP port are required"
        )
    server = make_server(args.state_dir, args.model, args.port)
    try:
        server.serve_forever(poll_interval=0.05)
    except KeyboardInterrupt:
        pass
    finally:
        server.state.stop.set()
        server.server_close()
        with server.state.lock:
            server.state.data["running"] = False
            server.state.data["stopped_at"] = time.monotonic()
            server.state.save()


if __name__ == "__main__":
    main()
