"""Weightless substitute for the installed MLX-LM serving package."""

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path


class ResponseGenerator:
    def __init__(self, model, draft_model=None, num_draft_tokens=None):
        self.model = model
        self.draft_model = draft_model
        self.num_draft_tokens = num_draft_tokens

    def stop_and_join(self):
        pass


class APIHandler(BaseHTTPRequestHandler):
    def __init__(self, responses, *args):
        self.model = responses.model
        self.draft_model = responses.draft_model
        self.num_draft_tokens = responses.num_draft_tokens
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
        if self.draft_model:
            draft_file = Path(self.draft_model) / "fixture.txt"
            if not draft_file.is_file():
                self.send_error(400)
                return
            content += f"+draft={draft_file.read_text(encoding='utf-8')}"
            if self.num_draft_tokens is not None:
                content += f":n={self.num_draft_tokens}"
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            frame = {"model": self.model, "choices": [{"delta": {"content": content}}]}
            self.wfile.write(f"data: {json.dumps(frame)}\n\ndata: [DONE]\n\n".encode())
        else:
            payload = json.dumps(
                {
                    "model": self.model,
                    "choices": [{"message": {"content": content}}],
                }
            ).encode()
            delay = json.loads(artifact.with_name("config.json").read_bytes()).get(
                "response_delay", 0
            )
            if delay:
                time.sleep(delay)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if delay:
                time.sleep(delay)
            self.wfile.write(payload)


def _run_http_server(_host, _port, _responses):
    raise AssertionError("Fixture must not open a TCP port")


def main():
    if os.environ.get("MLXLM_USE_MODELSCOPE", "").lower() == "true":
        raise ImportError("ModelScope is not installed in the fixture runtime")
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--draft-model")
    parser.add_argument("--num-draft-tokens", type=int)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--log-level")
    args = parser.parse_args()
    _run_http_server(
        "127.0.0.1",
        args.port,
        ResponseGenerator(args.model, args.draft_model, args.num_draft_tokens),
    )
