"""Weightless substitute for the installed MLX-LM serving package."""

import argparse
import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path


class ResponseGenerator:
    def __init__(self, model):
        self.model = model

    def stop_and_join(self):
        pass


class APIHandler(BaseHTTPRequestHandler):
    def __init__(self, responses, *args):
        self.model = responses.model
        super().__init__(*args)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        artifact = Path(body["model"]) / "fixture.txt"
        if body["model"] != self.model or not artifact.is_file():
            self.send_error(400)
            return
        content = artifact.read_text(encoding="utf-8")
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            frame = {"model": self.model, "choices": [{"delta": {"content": content}}]}
            self.wfile.write(f"data: {json.dumps(frame)}\n\ndata: [DONE]\n\n".encode())
        else:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "model": self.model,
                        "choices": [{"message": {"content": content}}],
                    }
                ).encode()
            )


def _run_http_server(_host, _port, _responses):
    raise AssertionError("Fixture must not open a TCP port")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--log-level")
    args = parser.parse_args()
    _run_http_server("127.0.0.1", args.port, ResponseGenerator(args.model))
