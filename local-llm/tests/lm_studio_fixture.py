from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

MODEL_KEY = "fixture/installed-model"
INSTANCE_ID = "fixture/loaded-instance"
GUI_ID = "fixture/gui-instance"
FIXTURE_TOKEN = "local-fixture-token"


@contextmanager
def lm_studio_fixture(
    *,
    defer_unload: bool = False,
    loaded_by_gui: bool = False,
    require_token: bool = False,
    ignore_context: bool = False,
) -> Iterator[int]:
    instances = {GUI_ID: ("fixture/gui-model", 4096)}
    if loaded_by_gui:
        instances[INSTANCE_ID] = (MODEL_KEY, 3072)

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def reply(self, body: object, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def authorized(self) -> bool:
            if (
                require_token
                and self.headers.get("Authorization") != f"Bearer {FIXTURE_TOKEN}"
            ):
                self.reply({}, 401)
                return False
            return True

        def do_GET(self) -> None:
            if not self.authorized():
                return
            if self.path != "/api/v1/models":
                self.reply({}, 404)
                return
            self.reply(
                {
                    "models": [
                        {
                            "type": "llm",
                            "key": key,
                            "loaded_instances": [
                                {"id": name, "config": {"context_length": context}}
                                for name, (model, context) in instances.items()
                                if model == key
                            ],
                        }
                        for key in (MODEL_KEY, "fixture/gui-model")
                    ]
                }
            )

        def do_POST(self) -> None:
            nonlocal defer_unload
            if not self.authorized():
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/v1/models/load" and body.get("model") == MODEL_KEY:
                context = 1024 if ignore_context else body["context_length"]
                instances[INSTANCE_ID] = (MODEL_KEY, context)
                loaded: dict[str, object] = {
                    "type": "llm",
                    "status": "loaded",
                    "instance_id": INSTANCE_ID,
                }
                if body.get("echo_load_config"):
                    loaded["load_config"] = {"context_length": context}
                self.reply(loaded)
            elif (
                self.path == "/api/v1/models/unload"
                and (instance := body.get("instance_id")) in instances
            ):
                if defer_unload:
                    defer_unload = False
                else:
                    del instances[instance]
                self.reply({"instance_id": instance})
            elif (
                self.path == "/v1/chat/completions"
                and (instance := body.get("model")) in instances
            ):
                _, context = instances[instance]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                frame = {"choices": [{"delta": {"content": f"lm-studio:{context}"}}]}
                self.wfile.write(
                    f"data: {json.dumps(frame)}\n\ndata: [DONE]\n\n".encode()
                )
            else:
                self.reply({}, 400)

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()
