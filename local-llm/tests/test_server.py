from __future__ import annotations

import http.client
import json
import os
import select
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "server.py"
FIXTURE = Path(__file__).with_name("fixtures") / "llama_server.py"


class ServerTests(unittest.TestCase):
    def serve(self, models: dict[str, int] | None = None) -> None:
        directory = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="llm-test-"))
        )
        self.artifact = directory / "test.gguf"
        self.artifact.write_text("fixture, not model weights", encoding="utf-8")
        executable = directory / "llama-server"
        executable.write_text(
            f"#!{sys.executable}\n{FIXTURE.read_text(encoding='utf-8')}",
            encoding="utf-8",
        )
        executable.chmod(0o700)
        models = models or {"ripple-fast": 2048, "ripple-long": 4096}
        config = directory / "config.json"
        config.write_text(
            json.dumps(
                {
                    "port": 0,
                    "models": {
                        name: {
                            "backend": "llama.cpp",
                            "executable": str(executable),
                            "artifact": str(self.artifact),
                            "contextSize": size,
                        }
                        for name, size in models.items()
                    },
                }
            ),
            encoding="utf-8",
        )
        app = self.enterContext(
            subprocess.Popen(
                [sys.executable, "-B", str(ENTRY), "serve", str(config)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        self.addCleanup(self.stop_server, app)
        if app.stdout is None:
            self.fail("Server stdout pipe is missing")
        self.assertTrue(
            select.select([app.stdout], [], [], 5)[0], "Server did not start"
        )
        line = app.stdout.readline()
        if not line:
            self.fail(f"Server did not start: {app.communicate(timeout=5)[1]}")
        info = json.loads(line)
        self.url = urlsplit(info["url"])
        self.control_socket = info["controlSocket"]

    def stop_server(self, app: subprocess.Popen[str]) -> None:
        if app.poll() is not None:
            return
        app.terminate()
        try:
            _, stderr = app.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            app.kill()
            app.communicate(timeout=3)
            self.fail("Server did not stop gracefully")
        self.assertEqual(app.returncode, 0, stderr)

    @contextmanager
    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection(
            self.url.hostname, self.url.port, timeout=5
        )
        try:
            if body is None:
                connection.request(method, path)
            else:
                connection.request(
                    method, path, json.dumps(body), {"Content-Type": "application/json"}
                )
            with connection.getresponse() as response:
                yield response
        finally:
            connection.close()

    def chat(self, name, **options):
        return self.request(
            "POST",
            "/v1/chat/completions",
            {
                "model": name,
                "messages": [{"role": "user", "content": "Fixture input"}],
                **options,
            },
        )

    def events(self) -> list[str]:
        try:
            return (
                self.artifact.with_suffix(".events")
                .read_text(encoding="utf-8")
                .splitlines()
            )
        except FileNotFoundError:
            return []

    def control(self, command, *args):
        result = subprocess.run(
            [sys.executable, "-B", str(ENTRY), command, self.control_socket, *args],
            capture_output=True,
            text=True,
            timeout=7,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_lists_configured_models_without_starting_backend(self):
        self.serve()
        with self.request("GET", "/v1/models") as response:
            self.assertEqual(response.status, 200)
            models = json.load(response)
        self.assertEqual(models["object"], "list")
        self.assertEqual(
            [(model["id"], model["object"]) for model in models["data"]],
            [("ripple-fast", "model"), ("ripple-long", "model")],
        )
        self.assertEqual(self.events(), [])

    def test_selects_named_settings_for_same_artifact(self):
        self.serve()
        for name, content in [
            ("ripple-fast", "test.gguf:2048"),
            ("ripple-long", "test.gguf:4096"),
        ]:
            with self.chat(name) as response:
                self.assertEqual(response.status, 200)
                answer = json.load(response)
            self.assertEqual(answer["model"], name)
            self.assertEqual(answer["choices"][0]["message"]["content"], content)

    def test_operator_stops_and_restarts_owned_process_at_same_public_url(self):
        self.serve()
        with self.request("POST", "/stop") as response:
            self.assertEqual(response.status, 404)
        pid = self.control("start", "ripple-fast")["pid"]
        os.kill(pid, 0)
        self.assertEqual(self.control("stop")["pid"], pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        with self.request("GET", "/v1/models") as response:
            self.assertEqual(response.status, 200)
        replacement = self.control("start", "ripple-fast")["pid"]
        self.assertNotEqual(replacement, pid)
        with self.chat("ripple-fast") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response)["model"], "ripple-fast")
        self.assertEqual(self.control("stop")["pid"], replacement)
        with self.assertRaises(ProcessLookupError):
            os.kill(replacement, 0)

    def test_sse_delivers_a_frame_before_backend_completion_and_done_after(self):
        self.serve()
        with self.chat("ripple-fast", stream=True) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
            frame = response.readline()
            self.assertTrue(frame.startswith(b"data: "))
            self.assertEqual(
                json.loads(frame[6:])["choices"][0]["delta"]["content"],
                "test.gguf:2048",
            )
            self.assertEqual(response.readline(), b"\n")
            self.artifact.with_suffix(".finish").touch()
            self.assertEqual(response.read(), b"data: [DONE]\n\n")

    def test_unknown_model_does_not_launch_a_fallback(self):
        self.serve()
        with self.chat("ripple-missing") as response:
            self.assertEqual(response.status, 404)
            self.assertEqual(json.load(response)["error"]["code"], "model_not_found")
        self.assertEqual(self.events(), [])

    def test_startup_error_does_not_fall_back_and_next_request_can_start(self):
        self.serve({"broken": 2048, "ripple-fast": 2048})
        with self.chat("broken") as response:
            self.assertEqual(response.status, 503)
            self.assertEqual(
                json.load(response)["error"]["code"], "backend_start_failed"
            )
        self.assertEqual(self.events(), ["start:broken"])
        with self.chat("ripple-fast") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response)["model"], "ripple-fast")

    def test_disconnect_closes_upstream_without_replay(self):
        self.serve()
        with self.chat("ripple-fast", stream=True) as response:
            self.assertTrue(response.readline().startswith(b"data: "))
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and "disconnected" not in self.events():
            time.sleep(0.02)
        self.assertIn("disconnected", self.events())
        with self.chat(
            "ripple-fast",
            messages=[{"role": "user", "content": "Different fixture input"}],
        ) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response)["model"], "ripple-fast")
        self.assertEqual(
            self.events(),
            [
                "start:ripple-fast",
                "chat:ripple-fast",
                "disconnected",
                "chat:ripple-fast",
            ],
        )

    def test_upstream_421_does_not_replay_completion(self):
        self.serve({"misdirected": 2048})
        with self.chat("misdirected") as response:
            self.assertEqual(response.status, 502)
            self.assertEqual(
                json.load(response)["error"]["code"], "backend_rejected_request"
            )
        self.assertEqual(self.events(), ["start:misdirected", "chat:misdirected"])

    def test_unsupported_options_do_not_start_backend(self):
        self.serve()
        with self.chat(
            "ripple-fast", audio={"voice": "alloy", "format": "wav"}
        ) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual(json.load(response)["error"]["code"], "unsupported_option")
        self.assertEqual(self.events(), [])
