"""Attached inference conformance through RuntimeGuard; no provider lifecycle writes."""

import unittest
from contextlib import ExitStack
from pathlib import Path
from dataclasses import replace
from tempfile import TemporaryDirectory

from test_managed_inference import (
    ChatServer,
    DONE,
    FIRST,
    LAST,
    REQUEST,
    replaced_endpoint_at_connect,
)
from test_process_evidence import HostDouble
from test_runtime_guard import certified_catalog

from owner.attached import (
    AttachedHTTPAdapter,
    AttachedProcessBinding,
    DarwinAttachedEvidence,
)
from owner.inference import LlamaCppChat
from owner.process_probe import ProcessIdentity
from owner.profiles import OwnerError
from owner.runtime import RuntimeGuard


class AttachedInferenceTests(unittest.TestCase):
    def setup_guard(
        self,
        cleanup,
        root,
        *,
        authenticated=False,
        admission=True,
        generation=True,
        autoload=False,
    ):
        catalog, pin, _ = certified_catalog("attached-provider")
        backend = ChatServer(cleanup)
        if authenticated:
            backend.key = "fixture-inference-key"
        host = HostDouble()
        host.process = ProcessIdentity(400, 400, 501, 400000, "/fixture/llama-server")
        host.arguments = (
            "/fixture/llama-server",
            "--host",
            "127.0.0.1",
            "--port",
            str(backend.server.server_port),
        )
        host.group_live = host.listening = True
        binding = AttachedProcessBinding(
            pin,
            host.process,
            host.arguments,
            "a" * 64,
            backend.server.server_port,
            host.boot_session(),
        )

        def reopen():
            adapter = AttachedHTTPAdapter(
                pin,
                LlamaCppChat(binding.port, "fixture-target", bearer_token=backend.key),
                DarwinAttachedEvidence(binding, host=host),
                host_admission=lambda profile, deadline: admission,
                generation_admission=lambda profile, deadline: generation,
            )
            return RuntimeGuard(
                root,
                catalog,
                {("fixture-provider", "fixture-resource"): adapter},
                autoload_inference=autoload,
            )

        return reopen, backend, host, pin

    def test_attach_generate_and_detach_preserve_external_service(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, host, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            allocation = guard.start(pin)
            self.assertEqual(list(reopen().generate(pin, REQUEST)), [FIRST, LAST, DONE])
            guard.stop(pin)
            self.assertIsNone(reopen().startup())
            self.assertTrue(host.group_live)
            assert host.process is not None
            self.assertEqual(host.process.pid, 400)
            self.assertEqual(
                [path for path, _ in backend.posts],
                ["/v1/chat/completions/input_tokens", "/v1/chat/completions"],
            )
            self.assertEqual(reopen().start(pin), allocation)

    def test_replaced_attached_listener_receives_no_credentials_or_request(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, host, pin = self.setup_guard(
                cleanup, Path(temporary), authenticated=True
            )
            guard = reopen()
            guard.start(pin)
            before = list(backend.seen)
            with replaced_endpoint_at_connect(
                backend.server.server_port, lambda: setattr(host, "listening", False)
            ) as replacement_observed:
                with self.assertRaises(OwnerError):
                    list(guard.generate(pin, REQUEST))
            self.assertTrue(replacement_observed.is_set())
            self.assertEqual(backend.seen, before)
            guard.stop(pin)
            self.assertTrue(host.group_live)

    def test_authenticated_attach_and_inference_preserve_external_service(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, _, host, pin = self.setup_guard(
                cleanup, Path(temporary), authenticated=True
            )
            guard = reopen()
            guard.start(pin)
            self.assertEqual(list(guard.generate(pin, REQUEST)), [FIRST, LAST, DONE])
            guard.stop(pin)
            self.assertTrue(host.group_live)

    def test_stale_identity_or_busy_external_work_never_grants_admission(self):
        for fault in (
            "birth",
            "argv",
            "digest",
            "listener",
            "busy",
            "headroom",
            "boot",
        ):
            with (
                self.subTest(fault=fault),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, backend, host, pin = self.setup_guard(
                    cleanup, Path(temporary), admission=fault != "headroom"
                )
                assert host.process is not None
                if fault == "birth":
                    host.process = replace(host.process, birth_us=999999)
                elif fault == "argv":
                    host.arguments = (
                        "/fixture/llama-server",
                        "--model",
                        "/fixture/unrelated.gguf",
                    )
                elif fault == "digest":
                    host.digest = "b" * 64
                elif fault == "listener":
                    host.listening = False
                elif fault == "busy":
                    backend.busy = True
                elif fault == "boot":
                    host.boot = "22222222-2222-2222-2222-222222222222"
                with self.assertRaises(OwnerError) as denied:
                    reopen().start(pin)
                self.assertEqual(denied.exception.code, "admission_denied")
                self.assertEqual(backend.posts, [])
                self.assertTrue(host.group_live)

    def test_identity_change_after_attach_cannot_retarget_inference_or_stop(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, host, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            assert host.process is not None
            host.process = replace(host.process, birth_us=999999)
            with self.assertRaises(OwnerError):
                list(reopen().generate(pin, REQUEST))
            guard.stop(
                pin
            )  # Detach the reservation only; never stop the replacement process.
            self.assertTrue(host.group_live)
            self.assertEqual(backend.posts, [])

    def test_unconfirmed_generation_cannot_detach_until_independent_absence(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, host, pin = self.setup_guard(cleanup, Path(temporary))
            backend.retain_work = True
            guard = reopen()
            guard.start(pin)
            stream = guard.generate(pin, REQUEST)
            self.assertEqual(next(stream), FIRST)
            stream.close()
            with self.assertRaises(OwnerError):
                reopen().stop(pin)
            self.assertTrue(host.group_live)
            backend.busy = False
            with self.assertRaises(OwnerError):
                reopen().reconcile()  # A fresh controller cannot infer receipt from a free slot.
            host.exit_group()  # External owner supplies independent service absence; adapter never does this.
            self.assertIsNone(reopen().startup())
            self.assertEqual(
                [path for path, _ in backend.posts],
                ["/v1/chat/completions/input_tokens", "/v1/chat/completions"],
            )

    def test_busy_attachment_reconciles_after_reboot_only_with_absence(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, host, pin = self.setup_guard(cleanup, Path(temporary))
            backend.retain_work = True
            guard = reopen()
            guard.start(pin)
            stream = guard.generate(pin, REQUEST)
            self.assertEqual(next(stream), FIRST)
            stream.close()
            before = list(backend.seen)
            host.exit_group()
            host.boot = "22222222-2222-2222-2222-222222222222"
            host.listening = True
            with self.assertRaises(OwnerError) as occupied:
                reopen().startup()
            self.assertEqual(occupied.exception.code, "resource_conflict")
            host.listening = False
            self.assertIsNone(reopen().startup())
            self.assertEqual(backend.seen, before)
            with self.assertRaises(OwnerError) as not_ready:
                list(reopen().generate(pin, REQUEST))
            self.assertEqual(not_ready.exception.code, "not_ready")

    def test_inference_autoload_only_attaches_an_existing_verified_endpoint(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, host, pin = self.setup_guard(
                cleanup, Path(temporary), autoload=True
            )
            self.assertEqual(list(reopen().generate(pin, REQUEST)), [FIRST, LAST, DONE])
            self.assertTrue(host.group_live)
            self.assertEqual(
                [path for path, _ in backend.posts],
                ["/v1/chat/completions/input_tokens", "/v1/chat/completions"],
            )

    def test_generation_pressure_does_not_evict_or_manage_external_model(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, host, pin = self.setup_guard(
                cleanup, Path(temporary), generation=False
            )
            guard = reopen()
            guard.start(pin)
            with self.assertRaises(OwnerError) as denied:
                list(guard.generate(pin, REQUEST))
            self.assertEqual(denied.exception.code, "admission_denied")
            self.assertTrue(host.group_live)
            self.assertEqual(backend.posts, [])


if __name__ == "__main__":
    unittest.main()
