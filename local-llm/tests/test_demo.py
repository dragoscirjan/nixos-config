"""Exercise the demo's public HTTPS and loopback chat routes without weights."""

import contextlib
import http.client
import json
import os
import select
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


DEMO = Path(__file__).resolve().parents[1] / "demo"
FIRST = b'data: {"fixture":1}\n\n'
LAST = b"data: [DONE]\n\n"


class BackendFixture(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_json(
            200,
            {
                "data": [{"id": "example"}],
                "forwarded_key": "Authorization" in self.headers,
            },
        )

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        mode = request.get("model")
        if mode == "disconnect" or mode == "stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(FIRST) + len(LAST)))
            self.end_headers()
            self.wfile.write(FIRST)
            self.wfile.flush()
            if mode == "disconnect":
                if (
                    select.select([self.connection], [], [], 4)[0]
                    and self.connection.recv(1) == b""
                ):
                    self.server.disconnected.set()
                self.close_connection = True
            elif self.server.finish.wait(4):
                self.wfile.write(LAST)
                self.wfile.flush()
        elif mode == "example":
            self.send_json(
                200, {"choices": [{"message": {"content": "Hello from the fixture."}}]}
            )
        else:
            self.send_json(404, {"error": {"code": "model_not_found"}})

    def send_json(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


@contextlib.contextmanager
def running_process(*args):
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"NODE_OPTIONS", "NODE_USE_ENV_PROXY"}
    }
    process = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment
    )
    try:
        if not select.select([process.stdout], [], [], 6)[0]:
            raise AssertionError("Demo process did not announce readiness")
        line = process.stdout.readline()
        if not line:
            raise AssertionError(
                f"Demo process failed to start (exit {process.poll()})"
            )
        yield json.loads(line)
    finally:
        if process.poll() is None:
            process.terminate()
        process.communicate(timeout=6)


class DemoIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        openssl = shutil.which("openssl")
        if not cls.node or not openssl:
            raise unittest.SkipTest("demo fixtures require Node.js and OpenSSL")
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        root = Path(directory.name)
        cls.cert, cls.tls_key, cls.api_key = (
            root / name for name in ("tls.crt", "tls.key", "api-key")
        )
        config = root / "openssl.cnf"
        config.write_text(
            "[req]\nprompt=no\ndistinguished_name=subject\nx509_extensions=test\n"
            "[subject]\nCN=localhost test\n"
            "[test]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                openssl,
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-days",
                "1",
                "-config",
                str(config),
                "-out",
                str(cls.cert),
                "-keyout",
                str(cls.tls_key),
            ],
            check=True,
            capture_output=True,
        )
        cls.context = ssl.create_default_context(cafile=str(cls.cert))
        cls.backend = ThreadingHTTPServer(("127.0.0.1", 0), BackendFixture)
        cls.backend.finish = threading.Event()
        cls.backend.disconnected = threading.Event()
        cls.addClassCleanup(cls.backend.server_close)
        threading.Thread(target=cls.backend.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.backend.shutdown)
        cls.upstream = f"http://127.0.0.1:{cls.backend.server_port}/v1"

    def request(self, port, path, *, key=None, tls=True, body=None, origin=None):
        conn = (
            http.client.HTTPSConnection(
                "127.0.0.1", port, timeout=4, context=self.context
            )
            if tls
            else http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        )
        headers = {} if key is None else {"Authorization": f"Bearer {key}"}
        if origin is not None:
            headers["Origin"] = origin
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        try:
            conn.request(
                "GET" if body is None else "POST", path, body=body, headers=headers
            )
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def gateway(self):
        return running_process(
            self.node,
            str(DEMO / "gateway.js"),
            self.upstream,
            str(self.api_key),
            str(self.cert),
            str(self.tls_key),
            "0",
        )

    def test_gateway_requires_current_key_and_only_exposes_inference(self):
        with self.gateway() as ready:
            port = ready["loopbackPort"]
            first_key = self.api_key.read_text().strip()
            self.assertEqual(self.api_key.stat().st_mode & 0o077, 0)
            self.assertEqual(self.request(port, "/v1/models")[0], 401)
            self.assertEqual(self.request(port, "/v1/models", key="wrong-key")[0], 401)
            status, body = self.request(port, "/v1/models", key=first_key)
            self.assertEqual(status, 200)
            self.assertEqual(
                json.loads(body), {"data": [{"id": "example"}], "forwarded_key": False}
            )
            self.assertEqual(self.request(port, "/", key=first_key)[0], 404)
            self.assertEqual(
                self.request(port, "/chat", key=first_key, body={})[0], 404
            )
            self.assertEqual(
                self.request(port, "/v1/start", key=first_key, body={})[0], 404
            )
            status, body = self.request(
                port, "/v1/chat/completions", key=first_key, body={"model": "missing"}
            )
            self.assertEqual(
                (status, json.loads(body)["error"]["code"]), (404, "model_not_found")
            )
        self.assertFalse(self.api_key.exists())
        with self.gateway() as ready:
            second_key = self.api_key.read_text().strip()
            self.assertNotEqual(first_key, second_key)
            self.assertEqual(
                self.request(ready["loopbackPort"], "/v1/models", key=first_key)[0], 401
            )

    def test_gateway_streams_and_closes_upstream_on_disconnect(self):
        with self.gateway() as ready:
            key = self.api_key.read_text().strip()
            for model in ("stream", "disconnect"):
                with contextlib.closing(
                    http.client.HTTPSConnection(
                        "127.0.0.1",
                        ready["loopbackPort"],
                        timeout=3,
                        context=self.context,
                    )
                ) as conn:
                    conn.request(
                        "POST",
                        "/v1/chat/completions",
                        body=json.dumps({"model": model}),
                        headers={
                            "Authorization": f"Bearer {key}",
                            "Content-Type": "application/json",
                        },
                    )
                    with conn.getresponse() as res:
                        self.assertEqual(res.status, 200)
                        self.assertTrue(
                            res.getheader("Content-Type").startswith(
                                "text/event-stream"
                            )
                        )
                        self.assertEqual(res.read(len(FIRST)), FIRST)
                        if model == "stream":
                            self.backend.finish.set()
                            self.assertEqual(res.read(), LAST)
                        else:
                            conn.sock.shutdown(socket.SHUT_RDWR)
            self.assertTrue(
                self.backend.disconnected.wait(4),
                "Upstream stayed open after client disconnected",
            )

    def test_local_chat_replies_and_rejects_foreign_origin(self):
        with running_process(
            self.node, str(DEMO / "chat.js"), self.upstream, "example", "0"
        ) as ready:
            port = ready["port"]
            self.assertEqual(ready["url"], f"http://127.0.0.1:{port}/")
            status, body = self.request(port, "/", tls=False)
            self.assertEqual(status, 200)
            self.assertIn(b"Local LLM chat", body)
            message = {"messages": [{"role": "user", "content": "Hello"}]}
            self.assertEqual(
                self.request(
                    port,
                    "/chat",
                    tls=False,
                    body=message,
                    origin="http://outside.invalid",
                )[0],
                403,
            )
            status, body = self.request(
                port,
                "/chat",
                tls=False,
                body=message,
                origin=f"http://127.0.0.1:{port}",
            )
            self.assertEqual(
                (status, json.loads(body)), (200, {"reply": "Hello from the fixture."})
            )

    def test_launcher_uses_the_supplied_model_config_and_stops_cleanly(self):
        config = self.cert.parent / "models.json"
        profile = {
            "backend": "llama.cpp",
            "executable": "/unused/llama-server",
            "artifact": "/unused/model.gguf",
            "contextSize": 2048,
        }
        original = {"port": 8888, "models": {"example": profile, "second": profile}}
        config.write_text(json.dumps(original), encoding="utf-8")
        with running_process(
            sys.executable,
            "-B",
            str(DEMO / "run.py"),
            str(config),
            "--chat-model",
            "second",
            "--tls-cert",
            str(self.cert),
            "--tls-key",
            str(self.tls_key),
            "--api-key-file",
            str(self.api_key),
            "--gateway-port",
            "0",
            "--chat-port",
            "0",
        ) as ready:
            self.assertIsNone(ready["lanApi"])
            port = int(ready["loopbackApi"].split(":")[-1].split("/")[0])
            status, body = self.request(
                port, "/v1/models", key=self.api_key.read_text().strip()
            )
            self.assertEqual(status, 200)
            self.assertEqual(
                {m["id"] for m in json.loads(body)["data"]}, {"example", "second"}
            )
        self.assertFalse(self.api_key.exists())
        self.assertEqual(json.loads(config.read_text()), original)


if __name__ == "__main__":
    unittest.main()
