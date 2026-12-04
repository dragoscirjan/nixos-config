"""Exercise the llamactl management wire contract through RuntimeGuard."""

import json
import unittest
from collections.abc import Callable
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from lifecycle_fixture import make_server
from test_runtime_guard import certified_catalog

from owner.llamactl_driver import (
    LlamactlBinding,
    LlamactlForegroundDriver,
    options_digest,
)
from owner.managed import ManagedForegroundAdapter, OwnedServer
from owner.profiles import LAUNCHER_VERSION, OwnerError, Profile
from owner.runtime import RuntimeGuard


class LauncherDouble:
    def __init__(self, cleanup: ExitStack, root: Path) -> None:
        self.cleanup = cleanup
        self.backend = cleanup.enter_context(make_server(root, "fixture-target", 0))
        (root / "fixture-target.ready").touch()
        self.options = {
            "backend_type": "custom",
            "backend_options": {
                "name": "fixture-backend",
                "host": "127.0.0.1",
                "port": self.backend.server_port,
            },
            "on_demand_start": False,
            "auto_restart": False,
            "idle_timeout": 0,
            "docker_enabled": False,
        }
        self.version = LAUNCHER_VERSION
        self.admission_granted = True
        self.drift_after_intent = False
        self.observations_before_drift: int | None = None
        self.status = "stopped"
        self.intent: tuple[str, str] | None = None
        self.owned: OwnedServer | None = None
        self.actions: list[str] = []
        self.received: list[tuple[str, str]] = []
        self.wire_start: Callable[[str], None] | None = None
        self.wire_stop: Callable[[], None] | None = None
        self.drop_start_reply = False
        self.drop_stop_reply = False
        self.serving = False

    def _serve(self, server: ThreadingHTTPServer) -> None:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.cleanup.callback(thread.join)
        self.cleanup.callback(server.shutdown)

    def management_env(self) -> dict[str, str]:
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def _reply(self, status: int, data: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _details(self) -> None:
                self._reply(
                    200,
                    json.dumps(
                        {
                            "id": 17,
                            "name": "managed-fixture",
                            "status": fixture.status,
                            "options": fixture.options,
                        }
                    ).encode(),
                )

            def do_GET(self):
                fixture.received.append(("GET", self.path))
                if self.headers.get("Authorization") != "Bearer fixture-key":
                    self._reply(401, b"")
                elif self.path == "/api/v1/version":
                    self._reply(200, f"Version: {fixture.version}\n".encode())
                elif self.path == "/api/v1/instances/managed-fixture":
                    self._details()
                else:
                    self._reply(404, b"")

            def do_PUT(self):
                fixture.received.append(("PUT", self.path))
                if self.headers.get("Authorization") != "Bearer fixture-key":
                    self._reply(401, b"")
                    return
                if self.path != "/api/v1/instances/managed-fixture":
                    self._reply(404, b"")
                    return
                fixture.options = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                fixture.actions.append("configure")
                self._details()

            def do_POST(self):
                fixture.received.append(("POST", self.path))
                if self.headers.get("Authorization") != "Bearer fixture-key":
                    self._reply(401, b"")
                elif self.path == "/api/v1/instances/managed-fixture/start" and (
                    fixture.intent or fixture.wire_start
                ):
                    fixture.actions.append("start")
                    if fixture.wire_start:
                        try:
                            fixture.wire_start(
                                fixture.options["backend_options"]["args"][-1]
                            )
                        except (OwnerError, OSError):
                            self._reply(500, b"")
                            return
                    else:
                        assert fixture.intent is not None
                        profile, operation = fixture.intent
                        fixture.owned = OwnedServer(
                            profile, operation, operation, fixture.backend.server_port
                        )
                    if not fixture.serving:
                        fixture._serve(fixture.backend)
                        fixture.serving = True
                    fixture.status = "running"
                    if fixture.drop_start_reply:
                        self.close_connection = True
                        return
                    self._details()
                elif self.path == "/api/v1/instances/managed-fixture/stop":
                    fixture.actions.append("stop")
                    if fixture.wire_stop:
                        fixture.wire_stop()
                    fixture.status = "stopped"  # Simulate the recorded orphan scenario.
                    if fixture.drop_stop_reply:
                        self.close_connection = True
                        return
                    self._details()
                else:
                    self._reply(400, b"")

        server = self.cleanup.enter_context(
            ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        )
        self._serve(server)
        return {
            "LOCAL_LLM_LLAMACTL_PORT": str(server.server_port),
            "LOCAL_LLM_LLAMACTL_MANAGEMENT_KEY": "fixture-key",
        }

    def management_endpoint_owned(
        self, port: int, deadline: float, operation_id: str | None = None
    ) -> bool:
        return True  # Explicit OS-boundary double, not production admission.

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        return self.admission_granted and self.owned is None

    def record_intent(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        self.intent = (profile.pin, operation_id)
        if self.drift_after_intent:
            self.options["command_override"] = "unexpected-command"

    def record_management_intent(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        pass  # This legacy wire double does not enable operation fencing.

    def record_management_reply(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        pass

    def observe(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        if self.observations_before_drift is not None:
            self.observations_before_drift -= 1
            if self.observations_before_drift == 0:
                self.options["command_override"] = "unexpected-command"
        return self.owned if self.intent == (profile.pin, operation_id) else None

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return (
            self.intent == (profile.pin, operation_id)
            and self.owned is None
            and handle in (None, operation_id)
        )


class LlamactlDriverTests(unittest.TestCase):
    def test_failed_instance_requires_admission_evidence_before_start(self):
        catalog, pin, _ = certified_catalog()
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = LauncherDouble(cleanup, root)
            launcher.status = "failed"
            launcher.admission_granted = False
            binding = LlamactlBinding(
                "managed-fixture", options_digest(launcher.options)
            )
            driver = LlamactlForegroundDriver(
                launcher.management_env(), {pin: binding}, launcher
            )
            adapter = ManagedForegroundAdapter(driver, {pin: "fixture-target"})
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            with self.assertRaises(OwnerError) as denied:
                guard.start(pin)
            self.assertEqual(denied.exception.code, "admission_denied")
            self.assertEqual(launcher.actions, [])

            launcher.admission_granted = True
            self.assertEqual(guard.start(pin).profile_pin, pin)
            self.assertEqual(launcher.actions, ["start"])

    def test_options_changed_after_intent_do_not_reach_the_start_route(self):
        catalog, pin, _ = certified_catalog()
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = LauncherDouble(cleanup, root)
            binding = LlamactlBinding(
                "managed-fixture", options_digest(launcher.options)
            )
            launcher.drift_after_intent = True
            driver = LlamactlForegroundDriver(
                launcher.management_env(), {pin: binding}, launcher
            )
            adapter = ManagedForegroundAdapter(driver, {pin: "fixture-target"})
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            with self.assertRaises(OwnerError) as denied:
                guard.start(pin)
            self.assertEqual(denied.exception.code, "backend_failure")
            self.assertEqual(launcher.actions, [])

    def test_options_changed_during_stop_verification_do_not_reach_the_stop_route(self):
        catalog, pin, _ = certified_catalog()
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = LauncherDouble(cleanup, root)
            binding = LlamactlBinding(
                "managed-fixture", options_digest(launcher.options)
            )
            driver = LlamactlForegroundDriver(
                launcher.management_env(), {pin: binding}, launcher
            )
            adapter = ManagedForegroundAdapter(driver, {pin: "fixture-target"})
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            guard.start(pin)
            launcher.observations_before_drift = 2
            with self.assertRaises(OwnerError) as denied:
                guard.stop(pin)
            self.assertEqual(denied.exception.code, "backend_failure")
            self.assertEqual(launcher.actions, ["start"])

    def test_failed_instance_keeps_reservation_until_release_is_confirmed(self):
        catalog, pin, _ = certified_catalog()
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = LauncherDouble(cleanup, root)
            binding = LlamactlBinding(
                "managed-fixture", options_digest(launcher.options)
            )
            driver = LlamactlForegroundDriver(
                launcher.management_env(), {pin: binding}, launcher
            )
            adapter = ManagedForegroundAdapter(driver, {pin: "fixture-target"})
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            guard.start(pin)
            launcher.status = "failed"
            with self.assertRaises(OwnerError) as pending:
                guard.startup()
            self.assertEqual(pending.exception.code, "resource_conflict")
            with self.assertRaises(OwnerError) as denied:
                guard.start(pin)
            self.assertEqual(denied.exception.code, "resource_conflict")

            launcher.backend.shutdown()
            launcher.owned = None
            self.assertIsNone(guard.startup())
            self.assertEqual(launcher.actions, ["start"])

    def test_management_stop_does_not_clear_a_still_owned_allocation(self):
        catalog, pin, _ = certified_catalog()
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = LauncherDouble(cleanup, root)
            binding = LlamactlBinding(
                "managed-fixture", options_digest(launcher.options)
            )
            driver = LlamactlForegroundDriver(
                launcher.management_env(), {pin: binding}, launcher
            )
            adapter = ManagedForegroundAdapter(driver, {pin: "fixture-target"})
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            self.assertEqual(guard.start(pin).profile_pin, pin)
            with self.assertRaises(OwnerError) as stop:
                guard.stop(pin)
            self.assertEqual(stop.exception.code, "resource_conflict")
            with self.assertRaises(OwnerError) as recover:
                guard.startup()
            self.assertEqual(recover.exception.code, "resource_conflict")
            self.assertEqual(launcher.actions, ["start", "stop"])

            launcher.backend.shutdown()
            launcher.owned = None
            self.assertIsNone(guard.startup())
