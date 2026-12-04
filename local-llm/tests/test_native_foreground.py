"""Exercise the SDK worker launch and inference through RuntimeGuard."""

import json
import os
import struct
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path
from socket import socket
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from test_llamactl_driver import LauncherDouble
from test_process_evidence import HostDouble
from owner_fixture import catalog_fixture, seal

from owner.launcher import _DeadlineConnection
from owner.fenced_chat import FencedNativeChat
from owner.native_admission import DarwinMemoryAdmission, MemorySample
from owner.native_entrypoint import open_worker
from owner.native_runtime import PinnedTree, NativeRuntime, fingerprint_tree
from owner.native_service import native_adapter, native_instance_backend
from owner.process_evidence import (
    PinnedDispatcher,
    PinnedNativeWorker,
    launch_once,
    provision_evidence,
)
from owner.profiles import Catalog, OwnerError
from owner.runtime import GenerationRequest, RuntimeGuard


_REQUEST = GenerationRequest(b'{"messages":[{"role":"user","content":"fixture"}]}', 8)


class NativeHost(HostDouble):
    """OS observations only; never execute the fixture interpreter or native assets."""

    def __init__(self):
        super().__init__()
        self.free = 32 * 2**30
        self.pressure = False
        self.on_exec: Callable[[tuple[str, ...]], None] | None = None
        self.extra_image: Path | None = None

    def executable_digest(self, path, deadline):
        candidate = Path(path)
        return (
            sha256(candidate.read_bytes()).hexdigest()
            if candidate.is_file()
            else super().executable_digest(path, deadline)
        )

    def root_device(self, path):
        return path.stat().st_dev

    def os_build(self):
        return "24A123"

    def system_image(self, path):
        return False

    def loaded_images(self):
        assert self.arguments is not None
        return (Path(self.arguments[0]),) + (
            (self.extra_image,) if self.extra_image is not None else ()
        )

    def memory_sample(self, deadline):
        return MemorySample(64 * 2**30, self.free, not self.pressure)

    def exec_native(self, argv):
        self.exec(argv)
        self.listening = False
        assert self.on_exec is not None
        self.on_exec(argv)


class SDKDouble:
    def __init__(self):
        self.events = []
        self.fail_count = False
        self.fail_stream = False
        self.stream_closed = Event()
        self.barrier = Event()
        self.allow_barrier = Event()
        self.allow_barrier.set()
        self.stream_id = object()
        self.tokenizer = SimpleNamespace(
            chat_template="fixture-template",
            _chat_template=None,
            apply_chat_template=self.count,
        )
        self.modules = {
            "mlx.core": SimpleNamespace(
                metal=SimpleNamespace(is_available=lambda: True),
                gpu="gpu",
                default_device=lambda: "gpu",
                synchronize=self.synchronize,
            ),
            "mlx_lm.utils": SimpleNamespace(
                load=lambda *args, **kwargs: (object(), self.tokenizer)
            ),
            "mlx_lm.generate": SimpleNamespace(
                stream_generate=self.stream, generation_stream=self.stream_id
            ),
        }

    def count(self, *args, **kwargs):
        self.events.append("count")
        if self.fail_count:
            raise OwnerError(
                "invalid_request", "private fixture diagnostic", retryable=True
            )
        return [11, 12, 13]

    def stream(self, model, tokenizer, tokens, **kwargs):
        self.events.append(("stream", tokens))
        try:
            yield SimpleNamespace(
                text="native", generation_tokens=1, finish_reason=None
            )
            if self.fail_stream:
                raise OwnerError(
                    "backend_failure", "private fixture diagnostic", retryable=True
                )
            yield SimpleNamespace(text="", generation_tokens=1, finish_reason="stop")
        finally:
            self.stream_closed.set()

    def synchronize(self, stream=None):
        if stream is self.stream_id:
            self.barrier.set()
            if not self.allow_barrier.wait(6):
                raise TimeoutError
            self.events.append("barrier")


def _macho(dependency: str | None = None, *, kind: int = 2) -> bytes:
    # Minimal thin ARM64 weightless image, optionally with one LC_LOAD_DYLIB.
    command = b""
    if dependency is not None:
        text = dependency.encode() + b"\0"
        text += b"\0" * (-len(text) % 8)
        command = struct.pack("<6I", 0xC, 24 + len(text), 24, 0, 0, 0) + text
    return (
        struct.pack(
            "<8I", 0xFEEDFACF, 0x0100000C, 0, kind, bool(command), len(command), 0, 0
        )
        + command
    )


class ForegroundFixture:
    def __init__(
        self,
        cleanup,
        root,
        *,
        dependency=None,
        additional_capability=None,
        startup_ms=5_000,
    ):
        cleanup.enter_context(
            patch.dict(os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
        )
        self.host = NativeHost()
        self.sdk = SDKDouble()
        self.template = sha256(b"fixture-template").hexdigest()
        raw = catalog_fixture()
        profile, provider = raw["profiles"][0], raw["providers"][0]
        provider["kind"] = "mlx-lm"
        profile["limits"].update(
            startup_ms=startup_ms,
            request_ms=5_000,
            release_ms=3_000,
            memory_bytes=4 * 2**30,
        )
        profile["format"]["template"] = "sha256:" + self.template
        profile["qualification"] = {
            "tier": "certified",
            "evidence_ref": "fixture-evidence",
        }
        capabilities = ["text_chat", "streaming", "cancellation"]
        if additional_capability is not None:
            capabilities.append(additional_capability)
        for name in capabilities:
            profile["capabilities"][name] = {
                "state": "supported",
                "condition_ref": None,
                "evidence_ref": "fixture-evidence",
            }
        self.pin = seal(profile, provider)
        raw["aliases"] = {}
        self.catalog = Catalog(raw)
        self.launcher = launcher = LauncherDouble(cleanup, root)
        self.environment = launcher.management_env()
        self.root = root
        self.evidence = root / "evidence"
        self.evidence.mkdir(mode=0o700)
        self.worker = None
        self._worker_lock = Lock()
        self._stopping = Event()
        self.booted = Event()
        self.bootstrap_error = None
        self.cleanup = cleanup

        python, sdk, worker, model = (
            root / part for part in ("python", "sdk", "worker", "model")
        )
        interpreter = python / "bin/python3.11"
        interpreter.parent.mkdir(parents=True)
        interpreter.write_bytes(_macho(dependency))
        interpreter.chmod(0o755)
        (python / "lib/python3.11/lib-dynload").mkdir(parents=True)
        (python / "lib/python3.11/encodings").mkdir()
        (python / "lib/python3.11/encodings/__init__.py").touch()
        for path in (
            sdk / "mlx_lm/generate.py",
            sdk / "mlx/core.so",
            worker / "owner/native_entrypoint.py",
            model / "config.json",
            model / "weights.safetensors",
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_macho(kind=8) if path.suffix == ".so" else b"{}")

        def tree(path):
            return PinnedTree(
                str(path.resolve()),
                fingerprint_tree(path, monotonic() + 5, host=self.host),
            )

        key_directory = root / "secret"
        key_directory.mkdir(mode=0o700)
        key = key_directory / "inference.key"
        key.touch(mode=0o600)
        key.write_text("fixture-inference-key\n")
        reservation = cleanup.enter_context(socket())
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        bind = socket.bind

        def bind_at_handoff(listener, address):
            if address == ("127.0.0.1", port):
                reservation.close()
            return bind(listener, address)

        cleanup.enter_context(patch.object(socket, "bind", bind_at_handoff))
        context, output, request_ms = self.catalog.resolve(self.pin).generation_limits()
        runtime = NativeRuntime(
            "reference/mlx-lm",
            "3.11.9",
            "24A123",
            tree(python),
            tree(sdk),
            tree(worker),
            sha256(interpreter.read_bytes()).hexdigest(),
        )
        self.definition = PinnedNativeWorker(
            self.pin,
            runtime,
            tree(model),
            "fixture-target",
            str(key.resolve()),
            self.template,
            None,
            port,
            context,
            output,
            request_ms,
            str(self.evidence.resolve()),
            PinnedDispatcher(
                "/fixture/llamactl",
                "a" * 64,
                ("/fixture/llamactl",),
                int(self.environment["LOCAL_LLM_LLAMACTL_PORT"]),
            ),
        )
        provision_evidence(self.evidence.resolve(), self.definition, host=self.host)
        launcher.options["backend_options"] = native_instance_backend(self.definition)
        self.options = json.loads(json.dumps(launcher.options))
        launcher.wire_start = lambda operation: launch_once(
            self.evidence.resolve(),
            operation,
            port,
            host=self.host,
            runtime_host=self.host,
        )
        launcher.wire_stop = self.stop_worker
        self.host.on_exec = self.boot_worker
        cleanup.callback(self.stop_worker)

    def boot_worker(self, argv):
        booted, stopping = Event(), Event()

        def boot():
            try:
                assert self.host.process is not None
                with open_worker(
                    self.evidence.resolve(),
                    argv[-1],
                    int(argv[-3]),
                    argv[-5],
                    pid=self.host.process.pid,
                    host=self.host,
                    runtime_host=self.host,
                    module_loader=self.sdk.modules.__getitem__,
                ) as worker:
                    with self._worker_lock:
                        if stopping.is_set():
                            return
                        self.worker = worker
                        self.host.listening = True
                        booted.set()
                    worker.serve_forever(poll_interval=0.01)
            except Exception as error:
                with self._worker_lock:
                    if not stopping.is_set():
                        self.bootstrap_error = error
                        self.host.exit_group()
            finally:
                booted.set()

        with self._worker_lock:
            self.booted, self._stopping = booted, stopping
            self.thread = Thread(target=boot, daemon=True)
            self.thread.start()
        # The real exec does not wait on a worker; the thread crosses the durable lock
        # after exec and the next dispatcher health poll announces readiness.

    def stop_worker(self):
        self.sdk.allow_barrier.set()
        with self._worker_lock:
            self._stopping.set()
            worker = self.worker
            self.worker = None
            thread = self.thread if worker is not None else None
            self.host.exit_group()
        # A booting worker cannot publish after stop, even if its SDK is blocked.
        if worker is not None and thread is not None:
            worker.shutdown()
            thread.join(3)
            if thread.is_alive():
                raise TimeoutError("Fixture worker did not exit.")

    def guard(self):
        adapter = native_adapter(
            self.definition,
            "managed-fixture",
            self.options,
            self.environment,
            DarwinMemoryAdmission(2 * 2**30, 2 * 2**30, sample=self.host.memory_sample),
            host=self.host,
            runtime_host=self.host,
        )
        return RuntimeGuard(
            self.root, self.catalog, {("fixture-provider", "fixture-resource"): adapter}
        )


class NativeForegroundTests(unittest.TestCase):
    def test_exact_native_worker_ready_count_stream_barrier_release_and_reopen(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            opened = fixture.guard().start(fixture.pin)
            self.assertTrue(opened.handle)
            with closing(
                _DeadlineConnection(fixture.definition.port, monotonic() + 3)
            ) as connection:
                connection.request("GET", "/owner/live")
                with connection.getresponse() as response:
                    self.assertEqual((response.status, response.read()), (204, b""))
                connection.request("GET", "/v1/models")
                with connection.getresponse() as response:
                    self.assertEqual(response.status, 401)
            frames = list(fixture.guard().generate(fixture.pin, _REQUEST))
            self.assertIn(b'"content":"native"', frames[0])
            self.assertEqual(frames[-1], b"data: [DONE]\n\n")
            self.assertEqual(
                fixture.sdk.events,
                ["count", "count", ("stream", [11, 12, 13]), "barrier"],
            )
            fixture.guard().stop(fixture.pin)
            self.assertIsNone(fixture.guard().startup())
            self.assertEqual(fixture.launcher.actions, ["configure", "start", "stop"])
            self.assertFalse(fixture.host.group_live)
            self.assertNotIn(
                "fixture-inference-key",
                (fixture.evidence / "launches.json").read_text(),
            )

    def test_readiness_waits_for_model_load_and_refuses_other_capabilities(self):
        with (
            TemporaryDirectory() as temporary,
            ExitStack() as cleanup,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            entered, release = Event(), Event()
            load = fixture.sdk.modules["mlx_lm.utils"].load

            def wait_for_load(*args, **kwargs):
                entered.set()
                if not release.wait(2):
                    raise TimeoutError
                return load(*args, **kwargs)

            fixture.sdk.modules["mlx_lm.utils"].load = wait_for_load
            started = pool.submit(fixture.guard().start, fixture.pin)
            try:
                self.assertTrue(entered.wait(2))
                self.assertFalse(started.done())
                with socket() as client:
                    client.settimeout(1)
                    self.assertNotEqual(
                        client.connect_ex(("127.0.0.1", fixture.definition.port)), 0
                    )
            finally:
                release.set()
            self.assertTrue(started.result(3).handle)
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(
                cleanup, Path(temporary).resolve(), additional_capability="images"
            )
            with self.assertRaises(OwnerError) as denied:
                fixture.guard().start(fixture.pin)
            self.assertEqual(denied.exception.code, "unsupported_feature")
            self.assertEqual(fixture.launcher.actions, [])

    def test_explicit_stop_can_release_exact_owned_worker_stuck_before_readiness(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            entered, release = Event(), Event()
            load = fixture.sdk.modules["mlx_lm.utils"].load

            def wait_for_load(*args, **kwargs):
                entered.set()
                if not release.wait(3):
                    raise TimeoutError
                return load(*args, **kwargs)

            fixture.sdk.modules["mlx_lm.utils"].load = wait_for_load
            try:
                with (
                    patch(
                        "owner.managed.monotonic",
                        lambda: monotonic() + (10 if entered.is_set() else 0),
                    ),
                    self.assertRaises(OwnerError) as timeout,
                ):
                    fixture.guard().start(fixture.pin)
                self.assertEqual(timeout.exception.code, "deadline_exceeded")
                self.assertTrue(entered.is_set())
                self.assertTrue(fixture.host.group_live)
                self.assertFalse(fixture.host.listening)
                fixture.guard().stop(fixture.pin)
                self.assertIsNone(fixture.guard().startup())
                self.assertEqual(
                    fixture.launcher.actions, ["configure", "start", "stop"]
                )
            finally:
                release.set()
                fixture.thread.join(3)

    def test_native_structured_errors_keep_exact_retryability_without_diagnostics(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            fixture.guard().start(fixture.pin)
            fixture.sdk.fail_count = True
            with self.assertRaises(OwnerError) as count:
                list(fixture.guard().generate(fixture.pin, _REQUEST))
            self.assertEqual(
                (count.exception.code, count.exception.retryable),
                ("invalid_request", True),
            )
            self.assertNotIn("private fixture diagnostic", str(count.exception))
            fixture.sdk.fail_count = False
            fixture.sdk.fail_stream = True
            with self.assertRaises(OwnerError) as stream:
                list(fixture.guard().generate(fixture.pin, _REQUEST))
            self.assertEqual(
                (stream.exception.code, stream.exception.retryable),
                ("backend_failure", True),
            )
            self.assertNotIn("private fixture diagnostic", str(stream.exception))
            with self.assertRaises(OwnerError) as retained:
                fixture.guard().startup()
            self.assertEqual(retained.exception.code, "resource_conflict")

    def test_unapproved_dynamic_image_prevents_readiness_after_sdk_load(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            load = fixture.sdk.modules["mlx_lm.utils"].load

            def load_with_outside_image(*args, **kwargs):
                fixture.host.extra_image = fixture.root / "foreign.dylib"
                return load(*args, **kwargs)

            fixture.sdk.modules["mlx_lm.utils"].load = load_with_outside_image
            # The dispatcher doubles an accepted POST, not an authenticated
            # model-ready reply. It may still say running after a worker exits.
            with self.assertRaises(OwnerError) as failed:
                fixture.guard().start(fixture.pin)
            self.assertEqual(failed.exception.code, "deadline_exceeded")
            self.assertTrue(fixture.booted.is_set())
            self.assertIsNone(fixture.worker)
            self.assertEqual(fixture.launcher.actions, ["configure", "start"])

    def test_full_lease_ledger_recovers_only_after_verified_owned_restart(self):
        with (
            TemporaryDirectory() as temporary,
            ExitStack() as cleanup,
            patch("owner.native_bridge._LEASE_LIMIT", 1),
        ):
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            guard = fixture.guard()
            original = guard.start(fixture.pin)
            self.assertEqual(
                list(guard.generate(fixture.pin, _REQUEST))[-1], b"data: [DONE]\n\n"
            )

            reopened = fixture.guard()
            self.assertEqual(reopened.startup(), original)
            with self.assertRaises(OwnerError) as denied:
                list(reopened.generate(fixture.pin, _REQUEST))
            self.assertEqual(denied.exception.code, "admission_denied")
            reopened.stop(fixture.pin)
            self.assertIsNone(fixture.guard().startup())

            fresh = fixture.guard()
            replacement = fresh.start(fixture.pin)
            self.assertNotEqual(replacement.handle, original.handle)
            self.assertEqual(
                list(fresh.generate(fixture.pin, _REQUEST))[-1], b"data: [DONE]\n\n"
            )
            fresh.stop(fixture.pin)
            self.assertEqual(
                fixture.launcher.actions, ["configure", "start", "stop"] * 2
            )

    def test_unapproved_image_while_idle_invalidates_recovered_readiness(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            fixture.guard().start(fixture.pin)
            fixture.host.extra_image = fixture.root / "foreign.dylib"
            with self.assertRaises(OwnerError) as failed:
                fixture.guard().startup()
            self.assertEqual(failed.exception.code, "resource_conflict")
            self.assertTrue(fixture.host.group_live)
            self.assertEqual(fixture.sdk.events, [])
            fixture.guard().stop(fixture.pin)
            self.assertIsNone(fixture.guard().startup())

    def test_mlx_lm_rejects_an_unpinned_effective_renderer(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(
                cleanup, Path(temporary).resolve(), startup_ms=1000
            )
            # The pinned SDK can expose the approved Jinja text while routing
            # actual rendering through an override on its tokenizer wrapper.
            fixture.sdk.tokenizer._chat_template = lambda *_a, **_kw: (
                "alternate fixture"
            )
            with self.assertRaises(OwnerError) as failed:
                fixture.guard().start(fixture.pin)
            self.assertEqual(failed.exception.code, "deadline_exceeded")
            self.assertTrue(fixture.booted.is_set())
            self.assertIsNone(fixture.worker)
            self.assertEqual(fixture.sdk.events, [])

    def test_pressure_blocks_cold_start_and_warm_count_without_releasing_model(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            fixture.host.pressure = True
            with self.assertRaises(OwnerError) as cold:
                fixture.guard().start(fixture.pin)
            self.assertEqual(cold.exception.code, "admission_denied")
            self.assertEqual(fixture.launcher.actions, [])
            fixture.host.pressure = False
            loaded = fixture.guard().start(fixture.pin)
            fixture.host.free = (
                7 * 2**30
            )  # 2 GiB floor + 4 GiB full profile + 2 GiB margin required.
            with self.assertRaises(OwnerError) as warm:
                list(fixture.guard().generate(fixture.pin, _REQUEST))
            self.assertEqual(warm.exception.code, "admission_denied")
            self.assertEqual(fixture.sdk.events, [])
            self.assertEqual(fixture.guard().startup(), loaded)
            self.assertTrue(fixture.host.group_live)
            fixture.host.free = 32 * 2**30
            original_count = fixture.sdk.count

            def exhaust_during_count(*args, **kwargs):
                fixture.host.free = 7 * 2**30
                return original_count(*args, **kwargs)

            fixture.sdk.modules[
                "mlx_lm.utils"
            ].load = None  # The warm engine is never reloaded.
            fixture.sdk.tokenizer.apply_chat_template = exhaust_during_count
            with self.assertRaises(OwnerError) as after_count:
                list(fixture.guard().generate(fixture.pin, _REQUEST))
            self.assertEqual(after_count.exception.code, "admission_denied")
            self.assertEqual(fixture.sdk.events, ["count"])
            fixture.guard().stop(
                fixture.pin
            )  # pressure is not a reason to block release.
            self.assertIsNone(fixture.guard().startup())

    def test_cancel_acknowledgement_does_not_authorize_stop_until_barrier(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            opened = fixture.guard().start(fixture.pin)
            fixture.sdk.allow_barrier.clear()
            with closing(fixture.guard().generate(fixture.pin, _REQUEST)) as stream:
                self.assertIn(b'"content":"native"', next(stream))
                self.assertTrue(fixture.sdk.barrier.wait(2))
            self.assertTrue(fixture.sdk.stream_closed.is_set())
            with self.assertRaises(OwnerError) as denied:
                fixture.guard().stop(fixture.pin)
            self.assertEqual(denied.exception.code, "resource_conflict")
            self.assertTrue(fixture.host.group_live)
            self.assertEqual(fixture.launcher.actions, ["configure", "start"])
            fixture.sdk.allow_barrier.set()
            deadline = monotonic() + 2
            while True:
                try:
                    self.assertEqual(fixture.guard().startup(), opened)
                    break
                except OwnerError as error:
                    if error.code != "resource_conflict" or monotonic() >= deadline:
                        raise
                    sleep(0.01)
            fixture.guard().stop(fixture.pin)
            self.assertIsNone(fixture.guard().startup())

    def test_cancel_is_acknowledged_while_the_sdk_iterator_is_still_open(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            waiting, resume, acknowledged = Event(), Event(), Event()
            original_request = FencedNativeChat._json

            def stream(*_args, **_kwargs):
                try:
                    yield SimpleNamespace(
                        text="native", generation_tokens=1, finish_reason=None
                    )
                    waiting.set()
                    if not resume.wait(3):
                        raise TimeoutError
                    yield SimpleNamespace(
                        text="", generation_tokens=1, finish_reason="stop"
                    )
                finally:
                    fixture.sdk.stream_closed.set()

            def request(chat, method, path, *args, **kwargs):
                reply = original_request(chat, method, path, *args, **kwargs)
                if (method, path) == ("POST", "/owner/cancel"):
                    acknowledged.set()
                return reply

            fixture.sdk.modules["mlx_lm.generate"].stream_generate = stream
            allocated = fixture.guard().start(fixture.pin)
            with patch.object(FencedNativeChat, "_json", request):
                try:
                    with closing(
                        fixture.guard().generate(fixture.pin, _REQUEST)
                    ) as reply:
                        self.assertIn(b'"content":"native"', next(reply))
                        self.assertTrue(waiting.wait(2))
                    self.assertTrue(acknowledged.is_set())
                    self.assertFalse(fixture.sdk.stream_closed.is_set())
                    with self.assertRaises(OwnerError) as pending:
                        fixture.guard().startup()
                    self.assertEqual(pending.exception.code, "resource_conflict")
                finally:
                    resume.set()
            self.assertTrue(fixture.sdk.stream_closed.wait(2))
            self.assertTrue(fixture.sdk.barrier.wait(2))
            deadline = monotonic() + 2
            while True:
                try:
                    self.assertEqual(fixture.guard().startup(), allocated)
                    break
                except OwnerError as error:
                    if error.code != "resource_conflict" or monotonic() >= deadline:
                        raise
                    sleep(0.01)

    def test_missing_or_changed_runtime_members_block_start_before_dispatch(self):
        for tree, relative, change in (
            ("python", "lib/python3.11/encodings/__init__.py", "missing"),
            ("sdk", "mlx_lm/generate.py", "changed"),
            ("worker", "owner/unreviewed.py", "added"),
        ):
            with (
                self.subTest(tree=tree),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
                path = Path(getattr(fixture.definition.runtime, tree).path) / relative
                if change == "missing":
                    path.unlink()
                else:
                    path.write_bytes(b"not approved")
                with self.assertRaises(OwnerError) as denied:
                    fixture.guard().start(fixture.pin)
                self.assertEqual(denied.exception.code, "admission_denied")
                self.assertEqual(fixture.launcher.actions, [])

    def test_model_drift_is_refused_before_any_native_loader_runs(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            (Path(fixture.definition.model.path) / "weights.safetensors").write_bytes(
                b"not approved"
            )
            loaded = Event()
            fixture.sdk.modules["mlx_lm.utils"].load = lambda *args, **kwargs: (
                loaded.set()
            )
            with (
                patch(
                    "owner.managed.monotonic",
                    lambda: monotonic() + (10 if fixture.booted.is_set() else 0),
                ),
                self.assertRaises(OwnerError) as failed,
            ):
                fixture.guard().start(fixture.pin)
            self.assertEqual(failed.exception.code, "deadline_exceeded")
            self.assertTrue(fixture.booted.is_set())
            self.assertFalse(loaded.is_set())
            self.assertIsNone(fixture.guard().startup())

    def test_matching_inventory_cannot_approve_unknown_dylib_resolution(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(
                cleanup,
                Path(temporary).resolve(),
                dependency="@rpath/lib-not-present.dylib",
            )
            with self.assertRaises(OwnerError) as denied:
                fixture.guard().start(fixture.pin)
            self.assertEqual(denied.exception.code, "admission_denied")
            self.assertEqual(fixture.launcher.actions, [])

    def test_lost_stop_reply_requires_independent_dispatcher_and_group_absence(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            fixture.guard().start(fixture.pin)
            fixture.launcher.drop_stop_reply = True
            with self.assertRaises(OwnerError):
                fixture.guard().stop(fixture.pin)
            with self.assertRaises(OwnerError) as retained:
                fixture.guard().startup()
            self.assertEqual(retained.exception.code, "resource_conflict")
            self.assertEqual(fixture.launcher.actions, ["configure", "start", "stop"])
            self.assertFalse(fixture.host.group_live)
            fixture.host.dispatcher_live = False
            requests = list(fixture.launcher.received)
            self.assertIsNone(fixture.guard().startup())
            self.assertEqual(fixture.launcher.received, requests)

    def test_lost_start_reply_retains_capacity_and_late_sdk_launch_is_fenced(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            fixture = ForegroundFixture(cleanup, Path(temporary).resolve())
            fixture.launcher.wire_start = lambda operation: None
            fixture.launcher.drop_start_reply = True
            with self.assertRaises(OwnerError):
                fixture.guard().start(fixture.pin)
            operation = fixture.launcher.options["backend_options"]["args"][-1]
            with self.assertRaises(OwnerError) as retained:
                fixture.guard().startup()
            self.assertEqual(retained.exception.code, "resource_conflict")
            with self.assertRaises(OwnerError):
                launch_once(
                    fixture.evidence,
                    operation,
                    fixture.definition.port,
                    host=fixture.host,
                    runtime_host=fixture.host,
                )
            self.assertFalse(fixture.host.group_live)
            self.assertFalse(fixture.booted.is_set())
            fixture.host.dispatcher_live = False
            self.assertIsNone(fixture.guard().startup())
            self.assertEqual(fixture.launcher.actions, ["configure", "start"])
