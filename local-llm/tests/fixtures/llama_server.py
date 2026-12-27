from __future__ import annotations

import argparse
import json
import select
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

parser = argparse.ArgumentParser()
for argument in (
    "host",
    "port",
    "model",
    "alias",
    "ctx-size",
    "api-key-file",
    "parallel",
):
    parser.add_argument(f"--{argument}", required=True)
parser.add_argument("--no-webui", action="store_true", required=True)
parser.add_argument("--spec-type")
parser.add_argument("--spec-draft-model")
parser.add_argument("--spec-draft-n-max", type=int)
args = parser.parse_args()
artifact = Path(args.model)
events = artifact.with_suffix(".events")


def record(event: str) -> None:
    with events.open("a", encoding="utf-8") as file:
        file.write(event + "\n")


record(f"start:{args.alias}")
if args.alias == "broken":
    print(
        "error loading model: unknown model architecture: 'ricursive'",
        file=sys.stderr,
        flush=True,
    )
    raise SystemExit(17)


class Handler(BaseHTTPRequestHandler):
    def respond(self, status: int, data: object) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self) -> bool:
        key = Path(args.api_key_file).read_text(encoding="utf-8").strip()
        if self.headers.get("Authorization") == f"Bearer {key}":
            return True
        self.respond(401, {})
        return False

    def do_GET(self) -> None:
        if self.path == "/health":
            self.respond(200, {"status": "ok"})
        elif self.authorized():
            self.respond(200, {"data": [{"id": args.alias}]})

    def do_POST(self) -> None:
        if not self.authorized():
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/v1/chat/completions" or request.get("model") != args.alias:
            self.respond(404, {})
            return
        record(f"chat:{args.alias}")
        content = f"{artifact.name}:{args.ctx_size}"
        if args.spec_type:
            content += f":spec={args.spec_type}"
        if args.spec_draft_model:
            content += f":draft={Path(args.spec_draft_model).name}"
        if args.spec_draft_n_max is not None:
            content += f":n={args.spec_draft_n_max}"
        if args.alias == "misdirected":
            self.respond(421, {})
            return
        if request.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            event = json.dumps(
                {"model": args.alias, "choices": [{"delta": {"content": content}}]}
            )
            self.wfile.write(f"data: {event}\n\n".encode())
            while not artifact.with_suffix(".finish").exists():
                if select.select([self.connection], [], [], 0.02)[0]:
                    record("disconnected")
                    return
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self.respond(
            200,
            {
                "object": "chat.completion",
                "model": args.alias,
                "choices": [{"message": {"role": "assistant", "content": content}}],
            },
        )


with HTTPServer((args.host, int(args.port)), Handler) as server:
    server.serve_forever()
