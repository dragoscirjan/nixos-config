from __future__ import annotations

import hashlib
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

from lm_studio_fixture import (
    FIXTURE_TOKEN,
    GUI_ID,
    INSTANCE_ID,
    MODEL_KEY,
    lm_studio_fixture,
)

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "server.py"
FIXTURES = Path(__file__).with_name("fixtures")


class ServerTests(unittest.TestCase):
    def serve(
        self,
        models: dict[str, int] | None = None,
        *,
        llama_extra: dict[str, dict[str, object]] | None = None,
        ollama: dict[str, object] | None = None,
        lm_studio: dict[str, object] | None = None,
        mlx: dict[str, object] | None = None,
        allowed_hosts: list[str] | None = None,
        bind: str | None = None,
        api_key_file: Path | None = None,
        tls: dict[str, str] | None = None,
    ) -> None:
        directory = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="llm-test-"))
        )
        self.artifact = directory / "test.gguf"
        self.artifact.write_text("fixture, not model weights", encoding="utf-8")
        self.draft_artifact = directory / "draft.gguf"
        self.draft_artifact.write_text("fixture draft", encoding="utf-8")
        executable = directory / "llama-server"
        executable.write_text(
            f"#!{sys.executable}\n{(FIXTURES / 'llama_server.py').read_text(encoding='utf-8')}",
            encoding="utf-8",
        )
        executable.chmod(0o700)
        models = models or {"ripple-fast": 2048, "ripple-long": 4096}
        extra = llama_extra or {}
        config = directory / "config.json"
        payload: dict[str, object] = {
            "port": 0,
            "models": {
                name: {
                    "backend": "llama.cpp",
                    "executable": str(executable),
                    "artifact": str(self.artifact),
                    "contextSize": size,
                    **(
                        {
                            k: (
                                str(self.draft_artifact)
                                if k == "draftArtifact" and v == "__DRAFT__"
                                else v
                            )
                            for k, v in extra.get(name, {}).items()
                        }
                    ),
                }
                for name, size in models.items()
            }
            | (ollama or {})
            | (lm_studio or {})
            | (mlx or {}),
        }
        if allowed_hosts is not None:
            payload["allowedHosts"] = allowed_hosts
        if bind is not None:
            payload["bind"] = bind
        if api_key_file is not None:
            payload["apiKeyFile"] = str(api_key_file)
        if tls is not None:
            payload["tls"] = tls
        config.write_text(json.dumps(payload), encoding="utf-8")
        app = self.enterContext(
            subprocess.Popen(
                [sys.executable, "-B", str(ENTRY), "serve", str(config)],
                env=os.environ
                | {
                    "PYTHONPATH": str(FIXTURES / "mlx"),
                    "MLXLM_USE_MODELSCOPE": "true",
                }
                if mlx
                else None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        self.app = app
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
    def request(self, method, path, body=None, *, timeout=5):
        connection = http.client.HTTPConnection(
            self.url.hostname, self.url.port, timeout=timeout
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

    def control_result(self, command, *args):
        return subprocess.run(
            [sys.executable, "-B", str(ENTRY), command, self.control_socket, *args],
            capture_output=True,
            text=True,
            timeout=7,
            check=False,
        )

    def control(self, command, *args):
        result = self.control_result(command, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def attached_lm_studio(
        self,
        *,
        model: str = MODEL_KEY,
        defer_unload: bool = False,
        loaded_by_gui: bool = False,
        require_token: bool = False,
        ignore_context: bool = False,
    ) -> int:
        port = self.enterContext(
            lm_studio_fixture(
                defer_unload=defer_unload,
                loaded_by_gui=loaded_by_gui,
                require_token=require_token,
                ignore_context=ignore_context,
            )
        )
        profile: dict[str, object] = {
            "backend": "lm-studio",
            "serverPort": port,
            "model": model,
            "contextSize": 3072,
        }
        if require_token:
            directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
            token_file = directory / "studio-token"
            token_file.write_text(FIXTURE_TOKEN + "\n", encoding="ascii")
            profile["tokenFile"] = str(token_file)
        self.serve(lm_studio={"studio": profile})
        return port

    def test_lm_studio_streams_the_loaded_model_on_the_ripple_url(self):
        port = self.attached_lm_studio()
        with self.chat("ripple-fast") as response:
            self.assertEqual(response.status, 200)
            response.read()
        with self.chat("studio", stream=True) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), "text/event-stream")
            frame = json.loads(response.readline().removeprefix(b"data: "))
            self.assertEqual(frame["choices"][0]["delta"]["content"], "lm-studio:3072")
            self.assertEqual(response.read(), b"\ndata: [DONE]\n\n")
        with self.chat("ripple-fast") as response:
            self.assertEqual(response.status, 200)
            response.read()
        self.assertEqual(self.lm_studio_instances(port), {GUI_ID})

    def test_lm_studio_can_attach_to_a_token_protected_server(self):
        self.attached_lm_studio(require_token=True)
        with self.chat("studio", stream=True) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"data: [DONE]", response.read())
        self.assertEqual(self.control("stop"), {"pid": None})

    def lm_studio_request(self, port, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            if body is None:
                connection.request("GET", path)
            else:
                connection.request(
                    "POST", path, json.dumps(body), {"Content-Type": "application/json"}
                )
            with connection.getresponse() as response:
                self.assertEqual(response.status, 200)
                return json.load(response)
        finally:
            connection.close()

    def lm_studio_instances(self, port: int) -> set[str]:
        models = self.lm_studio_request(port, "/api/v1/models")["models"]
        return {
            instance["id"] for model in models for instance in model["loaded_instances"]
        }

    def test_lm_studio_stop_requires_confirmed_unload_and_preserves_gui_model(self):
        port = self.attached_lm_studio(defer_unload=True)
        self.assertEqual(self.control("start", "studio"), {"pid": None})
        self.assertEqual(self.lm_studio_instances(port), {GUI_ID, INSTANCE_ID})
        stopped = self.control_result("stop")
        self.assertNotEqual(stopped.returncode, 0)
        self.assertIn("LM Studio unload was not confirmed", stopped.stderr)
        with self.chat("studio", stream=True) as response:
            self.assertEqual(response.status, 503)
            self.assertEqual(
                json.load(response)["error"]["code"], "backend_stop_unconfirmed"
            )
        self.assertEqual(self.control("stop"), {"pid": None})
        self.assertEqual(self.lm_studio_instances(port), {GUI_ID})

    def test_lm_studio_stop_does_not_unload_an_external_replacement(self):
        port = self.attached_lm_studio()
        self.control("start", "studio")
        unload = {"instance_id": INSTANCE_ID}
        self.lm_studio_request(port, "/api/v1/models/unload", unload)
        self.lm_studio_request(
            port, "/api/v1/models/load", {"model": MODEL_KEY, "context_length": 4096}
        )
        stopped = self.control_result("stop")
        try:
            self.assertNotEqual(stopped.returncode, 0)
            self.assertIn("instance changed", stopped.stderr)
            self.assertEqual(self.lm_studio_instances(port), {GUI_ID, INSTANCE_ID})
        finally:
            if INSTANCE_ID in self.lm_studio_instances(port):
                self.lm_studio_request(port, "/api/v1/models/unload", unload)
        self.control("stop")

    def test_lm_studio_does_not_adopt_an_existing_gui_load_of_the_target(self):
        port = self.attached_lm_studio(loaded_by_gui=True)
        result = self.control_result("start", "studio")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already loaded outside this server", result.stderr)
        self.control("stop")
        self.assertEqual(self.lm_studio_instances(port), {GUI_ID, INSTANCE_ID})

    def test_lm_studio_rejects_and_releases_a_load_with_the_wrong_context(self):
        port = self.attached_lm_studio(ignore_context=True)
        with self.chat("studio", stream=True) as response:
            self.assertEqual(response.status, 503)
            self.assertIn(
                "requested instance and context",
                json.load(response)["error"]["message"],
            )
        self.assertEqual(self.lm_studio_instances(port), {GUI_ID})

    def test_missing_lm_studio_model_does_not_change_loaded_models(self):
        port = self.attached_lm_studio(model="fixture/not-installed")
        with self.chat("studio", stream=True) as response:
            self.assertEqual(response.status, 404)
            self.assertEqual(json.load(response)["error"]["code"], "model_unavailable")
        self.assertEqual(self.lm_studio_instances(port), {GUI_ID})

    def test_missing_ollama_model_does_not_start_or_mutate_store(self):
        store = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="llm-store-"))
        )
        marker = store / "keep"
        marker.write_text("unrelated", encoding="utf-8")
        self.serve(
            ollama={
                "gemma": {
                    "backend": "ollama",
                    "modelStore": str(store),
                    "model": "gemma3:1b",
                    "executable": str(store / "not-started"),
                    "contextSize": 2048,
                }
            }
        )
        with self.chat("gemma") as response:
            self.assertEqual(response.status, 404)
            self.assertEqual(json.load(response)["error"]["code"], "model_unavailable")
        self.assertEqual(list(store.iterdir()), [marker])
        self.assertEqual(marker.read_text(encoding="utf-8"), "unrelated")
        self.assertEqual(self.events(), [])

    def ollama_fixture(
        self,
        *,
        cloud: bool = False,
        name: str = "gemma",
        context_override: int | None = None,
    ) -> tuple[dict[str, object], Path, Path]:
        root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="llm-ollama-test-"))
        )
        executable = root / "ollama"
        executable.write_text(
            f"#!{sys.executable}\n{(FIXTURES / 'ollama_server.py').read_text()}",
            encoding="utf-8",
        )
        executable.chmod(0o700)
        store = root / "installed"
        (store / "blobs").mkdir(parents=True)
        manifest = store / "manifests/registry.ollama.ai/library/gemma3/1b"
        manifest.parent.mkdir(parents=True)

        def blob(data, media_type):
            digest = hashlib.sha256(data).hexdigest()
            (store / "blobs" / f"sha256-{digest}").write_bytes(data)
            return {
                "digest": f"sha256:{digest}",
                "mediaType": media_type,
                "size": len(data),
            }

        config = (
            {"remote_host": "https://example.invalid", "remote_model": "gemma3"}
            if cloud
            else {}
        )
        layers = [blob(b"GGUF-fixture", "application/vnd.ollama.image.model")]
        if context_override is not None:
            layers.append(
                blob(
                    json.dumps({"num_ctx": context_override, "top_k": 17}).encode(),
                    "application/vnd.ollama.image.params",
                )
            )
        manifest.write_text(
            json.dumps(
                {
                    "config": blob(
                        json.dumps(config).encode(),
                        "application/vnd.docker.container.image.v1+json",
                    ),
                    "layers": layers,
                }
            ),
            encoding="utf-8",
        )
        unrelated = manifest.parent.with_name("unrelated") / "latest"
        unrelated.parent.mkdir()
        unrelated.write_bytes(manifest.read_bytes())
        profile: dict[str, object] = {
            name: {
                "backend": "ollama",
                "modelStore": str(store),
                "model": "gemma3:1b",
                "executable": str(executable),
                "contextSize": 2048,
            }
        }
        return profile, store, executable.with_suffix(".events")

    def test_ollama_and_llama_cpp_share_url_with_targeted_unload(self):
        ollama, store, events = self.ollama_fixture()

        def snapshot():
            return {
                p.relative_to(store): p.read_bytes()
                for p in store.rglob("*")
                if p.is_file()
            }

        before = snapshot()
        self.serve({"ripple-fast": 2048}, ollama=ollama)
        with self.request("GET", "/v1/models") as response:
            self.assertEqual(
                [model["id"] for model in json.load(response)["data"]],
                ["ripple-fast", "gemma"],
            )
        with self.chat("ripple-fast") as response:
            self.assertEqual(json.load(response)["model"], "ripple-fast")
        with self.chat("gemma") as response:
            self.assertEqual(response.status, 200)
            result = json.load(response)
            self.assertEqual(result["model"], "gemma")
            self.assertEqual(result["choices"][0]["message"]["content"], "ollama:2048")
        pid = self.control("start", "gemma")["pid"]
        with self.chat("gemma", stream=True) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
            frame = json.loads(response.readline()[6:])
            self.assertEqual(frame["model"], "gemma")
            self.assertEqual(frame["choices"][0]["delta"]["content"], "ollama:2048")
            self.assertEqual(response.read(), b"\ndata: [DONE]\n\n")
        self.assertEqual(self.control("stop")["pid"], pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(
            events.read_text(encoding="utf-8").splitlines(),
            ["serve", "load", "chat", "chat", "unload", "absent"],
        )
        self.assertEqual(snapshot(), before)
        with self.chat("ripple-fast") as response:
            self.assertEqual(json.load(response)["model"], "ripple-fast")

    def test_ollama_unload_confirmation_retries_transient_inventory_error(self):
        name = "retry-poll"
        ollama, _, events = self.ollama_fixture(name=name)
        self.serve(ollama=ollama)
        pid = self.control("start", name)["pid"]
        self.assertEqual(self.control("stop")["pid"], pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(
            events.read_text().splitlines()[-3:], ["unload", "poll-error", "absent"]
        )

    def test_failed_ollama_stop_keeps_daemon_for_retry(self):
        name = "retry-stop"
        ollama, _, events = self.ollama_fixture(name=name)
        self.serve(ollama=ollama)
        pid = self.control("start", name)["pid"]
        self.assertNotEqual(self.control_result("stop").returncode, 0)
        os.kill(pid, 0)
        self.assertEqual(self.control("start", name)["pid"], pid)
        self.assertEqual(self.control("stop")["pid"], pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(
            events.read_text().splitlines()[-3:], ["unload-error", "unload", "absent"]
        )

    def test_ollama_stop_retry_confirms_empty_inventory_without_replaying_unload(self):
        name = "lost-ack"
        ollama, _, events = self.ollama_fixture(name=name)
        self.serve(ollama=ollama)
        pid = self.control("start", name)["pid"]
        self.assertNotEqual(self.control_result("stop").returncode, 0)
        os.kill(pid, 0)
        self.assertEqual(self.control("stop")["pid"], pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(
            events.read_text().splitlines(), ["serve", "load", "unload-error", "absent"]
        )

    def test_server_shutdown_reaps_ollama_when_explicit_unload_keeps_failing(self):
        name = "unload-denied"
        ollama, _, _ = self.ollama_fixture(name=name)
        self.serve(ollama=ollama)
        pid = self.control("start", name)["pid"]
        self.assertIn(
            "Ollama unload was not confirmed", self.control_result("stop").stderr
        )
        os.kill(pid, 0)
        self.stop_server(self.app)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_ollama_chat_uses_profile_context_even_with_conflicting_model_defaults(
        self,
    ):
        ollama, store, _ = self.ollama_fixture(context_override=4096)
        source = {p: p.read_bytes() for p in store.rglob("*") if p.is_file()}
        self.serve(ollama=ollama)
        with self.chat("gemma") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(
                json.load(response)["choices"][0]["message"]["content"],
                "ollama:2048:top_k=17",
            )
        with self.chat("gemma", stream=True) as response:
            frame = json.loads(response.readline()[6:])
            self.assertEqual(
                frame["choices"][0]["delta"]["content"], "ollama:2048:top_k=17"
            )
            self.assertEqual(response.read(), b"\ndata: [DONE]\n\n")
        self.assertEqual(
            {p: p.read_bytes() for p in store.rglob("*") if p.is_file()}, source
        )

    def test_remote_ollama_manifest_is_not_launched(self):
        ollama, _, events = self.ollama_fixture(cloud=True)
        self.serve(ollama=ollama)
        with self.chat("gemma") as response:
            self.assertEqual(response.status, 404)
            self.assertEqual(json.load(response)["error"]["code"], "model_unavailable")
        self.assertFalse(events.exists())

    def mlx_fixture(self, artifact_name: str = "Qwen-fixture") -> dict[str, object]:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        artifact = directory / artifact_name
        artifact.mkdir()
        (artifact / "config.json").write_text("{}", encoding="utf-8")
        (artifact / "fixture.txt").write_text(artifact_name, encoding="utf-8")
        return {
            "backend": "mlx-lm",
            "executable": sys.executable,
            "artifact": str(artifact),
        }

    def test_mlx_streams_the_exact_local_model_at_the_shared_url(self):
        self.serve(mlx={"qwen-mlx": self.mlx_fixture()})
        with self.request("GET", "/v1/models") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(
                "qwen-mlx", [model["id"] for model in json.load(response)["data"]]
            )
        with self.chat("qwen-mlx", stream=True) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
            frame = response.readline()
            self.assertTrue(frame.startswith(b"data: "))
            chunk = json.loads(frame[6:])
            self.assertEqual(chunk["model"], "qwen-mlx")
            self.assertEqual(chunk["choices"][0]["delta"]["content"], "Qwen-fixture")
            self.assertEqual(response.read(), b"\ndata: [DONE]\n\n")
        pid = self.control("start", "qwen-mlx")["pid"]
        with self.chat("ripple-fast") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response)["model"], "ripple-fast")
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_mlx_reports_a_load_failure_without_falling_back(self):
        broken = self.mlx_fixture()
        (Path(str(broken["artifact"])) / "fixture.txt").unlink()
        self.serve(mlx={"broken-mlx": broken, "qwen-mlx": self.mlx_fixture()})
        with self.chat("broken-mlx") as response:
            self.assertEqual(response.status, 503)
            self.assertEqual(
                json.load(response)["error"]["code"], "backend_start_failed"
            )
        self.assertIsNone(self.control("stop")["pid"])
        with self.chat("qwen-mlx") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response)["model"], "qwen-mlx")

    @unittest.skipUnless(
        os.environ.get("TEST_MLX_READINESS_DEADLINE") == "1",
        "opt into the three-minute wall-clock readiness test",
    )
    def test_mlx_startup_has_one_deadline_for_headers_and_body(self):
        slow = self.mlx_fixture()
        config = Path(str(slow["artifact"])) / "config.json"
        # Each gap is shorter than the startup deadline; together they exceed it.
        config.write_text(json.dumps({"response_delay": 100}), encoding="utf-8")
        self.serve(mlx={"slow-mlx": slow})
        body = {"model": "slow-mlx", "messages": [{"role": "user", "content": "Hi"}]}
        with self.request(
            "POST", "/v1/chat/completions", body, timeout=190
        ) as response:
            self.assertEqual(response.status, 503)
            self.assertEqual(
                json.load(response)["error"]["code"], "backend_start_failed"
            )
        self.assertIsNone(self.control("stop")["pid"])
        with self.chat("ripple-fast") as response:
            self.assertEqual(response.status, 200)

    def test_operator_stops_and_restarts_mlx_worker(self):
        self.serve(mlx={"qwen-mlx": self.mlx_fixture()})
        pid = self.control("start", "qwen-mlx")["pid"]
        os.kill(pid, 0)
        self.assertEqual(self.control("stop")["pid"], pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        replacement = self.control("start", "qwen-mlx")["pid"]
        self.assertNotEqual(replacement, pid)
        with self.chat("qwen-mlx") as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.control("stop")["pid"], replacement)
        with self.assertRaises(ProcessLookupError):
            os.kill(replacement, 0)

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
            error = json.load(response)["error"]
            self.assertEqual(error["code"], "backend_start_failed")
            self.assertIn("code 17", error["message"])
            self.assertIn("unknown model architecture: 'ricursive'", error["message"])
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

    def test_accepts_librechat_openai_options_and_multipart_text_messages(self):
        self.serve()
        with self.request(
            "POST",
            "/v1/chat/completions",
            {
                "model": "ripple-fast",
                "messages": [
                    {"role": "developer", "content": "Be concise."},
                    {
                        "role": "user",
                        "name": "owner",
                        "content": [
                            {"type": "text", "text": "Hello "},
                            {"type": "text", "text": "from LibreChat"},
                        ],
                    },
                ],
                "max_completion_tokens": 64,
                "stop": ["\n\n"],
                "frequency_penalty": 0,
                "presence_penalty": 0,
                "seed": 42,
                "n": 1,
                "user": "librechat-user-1",
                "stream": False,
            },
        ) as response:
            self.assertEqual(response.status, 200)
            answer = json.load(response)
        self.assertEqual(answer["model"], "ripple-fast")
        self.assertEqual(answer["choices"][0]["message"]["content"], "test.gguf:2048")

    def test_rejects_multimodal_image_parts_without_starting_backend(self):
        self.serve()
        with self.request(
            "POST",
            "/v1/chat/completions",
            {
                "model": "ripple-fast",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Describe this"},
                            {
                                "type": "image_url",
                                "image_url": {"url": "https://example.invalid/a.png"},
                            },
                        ],
                    }
                ],
            },
        ) as response:
            self.assertEqual(response.status, 400)
            self.assertEqual(json.load(response)["error"]["code"], "unsupported_option")
        self.assertEqual(self.events(), [])

    def test_allows_configured_container_bridge_host_header_for_librechat(self):
        self.serve(allowed_hosts=["host.docker.internal"])
        connection = http.client.HTTPConnection(
            self.url.hostname, self.url.port, timeout=5
        )
        try:
            connection.request(
                "GET",
                "/v1/models",
                headers={"Host": f"host.docker.internal:{self.url.port}"},
            )
            with connection.getresponse() as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(
                    [m["id"] for m in json.load(response)["data"]],
                    ["ripple-fast", "ripple-long"],
                )
        finally:
            connection.close()

    def test_llama_cpp_speculative_decoding_draft_and_ngram_modes(self):
        self.serve(
            {"llama-draft": 4096, "ripple-ngram": 2048},
            llama_extra={
                "llama-draft": {
                    "specType": "draft-simple",
                    "draftArtifact": "__DRAFT__",
                    "draftMaxTokens": 5,
                },
                "ripple-ngram": {"specType": "ngram-mod"},
            },
        )
        with self.chat("llama-draft") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(
                json.load(response)["choices"][0]["message"]["content"],
                "test.gguf:4096:spec=draft-simple:draft=draft.gguf:n=5",
            )
        with self.chat("ripple-ngram") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(
                json.load(response)["choices"][0]["message"]["content"],
                "test.gguf:2048:spec=ngram-mod",
            )

    def test_mlx_speculative_decoding_loads_draft_checkpoint(self):
        target = self.mlx_fixture("Llama-70B")
        draft = self.mlx_fixture("Llama-1B-draft")
        spec_profile = {
            **target,
            "draftArtifact": draft["artifact"],
            "draftMaxTokens": 4,
        }
        # Also verify alias "__draft__" does not collide with the draft model path.
        self.serve(mlx={"llama-mlx-spec": spec_profile, "__draft__": spec_profile})
        with self.chat("llama-mlx-spec") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(
                json.load(response)["choices"][0]["message"]["content"],
                "Llama-70B+draft=Llama-1B-draft:n=4",
            )
        with self.chat("__draft__") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(
                json.load(response)["choices"][0]["message"]["content"],
                "Llama-70B+draft=Llama-1B-draft:n=4",
            )

    def test_read_server_settings_and_validate_chat_enforce_contracts(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import llama_backend
        import server

        self.assertEqual(
            llama_backend.validate_speculative(None, "/tmp/draft.gguf", 4),
            ("draft-simple", "/tmp/draft.gguf", 4),
        )
        with self.assertRaises(ValueError):
            llama_backend.validate_speculative("draft-dflash2", None, None)
        with self.assertRaises(ValueError):
            llama_backend.validate_speculative("ngram-mod", "/tmp/draft.gguf", None)
        with self.assertRaises(ValueError):
            llama_backend.validate_speculative("ngram-mod", None, 99)

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for label, payload in (
            (
                "ngram-with-draft",
                {
                    "port": 8080,
                    "models": {
                        "m": {
                            "backend": "llama.cpp",
                            "executable": "/bin/echo",
                            "artifact": "/tmp/a.gguf",
                            "contextSize": 2048,
                            "specType": "ngram-mod",
                            "draftArtifact": "/tmp/d.gguf",
                        }
                    },
                },
            ),
            (
                "dflash2-no-draft",
                {
                    "port": 8080,
                    "models": {
                        "m": {
                            "backend": "llama.cpp",
                            "executable": "/bin/echo",
                            "artifact": "/tmp/a.gguf",
                            "contextSize": 2048,
                            "specType": "draft-dflash2",
                        }
                    },
                },
            ),
            (
                "mlx-draft-tokens-no-draft",
                {
                    "port": 8080,
                    "models": {
                        "m": {
                            "backend": "mlx-lm",
                            "executable": "/bin/echo",
                            "artifact": "/tmp/mlx",
                            "draftMaxTokens": 4,
                        }
                    },
                },
            ),
            (
                "lm-studio-same-port",
                {
                    "port": 1234,
                    "models": {
                        "m": {
                            "backend": "lm-studio",
                            "serverPort": 1234,
                            "model": "qwen",
                            "contextSize": 2048,
                        }
                    },
                },
            ),
        ):
            cfg = directory / f"{label}.json"
            cfg.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError, msg=label):
                server.read_server_settings(cfg)

        base = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
        with self.assertRaises(server.ApiError):
            server.validate_chat(
                {**base, "max_tokens": 10, "max_completion_tokens": 20}
            )
        with self.assertRaises(server.ApiError):
            server.validate_chat(
                {**base, "stream": False, "stream_options": {"include_usage": True}}
            )
        with self.assertRaises(server.ApiError):
            server.validate_chat({**base, "n": 2})

    def test_non_loopback_bind_requires_api_key_file(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import server

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        base_model = {
            "m": {
                "backend": "llama.cpp",
                "executable": "/bin/echo",
                "artifact": "/tmp/a.gguf",
                "contextSize": 2048,
            }
        }
        for label, payload in (
            ("public-no-key", {"port": 8080, "bind": "0.0.0.0", "models": base_model}),
            ("invalid-bind", {"port": 8080, "bind": "not-an-ip", "models": base_model}),
            (
                "relative-key-file",
                {
                    "port": 8080,
                    "bind": "0.0.0.0",
                    "apiKeyFile": "relative/key",
                    "models": base_model,
                },
            ),
        ):
            cfg = directory / f"{label}.json"
            cfg.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError, msg=label):
                server.read_server_settings(cfg)

    def test_bearer_auth_protects_remote_endpoint_and_rejects_bad_tokens(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key_file = directory / "api-key"
        secret_key = "sk-local-test-shared-token-1234567890"
        key_file.write_text(f"{secret_key}\n", encoding="utf-8")
        key_file.chmod(0o600)

        self.serve(bind="0.0.0.0", api_key_file=key_file)
        port = self.url.port

        # Missing Authorization -> 401 with WWW-Authenticate: Bearer
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", "/v1/models", headers={"Host": f"100.64.0.9:{port}"})
            with conn.getresponse() as resp:
                self.assertEqual(resp.status, 401)
                self.assertEqual(resp.headers.get("WWW-Authenticate"), "Bearer")
                self.assertEqual(json.load(resp)["error"]["code"], "invalid_api_key")
        finally:
            conn.close()

        # Wrong Bearer token must not launch the backend
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(
                "POST",
                "/v1/chat/completions",
                json.dumps(
                    {
                        "model": "ripple-fast",
                        "messages": [{"role": "user", "content": "hi"}],
                    }
                ),
                {
                    "Content-Type": "application/json",
                    "Host": f"100.64.0.9:{port}",
                    "Authorization": "Bearer wrong-token",
                },
            )
            with conn.getresponse() as resp:
                self.assertEqual(resp.status, 401)
                resp.read()
        finally:
            conn.close()
        self.assertEqual(self.events(), [])

        # Valid Bearer token with VPN Host header succeeds on /v1/models and chat
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(
                "GET",
                "/v1/models",
                headers={
                    "Host": f"100.64.0.9:{port}",
                    "Authorization": f"Bearer {secret_key}",
                },
            )
            with conn.getresponse() as resp:
                self.assertEqual(resp.status, 200)
                ids = [item["id"] for item in json.load(resp)["data"]]
                self.assertIn("ripple-fast", ids)
        finally:
            conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(
                "POST",
                "/v1/chat/completions",
                json.dumps(
                    {
                        "model": "ripple-fast",
                        "messages": [{"role": "user", "content": "hi"}],
                    }
                ),
                {
                    "Content-Type": "application/json",
                    "Host": f"100.64.0.9:{port}",
                    "Authorization": f"Bearer {secret_key}",
                },
            )
            with conn.getresponse() as resp:
                self.assertEqual(resp.status, 200)
                body = json.load(resp)
                self.assertEqual(
                    body["choices"][0]["message"]["content"], "test.gguf:2048"
                )
        finally:
            conn.close()

        # Cross-origin browser request is still rejected even with Bearer auth
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(
                "GET",
                "/v1/models",
                headers={
                    "Host": f"100.64.0.9:{port}",
                    "Authorization": f"Bearer {secret_key}",
                    "Origin": "https://evil.example",
                },
            )
            with conn.getresponse() as resp:
                self.assertEqual(resp.status, 403)
                resp.read()
        finally:
            conn.close()

    def test_tls_serves_https_with_self_signed_certificate(self):
        import ssl

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cert_file = directory / "cert.pem"
        key_file = directory / "key.pem"
        api_key_file = directory / "api-key"
        secret_key = "sk-local-tls-test-token-1234567890"
        api_key_file.write_text(f"{secret_key}\n", encoding="utf-8")
        api_key_file.chmod(0o600)

        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-keyout",
                str(key_file),
                "-out",
                str(cert_file),
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost,IP:127.0.0.1",
            ],
            check=True,
            capture_output=True,
        )

        self.serve(
            bind="127.0.0.1",
            api_key_file=api_key_file,
            tls={"certFile": str(cert_file), "keyFile": str(key_file)},
        )
        self.assertEqual(self.url.scheme, "https")

        ctx = ssl.create_default_context(cafile=str(cert_file))
        conn = http.client.HTTPSConnection(
            "127.0.0.1", self.url.port, context=ctx, timeout=5
        )
        try:
            conn.request(
                "GET",
                "/v1/models",
                headers={"Authorization": f"Bearer {secret_key}"},
            )
            with conn.getresponse() as resp:
                self.assertEqual(resp.status, 200)
                ids = [item["id"] for item in json.load(resp)["data"]]
                self.assertIn("ripple-fast", ids)
        finally:
            conn.close()

    def test_accepts_openai_tool_calling_messages_and_options_for_pi(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import server

        tool_def = {
            "type": "function",
            "function": {
                "name": "read",
                "description": "Read a local file",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        }
        payload = {
            "model": "ripple-fast",
            "messages": [
                {"role": "developer", "content": "You are a coding assistant."},
                {"role": "user", "content": "Read README.md"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "read",
                                "arguments": '{"path":"README.md"}',
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_1",
                    "name": "read",
                    "content": "# Project README",
                },
            ],
            "tools": [tool_def],
            "tool_choice": "auto",
            "parallel_tool_calls": False,
        }
        cleaned = server.validate_chat(payload)
        self.assertEqual(cleaned["tools"], [tool_def])
        self.assertEqual(cleaned["tool_choice"], "auto")
        self.assertIs(cleaned["parallel_tool_calls"], False)
        self.assertEqual(cleaned["messages"][2]["tool_calls"][0]["id"], "call_1")
        self.assertEqual(cleaned["messages"][3]["role"], "tool")
        self.assertEqual(cleaned["messages"][3]["tool_call_id"], "call_1")

        # Named tool_choice object is also accepted.
        named = server.validate_chat(
            {
                **payload,
                "tool_choice": {"type": "function", "function": {"name": "read"}},
            }
        )
        self.assertEqual(
            named["tool_choice"], {"type": "function", "function": {"name": "read"}}
        )

        # Invalid tool structures are rejected cleanly.
        with self.assertRaises(server.ApiError):
            server.validate_chat({**payload, "tools": [{"type": "code_interpreter"}]})
        with self.assertRaises(server.ApiError):
            server.validate_chat({**payload, "tool_choice": "invalid_mode"})
        with self.assertRaises(server.ApiError):
            server.validate_chat(
                {
                    "model": "ripple-fast",
                    "messages": [{"role": "tool", "content": "missing id"}],
                }
            )

        # End-to-end chat request with tools succeeds through serve().
        self.serve()
        with self.request("POST", "/v1/chat/completions", payload) as response:
            self.assertEqual(response.status, 200)
            body = json.load(response)
            self.assertEqual(body["choices"][0]["message"]["content"], "test.gguf:2048")
