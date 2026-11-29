"""Provider qualification contract tests over real loopback HTTP, without models."""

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


class ProviderHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if (
            self.server.auth_token
            and self.headers.get("Authorization") != "Bearer " + self.server.auth_token
        ):
            self.reply(401, {"error": "credential required"})
            return
        if self.path == "/api/v1/models" and self.server.slow_inventory:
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
            and self.server.malformed_inventory
        ):
            self.reply(200, {"models": [None]})
            return
        if self.path == "/api/v1/models":
            if self.server.redirect_inventory:
                self.send_response(302)
                self.send_header("Location", "/redirect-target")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            loaded = list(self.server.loaded)
            if self.server.pending_release:
                self.server.pending_release -= 1
                if self.server.pending_release == 0:
                    self.server.loaded = []
            if self.server.wrong_model_after_load and loaded:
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
                    {"models": [{"key": "fixture/model", "loaded_instances": loaded}]},
                )
        elif self.path == "/redirect-target":
            self.server.redirect_hits += 1
            self.reply(
                200, {"models": [{"key": "fixture/model", "loaded_instances": []}]}
            )
        elif self.path == "/test/redirect-count":
            self.reply(200, {"count": self.server.redirect_hits})
        elif self.path == "/api/tags":
            self.reply(
                200,
                {
                    "models": [
                        {
                            "name": "fixture/model",
                            "digest": self.server.installed_digest,
                        }
                    ]
                },
            )
        elif self.path == "/api/ps":
            self.reply(200, {"models": list(self.server.loaded)})
        elif self.path == "/api/version":
            self.reply(200, {"version": "fixture-version-not-native"})
        elif self.path == "/test/status":
            self.reply(
                200,
                {
                    "loads": self.server.loads,
                    "unloads": self.server.unloads,
                    "loaded": self.server.loaded,
                },
            )
        else:
            self.reply(404, {"error": "unknown fixture route"})

    def do_POST(self):
        if (
            self.server.auth_token
            and self.headers.get("Authorization") != "Bearer " + self.server.auth_token
        ):
            self.reply(401, {"error": "credential required"})
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/v1/models/load" and body["model"] == "fixture/model":
            self.server.loads += 1
            self.server.loaded = [{"id": "owned-fixture"}]
            self.reply(
                200,
                {
                    "instance_id": "owned-fixture",
                    "status": "loaded",
                    "load_config": {"context_length": self.server.actual_context},
                },
            )
        elif (
            self.path == "/api/v1/models/unload"
            and body["instance_id"] == "owned-fixture"
        ):
            self.server.unloads += 1
            if self.server.refuse_release:
                self.reply(503, {"error": "simulated unload failure"})
                return
            self.server.pending_release = self.server.release_delay
            if not self.server.pending_release:
                self.server.loaded = []
            self.reply(200, {"instance_id": "owned-fixture"})
        elif self.path == "/api/generate" and body["model"] == "fixture/model":
            if body["keep_alive"] == 0:
                self.server.unloads += 1
                self.server.loaded = []
                self.reply(200, {"done": True, "done_reason": "unload"})
            else:
                self.server.loads += 1
                self.server.loaded = [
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
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ProviderHandler)
        self.server.loaded = []
        self.server.loads = self.server.unloads = 0
        self.server.release_delay = self.server.pending_release = 0
        self.server.refuse_release = False
        self.server.auth_token = None
        self.server.redirect_inventory = False
        self.server.redirect_hits = 0
        self.server.wrong_model_after_load = False
        self.server.installed_digest = "0123456789abcdef" * 4
        self.server.malformed_inventory = False
        self.server.actual_context = 512
        self.server.slow_inventory = False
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

    def status(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(self.url + "/test/status", timeout=3) as response:
            return json.load(response)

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

    def test_execution_and_exclusive_confirmation_are_required_before_mutation(self):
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
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.status()["loads"], 0)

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

    def test_release_deadline_does_not_turn_a_stale_allocation_into_success(self):
        self.server.release_delay = -1
        result = self.run_probe(extra_args=("--timeout-seconds", "0.15"), deadline=3)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["releaseState"], "unconfirmed")
        self.assertEqual(self.status()["loaded"], [{"id": "owned-fixture"}])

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
