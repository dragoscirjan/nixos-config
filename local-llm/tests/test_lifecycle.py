"""Deterministic fixture/isolation tests; never start llamactl or load models."""

import http.client
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from lifecycle_fixture import FixtureState, make_server
from lifecycle_probe import ProbeFailure, Sandbox, child_environment, configuration


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.server = make_server(self.directory, "test", 0)
        self.worker = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        self.worker.start()

    def tearDown(self):
        self.server.state.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
        self.temporary.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_address[1], timeout=3
        )
        try:
            data = None if body is None else json.dumps(body)
            connection.request(method, path, data, {"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_listening_is_not_model_readiness(self):
        self.assertEqual(self.request("GET", "/health")[0], 503)
        self.server.state.ready_path.touch()
        self.assertEqual(self.request("GET", "/health"), (200, {"status": "ok"}))

    def test_no_inference_before_ready(self):
        status, _body = self.request("POST", "/v1/chat/completions", {"model": "test"})
        self.assertEqual(status, 503)
        self.assertEqual(self.server.state.snapshot()["requests"], 0)

    def test_reply_exposes_fixture_model_without_claiming_real_inference(self):
        self.server.state.ready_path.touch()
        status, body = self.request("POST", "/v1/chat/completions", {"model": "test"})
        self.assertEqual(status, 200)
        self.assertEqual(body["model"], "test")
        self.assertEqual(body["choices"][0]["message"]["content"], "FIXTURE")
        self.assertEqual(self.server.state.snapshot()["active"], 0)

    def test_unsupported_protocol_is_explicit(self):
        status, body = self.request("POST", "/v1/messages", {"model": "test"})
        self.assertEqual(status, 501)
        self.assertEqual(body["error"]["type"], "unsupported_fixture_protocol")

    def test_public_state_does_not_expose_cleanup_capability(self):
        status, body = self.request("GET", "/fixture/state")
        self.assertEqual(status, 200)
        self.assertNotIn("control_token", body)
        self.assertIn("control_token", self.server.state.snapshot(private=True))
        self.assertEqual(os.stat(self.server.state.path).st_mode & 0o777, 0o600)

    def test_wrong_cleanup_capability_cannot_stop_fixture(self):
        self.assertEqual(
            self.request("POST", "/fixture/shutdown", {"control_token": "wrong"})[0],
            403,
        )
        self.assertFalse(self.server.state.stop.is_set())

    def test_oversized_body_rejected(self):
        self.assertEqual(
            self.request("POST", "/v1/chat/completions", {"text": "x" * 16385})[0], 413
        )

    def test_malformed_json_rejected(self):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_address[1], timeout=3
        )
        try:
            connection.request(
                "POST",
                "/v1/chat/completions",
                "{",
                {"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            self.assertEqual(response.status, 400)
            response.read()
        finally:
            connection.close()

    def test_model_name_cannot_escape_state_directory(self):
        with self.assertRaises(ValueError):
            FixtureState(self.directory, "../other", 10000)


class RepresentationTests(unittest.TestCase):
    def sandbox(self):
        sandbox = Sandbox.__new__(Sandbox)
        sandbox.key = "fixture-only"
        sandbox.port = 12345
        sandbox.root = Path("/sandbox")
        sandbox.secrets = [sandbox.key]
        sandbox.opener = MagicMock()
        response = sandbox.opener.open.return_value
        response.__enter__.return_value = response
        response.status = 200
        response.read.return_value = (
            b"Version: v0.23.1\nCommit: unknown\nBuild Time: unknown\n"
        )
        return sandbox

    def test_native_version_endpoint_is_plain_text(self):
        sandbox = self.sandbox()
        version = sandbox.api("GET", "/api/v1/version", expect_json=False)
        self.assertTrue(version.startswith("Version: v0.23.1\n"))

    def test_json_endpoints_still_reject_plain_text(self):
        with self.assertRaises(ProbeFailure):
            self.sandbox().api("GET", "/api/v1/instances")

    def test_native_error_details_are_useful_and_redacted(self):
        sandbox = self.sandbox()
        response = sandbox.opener.open.return_value
        response.status = 500
        response.read.return_value = (
            b'{"error":"start_failed","details":"fixture-only"}'
        )
        with self.assertRaises(ProbeFailure) as error:
            sandbox.api("POST", "/api/v1/instances/alpha/start")
        self.assertIn("<redacted>", str(error.exception))
        self.assertNotIn("fixture-only", str(error.exception))


class CleanupTests(unittest.TestCase):
    def test_confirmed_cleanup_removes_private_sandbox(self):
        sandbox = Sandbox(Path("/unused-do-not-execute"))
        root = sandbox.root
        sandbox.close()
        self.assertFalse(root.exists())

    def test_uncertain_release_preserves_private_recovery_records(self):
        sandbox = Sandbox(Path("/unused-do-not-execute"))
        try:
            sandbox.cleanup_errors.append(
                "simulated uncertainty; no process was started"
            )
            sandbox.close()
            self.assertTrue(sandbox.root.is_dir())
            self.assertTrue(sandbox.config_path.is_file())
            self.assertEqual(sandbox.root.stat().st_mode & 0o777, 0o700)
        finally:
            shutil.rmtree(sandbox.root, ignore_errors=True)


class IsolationTests(unittest.TestCase):
    def test_credentials_and_external_overrides_not_inherited(self):
        with patch.dict(
            os.environ,
            {
                "LLAMACTL_HOST": "0.0.0.0",
                "OPENAI_API_KEY": "fixture-only",
                "PYTHONPATH": "/untrusted",
            },
        ):
            env = child_environment(Path("/sandbox"), Path("/sandbox/config.yaml"))
        self.assertNotIn("LLAMACTL_HOST", env)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env["HOME"], "/sandbox")

    def test_configuration_is_local_private_and_weightless(self):
        config = configuration(Path("/sandbox"), 12345, (22000, 22007), "fixture-only")
        self.assertEqual(config["server"]["host"], "127.0.0.1")
        self.assertTrue(config["auth"]["require_inference_auth"])
        self.assertTrue(config["auth"]["require_management_auth"])
        self.assertFalse(config["instances"]["default_auto_restart"])
        self.assertEqual(config["instances"]["max_running_instances"], 1)
        self.assertEqual(config["instances"]["default_idle_timeout"], 1)
        self.assertEqual(config["database"]["path"], "/sandbox/data/llamactl.db")
        self.assertIn("{port}", config["backends"]["custom"]["fixture"]["args"])


if __name__ == "__main__":
    unittest.main()
