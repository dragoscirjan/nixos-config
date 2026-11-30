"""Provider qualification contract tests over real loopback HTTP, without models."""

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request


class ProviderServer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), ProviderHandler)
        self.loaded: list[dict[str, str | int]] = []
        self.loaded_key = "fixture/model"
        self.loads = self.unloads = 0
        self.release_delay = self.pending_release = 0
        self.stall_inventory_after_unload = False
        self.release_inventory_requested = threading.Event()
        self.refuse_release = False
        self.disconnect_on_unload = False
        self.auth_token: str | None = None
        self.redirect_inventory = False
        self.redirect_hits = 0
        self.wrong_model_after_load = False
        self.installed_digest = "0123456789abcdef" * 4
        self.malformed_inventory = False
        self.omit_lmstudio_instances = False
        self.omit_lmstudio_instances_after_unload = False
        self.actual_context = 512
        self.slow_inventory = False
        self.stall_stream = False
        self.stream_disconnected = threading.Event()


class ProviderHandler(BaseHTTPRequestHandler):
    @property
    def fixture(self):
        server = self.server
        if not isinstance(server, ProviderServer):
            raise TypeError("fixture handler requires a ProviderServer")
        return server

    def log_message(self, format, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def stream_until_disconnect(self, media_type, chunk):
        self.send_response(200)
        self.send_header("Content-Type", media_type)
        self.end_headers()
        self.wfile.write(chunk)
        self.wfile.flush()
        self.connection.settimeout(2)
        try:
            if self.connection.recv(1) == b"":
                self.fixture.stream_disconnected.set()
        except (ConnectionResetError, TimeoutError):
            pass

    def do_GET(self):
        if (
            self.fixture.auth_token
            and self.headers.get("Authorization") != "Bearer " + self.fixture.auth_token
        ):
            self.reply(401, {"error": "credential required"})
            return
        if self.path == "/api/v1/models" and self.fixture.slow_inventory:
            raw = b" " * 100 + b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                for byte in raw:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    threading.Event().wait(0.04)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if (
            self.path in {"/api/v1/models", "/api/tags", "/api/ps"}
            and self.fixture.malformed_inventory
        ):
            self.reply(200, {"models": [None]})
            return
        if self.path == "/api/v1/models":
            if self.fixture.redirect_inventory:
                self.send_response(302)
                self.send_header("Location", "/redirect-target")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.fixture.stall_inventory_after_unload and self.fixture.unloads:
                self.fixture.release_inventory_requested.set()
                threading.Event().wait(4)
                return
            if self.fixture.omit_lmstudio_instances or (
                self.fixture.omit_lmstudio_instances_after_unload
                and self.fixture.unloads
            ):
                self.reply(200, {"models": [{"key": "fixture/model"}]})
                return
            loaded = list(self.fixture.loaded)
            if self.fixture.pending_release:
                self.fixture.pending_release -= 1
                if self.fixture.pending_release == 0:
                    self.fixture.loaded = []
            if self.fixture.wrong_model_after_load and loaded:
                self.reply(
                    200,
                    {
                        "models": [
                            {"key": "fixture/model", "loaded_instances": []},
                            {"key": "foreign/model", "loaded_instances": loaded},
                        ]
                    },
                )
            else:
                self.reply(
                    200,
                    {
                        "models": [
                            {
                                "key": key,
                                "loaded_instances": loaded
                                if self.fixture.loaded_key == key
                                else [],
                            }
                            for key in ("fixture/model", "fixture/replacement")
                        ]
                    },
                )
        elif self.path == "/redirect-target":
            self.fixture.redirect_hits += 1
            self.reply(
                200, {"models": [{"key": "fixture/model", "loaded_instances": []}]}
            )
        elif self.path == "/test/redirect-count":
            self.reply(200, {"count": self.fixture.redirect_hits})
        elif self.path == "/api/tags":
            self.reply(
                200,
                {
                    "models": [
                        {
                            "name": "fixture/model",
                            "digest": self.fixture.installed_digest,
                        }
                    ]
                },
            )
        elif self.path == "/api/ps":
            self.reply(200, {"models": list(self.fixture.loaded)})
        elif self.path == "/api/version":
            self.reply(200, {"version": "fixture-version-not-native"})
        elif self.path == "/test/stream-status":
            self.reply(200, {"disconnected": self.fixture.stream_disconnected.wait(1)})
        elif self.path == "/test/status":
            self.reply(
                200,
                {
                    "loads": self.fixture.loads,
                    "unloads": self.fixture.unloads,
                    "loaded": self.fixture.loaded,
                },
            )
        else:
            self.reply(404, {"error": "unknown fixture route"})

    def do_POST(self):
        if (
            self.fixture.auth_token
            and self.headers.get("Authorization") != "Bearer " + self.fixture.auth_token
        ):
            self.reply(401, {"error": "credential required"})
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/v1/models/load" and body["model"] in {
            "fixture/model",
            "fixture/replacement",
        }:
            self.fixture.loads += 1
            self.fixture.loaded_key = body["model"]
            self.fixture.loaded = [{"id": "owned-fixture"}]
            self.reply(
                200,
                {
                    "instance_id": "owned-fixture",
                    "status": "loaded",
                    "load_config": {"context_length": self.fixture.actual_context},
                },
            )
        elif (
            self.path == "/api/v1/models/unload"
            and body["instance_id"] == "owned-fixture"
        ):
            self.fixture.unloads += 1
            if self.fixture.disconnect_on_unload:
                return  # Close without a response; the mutation outcome is unknown.
            if self.fixture.refuse_release:
                self.reply(503, {"error": "simulated unload failure"})
                return
            self.fixture.pending_release = self.fixture.release_delay
            if not self.fixture.pending_release:
                self.fixture.loaded = []
            self.reply(200, {"instance_id": "owned-fixture"})
        elif (
            self.path == "/v1/chat/completions"
            and body["model"] == "owned-fixture"
            and body.get("stream") is True
            and body.get("max_tokens") == 256
        ):
            if self.fixture.stall_stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                threading.Event().wait(4)
                return
            self.stream_until_disconnect(
                "text/event-stream",
                b'data: {"choices":[{"delta":{"role":"assistant"},"finish_reason":null}]}\n\n'
                b'data: {"choices":[{"delta":{"content":"one"},"finish_reason":null}]}\n\n',
            )
        elif self.path == "/api/generate" and body["model"] == "fixture/model":
            if body.get("stream") and body.get("options") == {
                "num_ctx": 512,
                "num_predict": 256,
            }:
                self.stream_until_disconnect(
                    "application/x-ndjson", b'{"response":"one","done":false}\n'
                )
                return
            if body["keep_alive"] == 0:
                self.fixture.unloads += 1
                self.fixture.loaded = []
                self.reply(200, {"done": True, "done_reason": "unload"})
            else:
                self.fixture.loads += 1
                self.fixture.loaded = [
                    {
                        "name": "fixture/model",
                        "digest": "0123456789abcdef" * 4,
                        "expires_at": "2099-01-01T00:00:00Z",
                        "context_length": 512,
                        "size_vram": 8388608,
                    }
                ]
                self.reply(200, {"done": True, "done_reason": "load"})
        else:
            self.reply(400, {"error": "unexpected fixture operation"})


class ProviderProbeTests(unittest.TestCase):
    def setUp(self):
        self.server = ProviderServer()
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.server.server_address[1])

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def run_probe(self, provider="lmstudio", extra_args=(), deadline=15):
        extras = (
            ["--expected-digest", "0123456789abcdef" * 4, "--local-only-provider"]
            if provider == "ollama"
            else []
        )
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(Path(__file__).with_name("provider_probe.py")),
                "--provider",
                provider,
                "--url",
                self.url,
                "--model",
                "fixture/model",
                "--execute",
                "--exclusive-test-window",
                *extras,
                *extra_args,
            ],
            capture_output=True,
            text=True,
            timeout=deadline,
        )

    def status(self, path="/test/status"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(self.url + path, timeout=3) as response:
            return json.load(response)

    def test_ollama_stream_is_closed_before_completion_and_owned_model_is_released(
        self,
    ):
        result = self.run_probe("ollama", extra_args=("--cancel-stream",))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["releaseState"], "confirmed")
        cancellation = report["cancellation"]
        self.assertTrue(cancellation["clientDisconnected"])
        self.assertEqual(cancellation["providerStopped"], "not-observed")
        disconnected_at = datetime.fromisoformat(cancellation["clientDisconnectedAt"])
        release_at = datetime.fromisoformat(cancellation["releaseRequestedAt"])
        self.assertGreaterEqual((release_at - disconnected_at).total_seconds(), 1.9)
        self.assertEqual(self.status("/test/stream-status"), {"disconnected": True})
        self.assertEqual(self.status(), {"loads": 1, "unloads": 1, "loaded": []})

    def test_lmstudio_stream_targets_owned_instance_and_is_closed_before_release(self):
        result = self.run_probe(extra_args=("--cancel-stream",))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["releaseState"], "confirmed")
        self.assertTrue(report["cancellation"]["clientDisconnected"])
        self.assertEqual(report["cancellation"]["providerStopped"], "not-observed")
        self.assertEqual(self.status("/test/stream-status"), {"disconnected": True})
        self.assertEqual(self.status(), {"loads": 1, "unloads": 1, "loaded": []})

    def test_observation_deadline_leaves_time_to_release_owned_instance(self):
        self.server.stall_stream = True
        result = self.run_probe(
            extra_args=("--cancel-stream", "--timeout-seconds", "2")
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertIn("observation deadline", report["error"])
        self.assertEqual(report["ownedHandle"], "owned-fixture")
        self.assertEqual(report["releaseState"], "confirmed")
        self.assertEqual(self.status(), {"loads": 1, "unloads": 1, "loaded": []})

    def test_refused_release_blocks_requested_replacement(self):
        self.server.refuse_release = True
        result = self.run_probe(
            extra_args=("--replacement-model", "fixture/replacement")
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["releaseState"], "unconfirmed")
        self.assertEqual(report["replacement"]["releaseState"], "not-loaded")
        self.assertEqual(
            self.status(),
            {"loads": 1, "unloads": 1, "loaded": [{"id": "owned-fixture"}]},
        )

    def test_confirmed_release_allows_requested_replacement(self):
        result = self.run_probe(
            extra_args=("--replacement-model", "fixture/replacement")
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["releaseState"], "confirmed")
        self.assertEqual(report["replacement"]["releaseState"], "confirmed")
        self.assertEqual(self.status(), {"loads": 2, "unloads": 2, "loaded": []})

    def test_operator_can_load_and_confirm_release_of_lmstudio_instance(self):
        result = self.run_probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(
            report["status"], "api-observation-passed-native-qualification-pending"
        )
        self.assertEqual(self.status(), {"loads": 1, "unloads": 1, "loaded": []})

    def test_operator_preloads_inspects_and_releases_local_ollama_model(self):
        result = self.run_probe("ollama")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(
            report["status"], "api-observation-passed-native-qualification-pending"
        )
        self.assertEqual(report["observedDigest"], "0123456789abcdef" * 4)
        self.assertEqual(self.status(), {"loads": 1, "unloads": 1, "loaded": []})

    def test_overall_deadline_bounds_a_slow_trickling_response(self):
        self.server.slow_inventory = True
        result = self.run_probe(extra_args=("--timeout-seconds", "0.15"), deadline=2)
        self.assertEqual(result.returncode, 1)
        self.assertIn("deadline", json.loads(result.stdout)["error"])
        self.assertEqual(self.status()["loads"], 0)

    def test_unapplied_lmstudio_context_is_reported_after_owned_release(self):
        self.server.actual_context = 2048
        result = self.run_probe()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["effectiveContextTokens"], 2048)
        self.assertEqual(report["releaseState"], "confirmed")
        self.assertEqual(self.status()["loaded"], [])

    def test_ollama_report_includes_observed_retention_not_only_the_request(self):
        result = self.run_probe("ollama")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        retention = json.loads(result.stdout)["retentionObserved"]
        self.assertEqual(retention["expiresAt"], "2099-01-01T00:00:00Z")
        self.assertEqual(retention["contextLength"], 512)
        self.assertEqual(retention["providerReportedVramBytes"], 8388608)

    def test_invalid_provider_inventory_fails_before_mutation_with_a_structured_result(
        self,
    ):
        self.server.malformed_inventory = True
        for provider in ["lmstudio", "ollama"]:
            with self.subTest(provider=provider):
                result = self.run_probe(provider)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(json.loads(result.stdout)["status"], "FAIL")
                self.assertEqual(self.status()["loads"], 0)

    def test_missing_lmstudio_residency_blocks_load(self):
        self.server.omit_lmstudio_instances = True
        result = self.run_probe()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("invalid shape", json.loads(result.stdout)["error"])
        self.assertEqual(self.status(), {"loads": 0, "unloads": 0, "loaded": []})

    def test_missing_lmstudio_residency_cannot_confirm_release(self):
        self.server.omit_lmstudio_instances_after_unload = True
        result = self.run_probe(
            extra_args=("--replacement-model", "fixture/replacement")
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["releaseState"], "unconfirmed")
        self.assertEqual(report["replacement"]["releaseState"], "not-loaded")
        self.assertEqual(self.status(), {"loads": 1, "unloads": 1, "loaded": []})

    def test_execution_and_exclusive_confirmation_are_required_before_mutation(self):
        for flag in ("--execute", "--exclusive-test-window"):
            with self.subTest(present=flag):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        str(Path(__file__).with_name("provider_probe.py")),
                        "--provider",
                        "lmstudio",
                        "--url",
                        self.url,
                        "--model",
                        "fixture/model",
                        flag,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(
                    "requires --execute and --exclusive-test-window", result.stderr
                )
                self.assertEqual(
                    self.status(), {"loads": 0, "unloads": 0, "loaded": []}
                )

    def test_unapproved_ollama_digest_is_rejected_without_loading(self):
        self.server.installed_digest = "unapproved-digest"
        result = self.run_probe("ollama")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.status()["loads"], 0)

    def test_ollama_preserves_a_preexisting_resident_model(self):
        self.server.loaded = [{"name": "foreign/model", "digest": "foreign-digest"}]
        result = self.run_probe("ollama")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(
            self.status(),
            {
                "loads": 0,
                "unloads": 0,
                "loaded": [{"name": "foreign/model", "digest": "foreign-digest"}],
            },
        )

    def test_malformed_origin_returns_a_redacted_failure_report(self):
        origin = "http://[invalid-origin"
        result = self.run_probe(extra_args=("--url", origin))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertIn("explicit loopback origin", report["error"])
        self.assertNotIn(origin, result.stdout + result.stderr)
        self.assertEqual(self.status(), {"loads": 0, "unloads": 0, "loaded": []})

    def test_group_readable_credentials_are_rejected_before_provider_access(self):
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "token"
            token.write_text("fixture-credential-not-a-secret")
            token.chmod(0o640)
            result = self.run_probe(extra_args=("--token-file", str(token)))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.status()["loads"], 0)

    def test_preexisting_allocation_is_never_loaded_or_unloaded_by_the_probe(self):
        self.server.loaded = [{"id": "preexisting"}]
        result = self.run_probe()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(
            self.status(), {"loads": 0, "unloads": 0, "loaded": [{"id": "preexisting"}]}
        )

    def test_stalled_inventory_blocks_requested_replacement_after_unload_ack(self):
        self.server.release_delay = -1
        self.server.stall_inventory_after_unload = True
        result = self.run_probe(
            extra_args=(
                "--timeout-seconds",
                "2",
                "--replacement-model",
                "fixture/replacement",
            ),
            deadline=5,
        )
        self.assertTrue(self.server.release_inventory_requested.is_set())
        self.assertEqual(
            self.status(),
            {"loads": 1, "unloads": 1, "loaded": [{"id": "owned-fixture"}]},
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertIn("observation deadline", report["error"])
        self.assertEqual(report["releaseState"], "unconfirmed")
        self.assertEqual(report["replacement"]["releaseState"], "not-loaded")

    def test_cancellation_and_replacement_require_separate_runs(self):
        result = self.run_probe(
            extra_args=("--cancel-stream", "--replacement-model", "fixture/replacement")
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("separate", result.stderr)
        self.assertEqual(self.status(), {"loads": 0, "unloads": 0, "loaded": []})

    def test_nonregular_credential_reference_is_rejected_without_blocking(self):
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "token-pipe"
            os.mkfifo(token, 0o600)
            result = self.run_probe(extra_args=("--token-file", str(token)), deadline=2)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.status()["loads"], 0)

    def test_unexpected_model_identity_never_authorizes_unload(self):
        self.server.wrong_model_after_load = True
        result = self.run_probe()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.status()["unloads"], 0)
        self.assertEqual(json.loads(result.stdout)["releaseState"], "unconfirmed")

    def test_redirect_cannot_silently_substitute_a_provider_route(self):
        self.server.redirect_inventory = True
        result = self.run_probe()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(self.url + "/test/redirect-count", timeout=3) as response:
            self.assertEqual(json.load(response), {"count": 0})
        self.assertEqual(self.status()["loads"], 0)

    def test_operator_uses_private_token_file_without_reporting_the_token(self):
        self.server.auth_token = "fixture-credential-not-a-secret"
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "token"
            token.write_text(self.server.auth_token)
            token.chmod(0o600)
            result = self.run_probe(extra_args=("--token-file", str(token)))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(self.server.auth_token, result.stdout + result.stderr)

    def test_disconnect_during_unload_preserves_recovery_without_retry(self):
        self.server.disconnect_on_unload = True
        result = self.run_probe(
            extra_args=("--replacement-model", "fixture/replacement")
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["ownedHandle"], "owned-fixture")
        self.assertEqual(report["releaseState"], "unconfirmed")
        self.assertEqual(report["replacement"]["releaseState"], "not-loaded")
        self.assertEqual(
            self.status(),
            {"loads": 1, "unloads": 1, "loaded": [{"id": "owned-fixture"}]},
        )

    def test_refused_release_fails_with_recoverable_owned_handle(self):
        self.server.refuse_release = True
        result = self.run_probe()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["releaseState"], "unconfirmed")
        self.assertEqual(report["ownedHandle"], "owned-fixture")
        self.assertEqual(self.status()["loaded"], [{"id": "owned-fixture"}])

    def test_operator_waits_for_inventory_release_not_just_unload_ack(self):
        self.server.release_delay = 2
        result = self.run_probe()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.status()["loaded"], [])


if __name__ == "__main__":
    unittest.main()
