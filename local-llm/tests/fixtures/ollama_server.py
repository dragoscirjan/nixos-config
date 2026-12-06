import hashlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

if (
    sys.argv[1:] != ["serve"]
    or os.environ.get("OLLAMA_NO_CLOUD") != "1"
    or os.environ.get("OLLAMA_NOPRUNE") != "1"
):
    raise SystemExit(17)

executable = Path(sys.argv[0])
store = Path(os.environ["OLLAMA_MODELS"])
home = Path(os.environ["HOME"])
if store.parent != home or home == executable.parent:
    raise SystemExit(18)
(manifest,) = list((store / "manifests").glob("*/*/*/*"))
alias = manifest.parent.name
contents = manifest.read_bytes()
digest = hashlib.sha256(contents).hexdigest()
parameters = {"num_ctx": int(os.environ["OLLAMA_CONTEXT_LENGTH"])}
for layer in json.loads(contents)["layers"]:
    if layer.get("mediaType") == "application/vnd.ollama.image.params":
        blob = store / "blobs" / layer["digest"].replace(":", "-")
        parameters.update(json.loads(blob.read_bytes()))
loaded = False
poll_failed = False
unload_failed = False


def record(event):
    with executable.with_suffix(".events").open("a", encoding="utf-8") as file:
        file.write(event + "\n")


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        global poll_failed
        if self.path == "/api/tags":
            self.respond(
                200, {"models": [{"name": alias + ":latest", "digest": digest}]}
            )
        elif self.path == "/api/ps":
            if not loaded and alias == "retry-poll" and not poll_failed:
                poll_failed = True
                record("poll-error")
                self.respond(500, {})
                return
            if not loaded:
                record("absent")
            models = [{"name": alias + ":latest", "digest": digest}] if loaded else []
            self.respond(200, {"models": models})
        else:
            record("unexpected:" + self.path)
            self.respond(404, {})

    def do_POST(self):
        global loaded, unload_failed
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body.get("model") != alias:
            self.respond(404, {})
        elif self.path == "/api/generate" and body.get("prompt") == "":
            stopping = body.get("keep_alive") == 0
            if (
                stopping
                and alias in ("retry-stop", "lost-ack", "unload-denied")
                and (not unload_failed or alias == "unload-denied")
            ):
                unload_failed = True
                if alias == "lost-ack":
                    loaded = False
                record("unload-error")
                self.respond(500, {})
                return
            loaded = not stopping
            record("load" if loaded else "unload")
            self.respond(
                200, {"done": True, "done_reason": "load" if loaded else "unload"}
            )
        elif self.path == "/v1/chat/completions" and loaded:
            record("chat")
            answer = f"ollama:{parameters['num_ctx']}"
            if "top_k" in parameters:
                answer += f":top_k={parameters['top_k']}"
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                frame = json.dumps(
                    {"model": alias, "choices": [{"delta": {"content": answer}}]}
                )
                self.wfile.write(f"data: {frame}\n\ndata: [DONE]\n\n".encode())
            else:
                self.respond(
                    200, {"model": alias, "choices": [{"message": {"content": answer}}]}
                )
        else:
            record("unexpected:" + self.path)
            self.respond(404, {})


host, port = os.environ["OLLAMA_HOST"].split(":")
if host != "127.0.0.1":
    raise SystemExit(19)
with HTTPServer((host, int(port)), Handler) as server:
    record("serve")
    server.serve_forever()
