"""Check managed-server readiness through the admission guard without model weights."""

import unittest
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from lifecycle_fixture import make_server
from test_runtime_guard import ControlledProvider, certified_catalog

from owner.launcher import verify_managed_server_model
from owner.profiles import OwnerError, Profile
from owner.runtime import Allocation, GenerationRequest, RuntimeGuard


class ManagedFixture(ControlledProvider):
    def __init__(self, port: int, expected_model_id: str) -> None:
        super().__init__()
        self.port = port
        self.expected_model_id = expected_model_id
        self.finish.set()

    def start(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        verify_managed_server_model(
            port=self.port, expected_model_id=self.expected_model_id, deadline=deadline
        )
        return super().start(profile, operation_id, cancelled, deadline)


class ManagedReadinessTests(unittest.TestCase):
    def test_only_the_expected_healthy_model_is_admitted_for_inference(self):
        catalog, pin, _ = certified_catalog()
        request = GenerationRequest(b"fixture", max_output_tokens=1)
        for model in ("wrong-model", "fixture-target"):
            with self.subTest(model=model), TemporaryDirectory() as temporary:
                root = Path(temporary)
                with make_server(root, model, 0) as backend:
                    (root / f"{model}.ready").touch()
                    thread = Thread(target=backend.serve_forever, daemon=True)
                    thread.start()
                    try:
                        adapter = ManagedFixture(backend.server_port, "fixture-target")
                        guard = RuntimeGuard(
                            root,
                            catalog,
                            {("fixture-provider", "fixture-resource"): adapter},
                        )
                        if model == "wrong-model":
                            with self.assertRaises(OwnerError) as start:
                                guard.start(pin)
                            self.assertEqual(start.exception.code, "backend_failure")
                            with self.assertRaises(OwnerError) as generation:
                                list(guard.generate(pin, request))
                            self.assertEqual(
                                generation.exception.code, "resource_conflict"
                            )
                        else:
                            self.assertEqual(guard.start(pin).profile_pin, pin)
                            self.assertEqual(
                                list(guard.generate(pin, request)), [b"one"]
                            )
                    finally:
                        backend.shutdown()
                        thread.join()
