"""Guard-level conformance for the native-state shim; SDK and OS boundaries only."""

import asyncio
import http.client
import json
import os
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, redirect_stderr
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread, current_thread
from types import SimpleNamespace
from unittest.mock import patch

from test_managed_inference import ForegroundDouble, REQUEST
from test_runtime_guard import certified_catalog

from owner.fenced_chat import FencedNativeChat
from owner.managed import ManagedForegroundAdapter
from owner.native_bridge import (
    NativeBridge,
    NativeChunk,
    NativeEngine,
    NativePrompt,
    _WireSocket,
)
from owner.native_mlx import MLXLMEngine, MLXVLMEngine
from owner.native_omlx import OMLXEngine
from owner.native_vendor import LMStudioMLXLMEngine, LMStudioMLXVLMEngine
from owner.runtime import Allocation, RuntimeGuard
from owner.profiles import OwnerError


@contextmanager
def held_generation_body(*, lose_cancel=False):
    """Lose a send while the network retains an old, incompletely sent request."""
    original = socket.socket.sendall
    held = {}

    def send(sock, data, flags=0):
        wire = bytes(data)
        if lose_cancel and wire.startswith(b"POST /owner/cancel HTTP/1.1\r\n"):
            raise OSError("Fixture withheld cancellation.")
        if wire.startswith(b"POST /v1/chat/completions HTTP/1.1\r\n"):
            held["source"] = sock.getsockname()
        elif held.get("source") == sock.getsockname() and "body" not in held:
            duplicate = socket.socket(fileno=os.dup(sock.fileno()))
            duplicate.settimeout(2)
            held["socket"] = duplicate
            held["body"] = wire
            raise OSError("Fixture withheld transmission.")
        return original(sock, data, flags)

    try:
        with patch.object(socket.socket, "sendall", send):
            yield held
    finally:
        if "socket" in held:
            held["socket"].close()


class NativeEngineDouble:
    """Numerical SDK boundary. No native package, tokenizer or weights are loaded."""

    ready = True

    def __init__(self):
        self.sync_calls = 0
        self.inputs = []
        self.uncertain_barrier = False
        self.prepare_error: str | None = None
        self.prompt_tokens = 3

    def prepare(self, payload):
        if self.prepare_error is not None:
            raise RuntimeError(self.prepare_error)
        self.inputs.append(payload)
        return NativePrompt(self.prompt_tokens, tuple(range(self.prompt_tokens)))

    def stream(self, prompt, maximum):
        yield NativeChunk("Hello", 1)
        yield NativeChunk("", 1, "stop")

    def synchronize(self):
        self.sync_calls += 1
        if self.uncertain_barrier:
            raise RuntimeError("Fixture native work cannot be established idle.")


class DeferredSDK:
    """SDK process-start fixture: no first-party behavior is mocked."""

    def __init__(self):
        self.engine: NativeEngine | None = None

    @property
    def ready(self):
        return self.engine is not None and self.engine.ready

    def bound(self):
        if self.engine is None:
            raise RuntimeError("Fixture SDK not loaded.")
        return self.engine

    def prepare(self, payload):
        return self.bound().prepare(payload)

    def stream(self, prompt, maximum):
        yield from self.bound().stream(prompt, maximum)

    def synchronize(self):
        self.bound().synchronize()


class NativeBridgeTests(unittest.TestCase):
    def setup_guard(self, cleanup, root, engine_override=None, on_launch=None):
        catalog, pin, _ = certified_catalog()
        engine = (
            engine_override if engine_override is not None else NativeEngineDouble()
        )
        bridge = NativeBridge(
            "fixture-native-allocation",
            "fixture-target",
            "fixture-native-key",
            engine,
            context_tokens=128,
            output_tokens=16,
        )
        server = cleanup.enter_context(bridge.server(0))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        cleanup.callback(thread.join)
        cleanup.callback(server.shutdown)

        class Launcher(ForegroundDouble):
            def launch(self, profile, operation_id, deadline):
                super().launch(profile, operation_id, deadline)
                self.server = replace(self.server, handle="fixture-native-allocation")
                if on_launch is not None:
                    on_launch()

        launcher = Launcher(server.server_port)

        def reopen():
            adapter = ManagedForegroundAdapter(
                launcher,
                {pin: "fixture-target"},
                inference={
                    pin: FencedNativeChat(
                        server.server_port,
                        "fixture-target",
                        bearer_token="fixture-native-key",
                    )
                },
                generation_admission=lambda profile, owned, deadline: True,
            )
            return RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

        return reopen, engine, bridge, launcher, pin

    def test_native_state_bridge_streams_after_exact_count_and_worker_barrier(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, engine, _, launcher, pin = self.setup_guard(
                cleanup, Path(temporary)
            )
            guard = reopen()
            guard.start(pin)
            frames = list(guard.generate(pin, REQUEST))
            self.assertEqual(frames[-1], b"data: [DONE]\n\n")
            rows = [json.loads(frame[6:].strip()) for frame in frames[:-1]]
            self.assertEqual(rows[0]["choices"][0]["delta"], {"content": "Hello"})
            self.assertEqual(rows[-1]["choices"][0]["finish_reason"], "stop")
            self.assertEqual(engine.sync_calls, 1)
            self.assertEqual(
                [body["model"] for body in engine.inputs],
                ["fixture-target", "fixture-target"],
            )
            self.assertEqual(
                reopen().startup(), Allocation(pin, "fixture-native-allocation")
            )
            guard.stop(pin)
            self.assertIsNone(launcher.server)

    def test_cancel_fences_a_delayed_request_before_native_dispatch(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, engine, _, _, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            with held_generation_body() as held:
                with self.assertRaises(OwnerError) as failed:
                    list(guard.generate(pin, REQUEST))
                self.assertEqual(failed.exception.code, "backend_failure")
                self.assertEqual(len(engine.inputs), 1)
                self.assertEqual(engine.sync_calls, 0)
                held["socket"].sendall(held["body"])
                with http.client.HTTPResponse(held["socket"]) as response:
                    response.begin()
                    self.assertEqual(response.status, 409)
                self.assertEqual(len(engine.inputs), 1)
            self.assertEqual(
                list(reopen().generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
            )
            self.assertEqual(engine.sync_calls, 1)

    def test_full_native_ledger_is_denied_before_the_guard_records_a_generation(self):
        with (
            TemporaryDirectory() as temporary,
            ExitStack() as cleanup,
            patch("owner.native_bridge._LEASE_LIMIT", 2, create=True),
        ):
            reopen, engine, _, launcher, pin = self.setup_guard(
                cleanup, Path(temporary)
            )
            guard = reopen()
            allocation = guard.start(pin)
            for _ in range(2):
                self.assertEqual(
                    list(guard.generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
                )
            with self.assertRaises(OwnerError) as denied:
                list(guard.generate(pin, REQUEST))
            self.assertEqual(denied.exception.code, "admission_denied")
            self.assertEqual(engine.sync_calls, 2)
            self.assertEqual(reopen().startup(), allocation)
            reopen().stop(pin)
            self.assertIsNone(launcher.server)

    def test_explicit_stop_reconstructs_authority_before_fencing_unknown_work(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, engine, _, launcher, pin = self.setup_guard(
                cleanup, Path(temporary)
            )
            guard = reopen()
            guard.start(pin)
            with held_generation_body(lose_cancel=True):
                with self.assertRaises(OwnerError):
                    list(guard.generate(pin, REQUEST))
            self.assertEqual(len(engine.inputs), 1)
            reopen().stop(pin)
            self.assertIsNone(launcher.server)
            self.assertEqual(engine.sync_calls, 0)

    def test_expired_generation_does_not_prepare_again_or_block_readmission(self):
        for read_limit in (None, 8):
            with (
                self.subTest(read_limit=read_limit),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, engine, _, _, pin = self.setup_guard(cleanup, Path(temporary))
                guard = reopen()
                allocation = guard.start(pin)
                original_recv = _WireSocket.recv_into
                received: dict[_WireSocket, bytearray | None] = {}
                expired = []

                def recv(sock, buffer, nbytes=0, flags=0):
                    if read_limit is not None:
                        nbytes = min(nbytes or len(buffer), len(buffer), read_limit)
                    size = original_recv(sock, buffer, nbytes, flags)
                    pending = received.setdefault(sock, bytearray())
                    if pending is None or size == 0:
                        return size
                    pending.extend(memoryview(buffer)[:size])
                    headers, separator, body = pending.partition(b"\r\n\r\n")
                    if not separator:
                        return size
                    request, *fields = headers.split(b"\r\n")
                    if request != b"POST /v1/chat/completions HTTP/1.1":
                        received[sock] = None
                        return size
                    for field in fields:
                        name, _, value = field.partition(b":")
                        if name.lower() == b"content-length" and len(body) == int(
                            value
                        ):
                            received[sock] = None
                            sock.deadline = 0
                            expired.append(True)
                            break
                    return size

                with patch.object(_WireSocket, "recv_into", recv):
                    with self.assertRaises(OwnerError):
                        list(guard.generate(pin, REQUEST))
                self.assertEqual(expired, [True])
                self.assertEqual(
                    len(engine.inputs), 1
                )  # Only the preflight token count.
                self.assertEqual(reopen().startup(), allocation)
                self.assertEqual(
                    list(reopen().generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
                )

    def test_stream_write_failure_requires_cleanup_but_not_a_successful_reply(self):
        for wire_marker in (b"Content-Type: text/event-stream", b'"content":"Hello"'):
            with (
                self.subTest(wire_marker=wire_marker),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, engine, _, _, pin = self.setup_guard(cleanup, Path(temporary))
                guard = reopen()
                allocation = guard.start(pin)
                original = socket.socket.sendall
                failures = []

                def send(sock, data, flags=0):
                    if wire_marker in bytes(data):
                        failures.append(True)
                        raise OSError("Fixture refused stream write.")
                    return original(sock, data, flags)

                with patch.object(socket.socket, "sendall", send):
                    with self.assertRaises(OwnerError) as failed:
                        list(guard.generate(pin, REQUEST))
                self.assertEqual(failed.exception.code, "backend_failure")
                self.assertEqual(failures, [True])
                self.assertEqual(reopen().startup(), allocation)
                self.assertEqual(engine.sync_calls, 1)
                self.assertEqual(
                    list(reopen().generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
                )

    def test_uncertain_native_barrier_retains_allocation_without_replay_or_stop(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, engine, _, launcher, pin = self.setup_guard(
                cleanup, Path(temporary)
            )
            guard = reopen()
            guard.start(pin)
            engine.uncertain_barrier = True
            with self.assertRaises(OwnerError) as failed:
                list(guard.generate(pin, REQUEST))
            self.assertEqual(failed.exception.code, "backend_failure")
            self.assertEqual(engine.sync_calls, 1)
            self.assertEqual(len(engine.inputs), 2)
            with self.assertRaises(OwnerError) as blocked:
                list(reopen().generate(pin, REQUEST))
            self.assertEqual(blocked.exception.code, "resource_conflict")
            self.assertEqual(len(engine.inputs), 2)
            self.assertEqual(launcher.stops, [])

    def test_sdk_errors_stay_private_when_writing_the_error_reply_also_fails(self):
        for disconnect in (False, True):
            with (
                self.subTest(disconnect=disconnect),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, engine, _, _, pin = self.setup_guard(cleanup, Path(temporary))
                guard = reopen()
                guard.start(pin)
                engine.prepare_error = "fixture-sdk-private-data"
                original = socket.socket.sendall

                def send(sock, data, flags=0):
                    if disconnect and bytes(data).startswith(b"HTTP/1.0 503"):
                        raise OSError("Fixture refused error response.")
                    return original(sock, data, flags)

                stderr = StringIO()
                with (
                    redirect_stderr(stderr),
                    patch.object(socket.socket, "sendall", send),
                ):
                    with self.assertRaises(OwnerError) as failed:
                        list(guard.generate(pin, REQUEST))
                self.assertEqual(failed.exception.code, "backend_failure")
                self.assertNotIn("fixture-sdk-private-data", str(failed.exception))
                self.assertEqual(stderr.getvalue(), "")

    def test_mlx_lm_binding_uses_native_rendering_and_the_actual_generation_stream(
        self,
    ):
        self.check_lm_sdk_contract(False)

    def test_installed_lm_contract_omits_the_unsupported_stream_argument(self):
        self.check_lm_sdk_contract(True)

    def check_lm_sdk_contract(self, installed):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary).resolve()
            model = root / "fixture-model"
            model.mkdir()
            (model / "config.json").write_text('{"model_type":"fixture"}')
            imports, loads, templates, generations, synchronized, closed = (
                [],
                [],
                [],
                [],
                [],
                [],
            )
            tokenizer = SimpleNamespace(
                chat_template="fixture-template", _chat_template=None
            )

            def template(messages, *, tokenize, add_generation_prompt):
                templates.append((messages, tokenize, add_generation_prompt))
                return [11, 12, 13]

            tokenizer.apply_chat_template = template

            def load(path, *, tokenizer_config, lazy, trust_remote_code):
                loads.append((path, tokenizer_config, lazy, trust_remote_code))
                return "fixture-model-object", tokenizer

            def generate(model, tokenizer, prompt, *, max_tokens, draft_model, stream):
                generations.append((model, prompt, max_tokens, draft_model, stream))
                try:
                    yield SimpleNamespace(
                        text="Hello", generation_tokens=1, finish_reason=None
                    )
                    yield SimpleNamespace(
                        text="", generation_tokens=1, finish_reason="stop"
                    )
                finally:
                    closed.append(True)

            def installed_generate(
                model, tokenizer, prompt, *, max_tokens, draft_model
            ):
                yield from generate(
                    model,
                    tokenizer,
                    prompt,
                    max_tokens=max_tokens,
                    draft_model=draft_model,
                    stream=None,
                )

            modules = {
                "mlx.core": SimpleNamespace(
                    metal=SimpleNamespace(is_available=lambda: True),
                    gpu="fixture-gpu",
                    default_device=lambda: "fixture-gpu",
                    synchronize=lambda stream=None: synchronized.append(stream),
                ),
                "mlx_lm.utils": SimpleNamespace(load=load),
                "mlx_lm.generate": SimpleNamespace(
                    stream_generate=installed_generate if installed else generate,
                    generation_stream="fixture-generation-stream",
                ),
            }

            def module_loader(name):
                imports.append(name)
                return modules[name]

            with patch.dict(
                os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            ):
                engine_type = LMStudioMLXLMEngine if installed else MLXLMEngine
                engine = engine_type(
                    str(model),
                    "e37df881bcec5126ca8bbc26476fdd6360efb73bd0701b568654ef919a2b0d74",
                    runtime_verified=lambda: imports.append("runtime-verified") or True,
                    module_loader=module_loader,
                )
                owner = root / "owner"
                owner.mkdir(mode=0o700)
                reopen, _, _, _, pin = self.setup_guard(cleanup, owner, engine)
                guard = reopen()
                guard.start(pin)
                self.assertEqual(
                    list(guard.generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
                )
            self.assertEqual(
                imports,
                ["runtime-verified", "mlx.core", "mlx_lm.utils", "mlx_lm.generate"],
            )
            self.assertEqual(
                loads,
                [
                    (
                        str(model),
                        {"local_files_only": True, "trust_remote_code": False},
                        False,
                        False,
                    )
                ],
            )
            self.assertEqual(
                [row[1:] for row in templates], [(True, True), (True, True)]
            )
            self.assertEqual(
                generations,
                [
                    (
                        "fixture-model-object",
                        [11, 12, 13],
                        2,
                        None,
                        None if installed else "fixture-generation-stream",
                    )
                ],
            )
            self.assertEqual(synchronized, [None, "fixture-generation-stream"])
            self.assertEqual(closed, [True])

    def test_vlm_binding_preserves_native_prepared_inputs_without_plain_prompt_fallback(
        self,
    ):
        self.check_vlm_sdk_contract(False)

    def test_installed_vlm_contract_uses_native_inputs_without_the_missing_helper(self):
        for model_type in ("gemma3", "gemma3n", "gemma4", "gemma4_unified", "fixture"):
            with self.subTest(model_type=model_type):
                self.check_vlm_sdk_contract(True, model_type)

    def check_vlm_sdk_contract(self, installed, selected_model_type=None):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary).resolve()
            model_path = root / "fixture-vlm"
            model_path.mkdir()
            model_type = selected_model_type or "fixture"
            (model_path / "config.json").write_text(
                json.dumps({"model_type": model_type})
            )
            model = SimpleNamespace(config=SimpleNamespace(model_type=model_type))
            templates, inputs, generations, synchronized = [], [], [], []
            native_special_tokens = []
            identifiers = SimpleNamespace(shape=(1, 3))

            def apply(messages, *, tokenize, add_generation_prompt):
                templates.append((messages, tokenize, add_generation_prompt))
                return "fixture native processor prompt"

            processor = SimpleNamespace(
                chat_template="fixture-template", apply_chat_template=apply
            )

            def normalize(
                processor,
                config,
                messages,
                *,
                add_generation_prompt,
                return_messages,
                num_images,
                num_audios,
            ):
                return messages

            def prepare(
                actual_model, actual_processor, prompt, image, audio, video, kwargs
            ):
                inputs.append(
                    (
                        actual_model,
                        actual_processor,
                        prompt,
                        image,
                        audio,
                        video,
                        kwargs,
                    )
                )
                return identifiers, None, None, {"fixture_input": "native-input"}

            def installed_prepare(
                actual_processor,
                *,
                images,
                audio,
                videos,
                prompts,
                image_token_index,
                resize_shape,
                add_special_tokens,
            ):
                inputs.append(
                    (
                        actual_processor,
                        images,
                        audio,
                        videos,
                        prompts,
                        image_token_index,
                        resize_shape,
                    )
                )
                native_special_tokens.append(add_special_tokens)
                return {
                    "input_ids": identifiers,
                    "pixel_values": None,
                    "attention_mask": None,
                    "fixture_input": "native-input",
                }

            def generate(
                actual_model,
                actual_processor,
                prompt,
                *,
                image,
                audio,
                video,
                max_tokens,
                draft_model,
                input_ids,
                pixel_values,
                mask,
                fixture_input,
            ):
                generations.append(
                    (
                        actual_model,
                        actual_processor,
                        prompt,
                        image,
                        audio,
                        video,
                        max_tokens,
                        draft_model,
                        input_ids,
                        pixel_values,
                        mask,
                        fixture_input,
                    )
                )
                yield SimpleNamespace(
                    text="Hello", generation_tokens=1, finish_reason=None
                )
                yield SimpleNamespace(
                    text="", generation_tokens=1, finish_reason="stop"
                )

            modules = {
                "mlx.core": SimpleNamespace(
                    metal=SimpleNamespace(is_available=lambda: True),
                    gpu="fixture-gpu",
                    default_device=lambda: "fixture-gpu",
                    synchronize=lambda stream=None: synchronized.append(stream),
                ),
                "mlx_vlm.utils": SimpleNamespace(
                    load=lambda path, **kwargs: (model, processor)
                ),
                "mlx_vlm.prompt_utils": SimpleNamespace(apply_chat_template=normalize),
                "mlx_vlm.generate.dispatch": SimpleNamespace(
                    stream_generate=generate,
                    is_diffusion_model=lambda model, kwargs: False,
                    **(
                        {"prepare_inputs": installed_prepare}
                        if installed
                        else {"_prepare_generation_inputs": prepare}
                    ),
                ),
                "mlx_vlm.generate.common": SimpleNamespace(
                    generation_stream="fixture-vlm-stream"
                ),
            }
            with patch.dict(
                os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            ):
                engine_type = LMStudioMLXVLMEngine if installed else MLXVLMEngine
                engine = engine_type(
                    str(model_path),
                    "e37df881bcec5126ca8bbc26476fdd6360efb73bd0701b568654ef919a2b0d74",
                    template_target="processor",
                    runtime_verified=lambda: True,
                    module_loader=lambda name: modules[name],
                )
                owner = root / "owner"
                owner.mkdir(mode=0o700)
                reopen, _, _, _, pin = self.setup_guard(cleanup, owner, engine)
                guard = reopen()
                guard.start(pin)
                self.assertEqual(
                    list(guard.generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
                )
            self.assertEqual(
                [row[1:] for row in templates], [(False, True), (False, True)]
            )
            self.assertEqual(len(inputs), 2)
            self.assertEqual(
                generations,
                [
                    (
                        model,
                        processor,
                        "fixture native processor prompt",
                        None,
                        None,
                        None,
                        2,
                        None,
                        identifiers,
                        None,
                        None,
                        "native-input",
                    )
                ],
            )
            self.assertEqual(synchronized, [None, None, None, "fixture-vlm-stream"])
            if installed:
                expected_special = model_type == "fixture"
                self.assertEqual(
                    native_special_tokens, [expected_special, expected_special]
                )

    def test_cpu_only_or_cpu_default_runtime_is_refused_before_model_loading(self):
        for available, device in ((False, "fixture-gpu"), (True, "fixture-cpu")):
            with (
                self.subTest(available=available, device=device),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                root = Path(temporary).resolve()
                model = root / "fixture-model"
                model.mkdir()
                (model / "config.json").write_text('{"model_type":"fixture"}')
                owner = root / "owner"
                owner.mkdir(mode=0o700)
                loads = []
                tokenizer = SimpleNamespace(chat_template="fixture-template")
                modules = {
                    "mlx.core": SimpleNamespace(
                        metal=SimpleNamespace(is_available=lambda: available),
                        gpu="fixture-gpu",
                        default_device=lambda: device,
                        synchronize=lambda: None,
                    ),
                    "mlx_lm.utils": SimpleNamespace(
                        load=lambda *args, **kwargs: (
                            loads.append(True) or ("fixture-model", tokenizer)
                        )
                    ),
                    "mlx_lm.generate": SimpleNamespace(
                        generation_stream="fixture-stream"
                    ),
                }
                deferred = DeferredSDK()

                def load():
                    deferred.engine = MLXLMEngine(
                        str(model),
                        "e37df881bcec5126ca8bbc26476fdd6360efb73bd0701b568654ef919a2b0d74",
                        runtime_verified=lambda: True,
                        module_loader=lambda name: modules[name],
                    )

                reopen, _, _, _, pin = self.setup_guard(cleanup, owner, deferred, load)
                guard = reopen()
                with patch.dict(
                    os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
                ):
                    with self.assertRaises(OwnerError) as denied:
                        guard.start(pin)
                self.assertEqual(denied.exception.code, "unsupported_feature")
                self.assertEqual(loads, [])
                guard.stop(pin)

    def test_native_counter_returns_overflow_for_the_guard_to_reject_before_dispatch(
        self,
    ):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, engine, _, launcher, pin = self.setup_guard(
                cleanup, Path(temporary)
            )
            guard = reopen()
            guard.start(pin)
            catalog, _, _ = certified_catalog()
            engine.prompt_tokens = catalog.resolve(pin).generation_limits()[0] + 1
            with self.assertRaises(OwnerError) as denied:
                list(guard.generate(pin, REQUEST))
            self.assertEqual(denied.exception.code, "invalid_request")
            self.assertEqual(engine.sync_calls, 0)
            self.assertEqual(launcher.stops, [])
            engine.prompt_tokens = 3
            self.assertEqual(
                list(reopen().generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
            )

    def test_omlx_uses_native_ids_and_waits_for_deferred_sdk_work_on_its_executor(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary).resolve()
            model = root / "fixture-omlx"
            model.mkdir()
            (model / "config.json").write_text('{"model_type":"fixture"}')
            tokens, generations, synchronized, sequence = [], [], [], []
            executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="fixture-omlx-executor"
            )
            cleanup.callback(executor.shutdown)
            scheduler = SimpleNamespace(
                _stream="fixture-omlx-stream", requests={}, pending=False
            )
            pending_observed = None

            def has_requests():
                pending = scheduler.pending
                if pending:
                    assert pending_observed is not None
                    sequence.append("pending-observed")
                    loop, event = pending_observed
                    loop.call_soon_threadsafe(event.set)
                return pending or bool(scheduler.requests)

            scheduler.has_requests = has_requests
            core = SimpleNamespace(
                _running=True,
                _closed=False,
                _mlx_executor=executor,
                scheduler=scheduler,
                _output_collectors={},
            )

            class SDK:
                def __init__(
                    self,
                    model_name,
                    *,
                    trust_remote_code,
                    stream_interval,
                    model_settings,
                    prefill_eviction_callback,
                ):
                    self._loaded = False
                    self._engine = SimpleNamespace(engine=core)
                    self.tokenizer = SimpleNamespace(
                        chat_template="fixture-template",
                        apply_chat_template=lambda *args, **kwargs: "fixture-prompt",
                    )
                    self.cleanup = None

                async def start(self):
                    self._loaded = True

                async def tokenize_chat(
                    self, messages, *, tools, add_generation_prompt
                ):
                    tokens.append((messages, tools, add_generation_prompt))
                    return [11, 12, 13]

                async def stream_generate(self, prompt, *, max_tokens, _request_id):
                    generations.append((prompt, max_tokens, _request_id))
                    core._output_collectors[_request_id] = True
                    scheduler.requests[_request_id] = True
                    try:
                        yield SimpleNamespace(
                            new_text="Hello",
                            completion_tokens=1,
                            finished=False,
                            finish_reason="stop",
                            tool_calls=None,
                        )
                        yield SimpleNamespace(
                            new_text="",
                            completion_tokens=1,
                            finished=True,
                            finish_reason="stop",
                            tool_calls=None,
                        )
                    finally:
                        nonlocal pending_observed
                        loop = asyncio.get_running_loop()
                        observed = asyncio.Event()
                        pending_observed = (loop, observed)
                        core._output_collectors.pop(_request_id)
                        scheduler.requests.pop(_request_id)
                        scheduler.pending = True

                        def finish():
                            sequence.append("native-work-finished")
                            scheduler.pending = False

                        async def deferred():
                            await asyncio.wait_for(observed.wait(), timeout=2)
                            await loop.run_in_executor(executor, finish)

                        self.cleanup = asyncio.create_task(deferred())

                async def stop(self):
                    if self.cleanup is not None:
                        await self.cleanup
                    self._loaded = False
                    core._running = False

            def synchronize(stream=None):
                synchronized.append((stream, current_thread().name, scheduler.pending))
                sequence.append("synchronized")

            modules = {
                "mlx.core": SimpleNamespace(
                    metal=SimpleNamespace(is_available=lambda: True),
                    gpu="fixture-gpu",
                    default_device=lambda: "fixture-gpu",
                    synchronize=synchronize,
                ),
                "omlx.engine.batched": SimpleNamespace(BatchedEngine=SDK),
            }
            with patch.dict(
                os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            ):
                engine = OMLXEngine(
                    str(model),
                    "e37df881bcec5126ca8bbc26476fdd6360efb73bd0701b568654ef919a2b0d74",
                    runtime_verified=lambda: True,
                    module_loader=lambda name: modules[name],
                )
                cleanup.callback(engine.close)
                owner = root / "owner"
                owner.mkdir(mode=0o700)
                reopen, _, _, _, pin = self.setup_guard(cleanup, owner, engine)
                guard = reopen()
                guard.start(pin)
                self.assertEqual(
                    list(guard.generate(pin, REQUEST))[-1], b"data: [DONE]\n\n"
                )
            self.assertEqual([row[1:] for row in tokens], [(None, True), (None, True)])
            self.assertEqual(len(generations), 1)
            self.assertEqual(generations[0][:2], ([11, 12, 13], 2))
            self.assertTrue(generations[0][2].startswith("owner-"))
            self.assertEqual(
                [row[0] for row in synchronized],
                [
                    "fixture-omlx-stream",
                    None,
                    "fixture-omlx-stream",
                    None,
                    "fixture-omlx-stream",
                    None,
                ],
            )
            self.assertTrue(
                all(
                    name.startswith("fixture-omlx-executor") and not pending
                    for _, name, pending in synchronized
                )
            )
            self.assertLess(
                sequence.index("pending-observed"),
                sequence.index("native-work-finished"),
            )
            self.assertLess(sequence.index("native-work-finished"), len(sequence) - 2)
            # A request collector is not an ownership boundary. An unexpected
            # SDK queue member must prevent numerical dispatch, not just make
            # the post-generation barrier fail later.
            scheduler.requests["unowned-sdk-request"] = True
            with self.assertRaises(OwnerError):
                list(guard.generate(pin, REQUEST))
            self.assertEqual(len(generations), 1)

    def test_omlx_refuses_missing_native_template_method_instead_of_plain_fallback(
        self,
    ):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary).resolve()
            model = root / "fixture-omlx"
            model.mkdir()
            (model / "config.json").write_text('{"model_type":"fixture"}')
            owner = root / "owner"
            owner.mkdir(mode=0o700)
            executor = ThreadPoolExecutor(max_workers=1)
            cleanup.callback(executor.shutdown)
            core = SimpleNamespace(
                _running=True,
                _closed=False,
                _mlx_executor=executor,
                scheduler=SimpleNamespace(
                    _stream="fixture-stream", requests={}, has_requests=lambda: False
                ),
                _output_collectors={},
            )
            sdk = SimpleNamespace(
                _loaded=False,
                _engine=SimpleNamespace(engine=core),
                tokenizer=SimpleNamespace(chat_template="fixture-template"),
            )

            async def start():
                sdk._loaded = True

            async def stop():
                sdk._loaded = False

            sdk.start, sdk.stop = start, stop
            modules = {
                "mlx.core": SimpleNamespace(
                    metal=SimpleNamespace(is_available=lambda: True),
                    gpu="fixture-gpu",
                    default_device=lambda: "fixture-gpu",
                    synchronize=lambda stream=None: None,
                ),
                "omlx.engine.batched": SimpleNamespace(
                    BatchedEngine=lambda **kwargs: sdk
                ),
            }
            deferred = DeferredSDK()

            def load():
                deferred.engine = OMLXEngine(
                    str(model),
                    "e37df881bcec5126ca8bbc26476fdd6360efb73bd0701b568654ef919a2b0d74",
                    runtime_verified=lambda: True,
                    module_loader=lambda name: modules[name],
                )

            reopen, _, _, _, pin = self.setup_guard(cleanup, owner, deferred, load)
            guard = reopen()
            with patch.dict(
                os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            ):
                with self.assertRaises(OwnerError) as denied:
                    guard.start(pin)
            self.assertEqual(denied.exception.code, "unsupported_feature")
            self.assertIs(sdk._loaded, False)
            guard.stop(pin)


if __name__ == "__main__":
    unittest.main()
