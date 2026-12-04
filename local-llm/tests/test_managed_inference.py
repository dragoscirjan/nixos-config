"""Exercise managed HTTP generation at the agreed RuntimeGuard boundary."""

import json
import socket
import unittest
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from test_runtime_guard import certified_catalog

from owner.inference import LlamaCppChat
from owner.managed import ManagedForegroundAdapter, OwnedServer
from owner.profiles import OwnerError
from owner.runtime import GenerationRequest, RuntimeGuard


FIRST = b'data: {"id":"chat-fixture","model":"fixture-target","choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}\n\n'
LAST = b'data: {"id":"chat-fixture","model":"fixture-target","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
DONE = b"data: [DONE]\n\n"
REQUEST = GenerationRequest(b'{"messages":[{"role":"user","content":"hello"}]}', 2)


@contextmanager
def replaced_endpoint_at_connect(
    port: int, replace_endpoint: Callable[[], None]
) -> Iterator[Event]:
    """Change external ownership evidence after actual TCP connect, before HTTP."""
    connect = socket.socket.connect
    observed = Event()

    def connected(sock: socket.socket, address: tuple[str, int]) -> None:
        connect(sock, address)
        if address == ("127.0.0.1", port):
            replace_endpoint()
            observed.set()

    with patch.object(socket.socket, "connect", connected):
        yield observed


class ChatServer:
    def __init__(self, cleanup):
        fixture = self
        self.posts = []
        self.seen = []
        self.busy = False
        self.settled = Event()
        self.settled.set()
        self.tokens = 3
        self.frames = [FIRST, LAST, DONE]
        self.stream_length_skew: int | None = None
        self.retain_work = False
        self.token_status = 200
        self.count_hook: Callable[[], None] | None = None
        self.key: str | None = None

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def reply(self, body):
                encoded = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def authorized(self):
                if (
                    fixture.key is None
                    or self.headers.get("Authorization") == "Bearer " + fixture.key
                ):
                    return True
                self.send_error(401)
                return False

            def do_GET(self):
                fixture.seen.append(("GET", self.path))
                if not self.authorized():
                    return
                if self.path == "/health":
                    self.reply({"status": "ok"})
                elif self.path == "/v1/models":
                    self.reply({"data": [{"id": "fixture-target"}]})
                elif self.path == "/slots":
                    if not fixture.settled.wait(2):
                        self.send_error(503)
                        return
                    self.reply([{"id": 0, "is_processing": fixture.busy}])
                else:
                    self.send_error(404)

            def do_POST(self):
                fixture.seen.append(("POST", self.path))
                if not self.authorized():
                    return
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.posts.append((self.path, body))
                if self.path == "/v1/chat/completions/input_tokens":
                    if fixture.token_status != 200:
                        self.send_error(fixture.token_status)
                        return
                    if fixture.count_hook is not None:
                        fixture.count_hook()
                    self.reply(
                        {
                            "object": "response.input_tokens",
                            "input_tokens": fixture.tokens,
                        }
                    )
                elif self.path == "/v1/chat/completions":
                    fixture.settled.clear()
                    fixture.busy = True
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        if fixture.stream_length_skew is not None:
                            self.send_header(
                                "Content-Length",
                                str(
                                    sum(map(len, fixture.frames))
                                    + fixture.stream_length_skew
                                ),
                            )
                        self.end_headers()
                        for frame in fixture.frames:
                            self.wfile.write(frame)
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    finally:
                        fixture.busy = fixture.retain_work
                        fixture.settled.set()
                else:
                    self.send_error(404)

        self.server = cleanup.enter_context(
            ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        )
        thread = Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        thread.start()
        cleanup.callback(thread.join)
        cleanup.callback(self.server.shutdown)


class ForegroundDouble:
    """External launcher/ownership boundary; it never creates an engine process."""

    def __init__(self, port):
        self.port = port
        self.server = None
        self.intent = None
        self.stops = []

    def can_admit(self, profile, deadline):
        return self.server is None

    def launch(self, profile, operation_id, deadline):
        self.intent = (profile.pin, operation_id)
        self.server = OwnedServer(profile.pin, operation_id, operation_id, self.port)

    def observe(self, profile, operation_id, deadline):
        return self.server if self.intent == (profile.pin, operation_id) else None

    def stop(self, profile, server, deadline):
        if server != self.server:
            raise PermissionError
        self.stops.append(server.handle)
        self.server = None

    def confirm_absent(self, profile, operation_id, handle, deadline):
        return self.intent == (profile.pin, operation_id) and self.server is None


class ManagedInferenceTests(unittest.TestCase):
    def setup_guard(
        self,
        cleanup,
        root,
        *,
        extra_features=(),
        admission=True,
        authenticated=False,
        autoload=False,
    ):
        catalog, pin, _ = certified_catalog(extra_features=extra_features)
        backend = ChatServer(cleanup)
        if authenticated:
            backend.key = "fixture-inference-key"
        launcher = ForegroundDouble(backend.server.server_port)

        def reopen():
            adapter = ManagedForegroundAdapter(
                launcher,
                {pin: "fixture-target"},
                inference={
                    pin: LlamaCppChat(
                        launcher.port,
                        "fixture-target",
                        **(
                            {"bearer_token": backend.key}
                            if backend.key is not None
                            else {}
                        ),
                    )
                },
                generation_admission=(lambda profile, server, deadline: True)
                if admission
                else None,
            )
            return RuntimeGuard(
                root,
                catalog,
                {("fixture-provider", "fixture-resource"): adapter},
                autoload_inference=autoload,
            )

        return reopen, backend, launcher, pin

    def test_inference_credential_covers_readiness_count_slots_and_stream_only_in_headers(
        self,
    ):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(
                cleanup, Path(temporary), authenticated=True
            )
            guard = reopen()
            guard.start(pin)
            self.assertEqual(list(guard.generate(pin, REQUEST)), [FIRST, LAST, DONE])
            self.assertTrue(
                all(
                    "fixture-inference-key" not in json.dumps(body)
                    for _, body in backend.posts
                )
            )

    def test_opt_in_cold_start_owns_the_model_before_native_rendered_token_count(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, launcher, pin = self.setup_guard(
                cleanup, Path(temporary), autoload=True
            )
            self.assertEqual(list(reopen().generate(pin, REQUEST)), [FIRST, LAST, DONE])
            self.assertIsNotNone(launcher.server)
            self.assertEqual(
                [path for path, _ in backend.posts],
                ["/v1/chat/completions/input_tokens", "/v1/chat/completions"],
            )

    def test_port_replacement_at_tcp_connect_receives_no_inference_headers_or_request(
        self,
    ):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, launcher, pin = self.setup_guard(
                cleanup, Path(temporary), authenticated=True
            )
            guard = reopen()
            guard.start(pin)
            before = list(backend.seen)
            with replaced_endpoint_at_connect(
                backend.server.server_port, lambda: setattr(launcher, "server", None)
            ) as replacement_observed:
                with self.assertRaises(OwnerError):
                    list(guard.generate(pin, REQUEST))
            self.assertTrue(replacement_observed.is_set())
            self.assertEqual(backend.seen, before)

    def test_selected_profile_pin_routes_only_to_its_bound_native_model_id(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            payload = {"model": pin, "messages": [{"role": "user", "content": "hello"}]}
            request = GenerationRequest(json.dumps(payload).encode(), 2)
            self.assertEqual(list(guard.generate(pin, request)), [FIRST, LAST, DONE])
            self.assertEqual(
                [body["model"] for _, body in backend.posts],
                ["fixture-target", "fixture-target"],
            )

    def test_qualified_tool_result_round_trip_preserves_native_conversation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(
                cleanup, Path(temporary), extra_features=("tools",)
            )
            guard = reopen()
            guard.start(pin)
            messages = [
                {"role": "user", "content": "fixture request"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call-fixture",
                            "type": "function",
                            "function": {"name": "fixture_tool", "arguments": "{}"},
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call-fixture",
                    "content": "fixture result",
                },
            ]
            request = GenerationRequest(json.dumps({"messages": messages}).encode(), 2)
            self.assertEqual(list(guard.generate(pin, request)), [FIRST, LAST, DONE])
            self.assertEqual(
                [body["messages"] for _, body in backend.posts], [messages, messages]
            )

    def test_tool_history_cannot_bypass_the_profile_capability_gate(self):
        histories = [
            [
                {
                    "role": "tool",
                    "tool_call_id": "call-fixture",
                    "content": "fixture result",
                }
            ],
            [
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call-fixture",
                            "type": "function",
                            "function": {"name": "fixture_tool", "arguments": "{}"},
                        }
                    ],
                }
            ],
        ]
        for messages in histories:
            with (
                self.subTest(messages=messages),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
                guard = reopen()
                guard.start(pin)
                with self.assertRaises(OwnerError) as denied:
                    list(
                        guard.generate(
                            pin,
                            GenerationRequest(
                                json.dumps({"messages": messages}).encode(), 2
                            ),
                        )
                    )
                self.assertEqual(denied.exception.code, "unsupported_feature")
                self.assertEqual(backend.posts, [])

    def test_malformed_qualified_tool_choice_is_invalid_before_backend_dispatch(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(
                cleanup, Path(temporary), extra_features=("tools",)
            )
            guard = reopen()
            guard.start(pin)
            payload = {
                "messages": [{"role": "user", "content": "hello"}],
                "tools": [{"type": "function", "function": {"name": "fixture_tool"}}],
                "tool_choice": {"type": "function", "function": {"name": []}},
            }
            with self.assertRaises(OwnerError) as invalid:
                list(
                    guard.generate(
                        pin, GenerationRequest(json.dumps(payload).encode(), 2)
                    )
                )
            self.assertEqual(invalid.exception.code, "invalid_request")
            self.assertEqual(backend.posts, [])

    def test_nonfinite_tool_schema_value_is_rejected_before_backend_dispatch(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(
                cleanup, Path(temporary), extra_features=("tools",)
            )
            guard = reopen()
            guard.start(pin)
            request = GenerationRequest(
                b'{"messages":[{"role":"user","content":"hello"}],'
                b'"tools":[{"type":"function","function":{"name":"lookup",'
                b'"parameters":{"type":"number","maximum":1e999}}}]}',
                2,
            )
            with self.assertRaises(OwnerError) as denied:
                list(guard.generate(pin, request))
            self.assertEqual(denied.exception.code, "invalid_request")
            self.assertEqual(backend.posts, [])

    def test_named_tool_selection_cannot_silently_fall_back_to_auto(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(
                cleanup, Path(temporary), extra_features=("tools",)
            )
            guard = reopen()
            guard.start(pin)
            payload = {
                "messages": [{"role": "user", "content": "hello"}],
                "tools": [
                    {"type": "function", "function": {"name": name}}
                    for name in ("lookup", "summarize")
                ],
                "tool_choice": {"type": "function", "function": {"name": "lookup"}},
            }
            with self.assertRaises(OwnerError) as denied:
                list(
                    guard.generate(
                        pin, GenerationRequest(json.dumps(payload).encode(), 2)
                    )
                )
            self.assertEqual(denied.exception.code, "unsupported_feature")
            self.assertEqual(backend.posts, [])

    def test_unknown_or_malformed_delta_features_are_not_forwarded(self):
        for delta in (
            {"reasoning": "fixture thought"},
            {"audio": {"data": "AA=="}},
            {"content": {}},
            {"role": "system", "content": "fixture"},
        ):
            with (
                self.subTest(delta=delta),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
                row = {
                    "id": "chat-fixture",
                    "model": "fixture-target",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                }
                backend.frames = [
                    b"data: " + json.dumps(row).encode() + b"\n\n",
                    LAST,
                    DONE,
                ]
                guard = reopen()
                guard.start(pin)
                with closing(guard.generate(pin, REQUEST)) as stream:
                    with self.assertRaises(OwnerError) as failed:
                        next(stream)
                self.assertEqual(failed.exception.code, "backend_failure")

    def test_cancel_after_reserving_but_before_dispatch_allows_fresh_generation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            reopen, backend, _, pin = self.setup_guard(cleanup, root)
            guard = reopen()
            allocation = guard.start(pin)

            def cancelled():
                # Trigger only after the durable write, independent of check count.
                return (
                    json.loads((root / "reservation.json").read_bytes())["state"]
                    == "busy"
                )

            with self.assertRaises(OwnerError) as failure:
                list(guard.generate(pin, REQUEST, cancelled=cancelled))
            self.assertEqual(failure.exception.code, "cancelled")
            self.assertFalse(
                any(path.endswith("/completions") for path, _ in backend.posts)
            )
            self.assertEqual(reopen().startup(), allocation)
            self.assertEqual(list(reopen().generate(pin, REQUEST)), [FIRST, LAST, DONE])

    def test_sse_done_is_not_forwarded_when_http_content_length_is_unmet(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
            backend.stream_length_skew = 1
            guard = reopen()
            guard.start(pin)
            with closing(guard.generate(pin, REQUEST)) as stream:
                self.assertEqual(next(stream), FIRST)
                self.assertEqual(next(stream), LAST)
                with self.assertRaises(OwnerError) as failed:
                    next(stream)
            self.assertEqual(failed.exception.code, "backend_failure")

    def test_completed_stream_preserves_wire_frames_and_allows_next_generation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            self.assertEqual(list(guard.generate(pin, REQUEST)), [FIRST, LAST, DONE])
            self.assertEqual(list(guard.generate(pin, REQUEST)), [FIRST, LAST, DONE])
            self.assertEqual(
                [path for path, _ in backend.posts],
                [
                    "/v1/chat/completions/input_tokens",
                    "/v1/chat/completions",
                    "/v1/chat/completions/input_tokens",
                    "/v1/chat/completions",
                ],
            )
            self.assertEqual(backend.posts[0][1], backend.posts[1][1])
            self.assertEqual(backend.posts[1][1]["max_tokens"], 2)
            self.assertEqual(backend.posts[1][1]["model"], "fixture-target")

    def test_malformed_nested_tool_deltas_never_reach_the_client(self):
        for entry in (
            False,
            {"index": True},
            {"index": 0, "function": {"arguments": []}},
        ):
            with (
                self.subTest(entry=entry),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, backend, _, pin = self.setup_guard(
                    cleanup, Path(temporary), extra_features=("tools",)
                )
                row = {
                    "id": "chat-fixture",
                    "model": "fixture-target",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"tool_calls": [entry]},
                            "finish_reason": None,
                        }
                    ],
                }
                backend.frames = [
                    b"data: " + json.dumps(row).encode() + b"\n\n",
                    LAST,
                    DONE,
                ]
                guard = reopen()
                guard.start(pin)
                with closing(guard.generate(pin, REQUEST)) as stream:
                    with self.assertRaises(OwnerError) as failed:
                        next(stream)
                self.assertEqual(failed.exception.code, "backend_failure")

    def test_qualified_tools_reach_token_count_and_stream_without_translation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(
                cleanup, Path(temporary), extra_features=("tools",)
            )
            tools = [
                {
                    "type": "function",
                    "function": {
                        "name": "fixture",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ]
            tool_frame = b'data: {"id":"chat-fixture","model":"fixture-target","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call-fixture","type":"function","function":{"name":"fixture","arguments":"{}"}}]},"finish_reason":null}]}\n\n'
            continuation = b'data: {"id":"chat-fixture","model":"fixture-target","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":" "}}]},"finish_reason":null}]}\n\n'
            terminal = LAST.replace(b'"stop"', b'"tool_calls"')
            backend.frames = [tool_frame, continuation, terminal, DONE]
            request = GenerationRequest(
                json.dumps(
                    {
                        "messages": [{"role": "user", "content": "call fixture"}],
                        "tools": tools,
                        "tool_choice": "auto",
                    }
                ).encode(),
                2,
            )
            guard = reopen()
            guard.start(pin)
            self.assertEqual(
                list(guard.generate(pin, request)),
                [tool_frame, continuation, terminal, DONE],
            )
            self.assertEqual(backend.posts[0][1]["tools"], tools)
            self.assertEqual(backend.posts[0][1], backend.posts[1][1])

    def test_unqualified_tools_are_rejected_before_backend_requests(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            request = GenerationRequest(
                b'{"messages":[{"role":"user","content":"hello"}],"tools":[]}', 2
            )
            with self.assertRaises(OwnerError) as denied:
                list(guard.generate(pin, request))
            self.assertEqual(denied.exception.code, "unsupported_feature")
            self.assertEqual(backend.posts, [])

    def test_disconnect_releases_slot_only_after_consumed_request_is_observed_idle(
        self,
    ):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, _, _, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            stream = guard.generate(pin, REQUEST)
            self.assertEqual(next(stream), FIRST)
            stream.close()
            self.assertEqual(list(guard.generate(pin, REQUEST)), [FIRST, LAST, DONE])

    def test_output_after_terminal_choice_is_not_forwarded_or_replayed(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
            backend.frames = [FIRST, LAST, FIRST, DONE]
            guard = reopen()
            guard.start(pin)
            stream = guard.generate(pin, REQUEST)
            self.assertEqual(next(stream), FIRST)
            self.assertEqual(next(stream), LAST)
            with self.assertRaises(OwnerError) as failed:
                next(stream)
            self.assertEqual(failed.exception.code, "backend_failure")
            with self.assertRaises(OwnerError):
                list(reopen().generate(pin, REQUEST))
            self.assertEqual(
                [path for path, _ in backend.posts].count("/v1/chat/completions"), 1
            )

    def test_reasoning_is_separate_and_requires_explicit_capability(self):
        reasoning = FIRST.replace(
            b'"content":"Hello"', b'"reasoning_content":"fixture reasoning"'
        )
        for qualified in (False, True):
            with (
                self.subTest(qualified=qualified),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                features = ("reasoning_separation",) if qualified else ()
                reopen, backend, _, pin = self.setup_guard(
                    cleanup, Path(temporary), extra_features=features
                )
                backend.frames = [reasoning, LAST, DONE]
                guard = reopen()
                guard.start(pin)
                if qualified:
                    self.assertEqual(
                        list(guard.generate(pin, REQUEST)), [reasoning, LAST, DONE]
                    )
                else:
                    with self.assertRaises(OwnerError) as denied:
                        list(guard.generate(pin, REQUEST))
                    self.assertEqual(denied.exception.code, "unsupported_feature")

    def test_unknown_parameters_model_override_and_cap_conflicts_never_dispatch(self):
        overrides = [
            {"model": "unrelated"},
            {"max_tokens": 9},
            {"stream": False},
            {"n": 2},
            {"url": "http://example.invalid"},
        ]
        for extra in overrides:
            with (
                self.subTest(extra=extra),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
                guard = reopen()
                guard.start(pin)
                request = GenerationRequest(
                    json.dumps(
                        {"messages": [{"role": "user", "content": "hello"}], **extra}
                    ).encode(),
                    2,
                )
                with self.assertRaises(OwnerError) as denied:
                    list(guard.generate(pin, request))
                self.assertEqual(denied.exception.code, "invalid_request")
                self.assertEqual(backend.posts, [])

    def test_counter_limits_types_and_missing_api_do_not_fall_back_to_estimates(self):
        for fault in ("oversized", "boolean", "missing"):
            with (
                self.subTest(fault=fault),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
                if fault == "oversized":
                    backend.tokens = 2**31
                elif fault == "boolean":
                    backend.tokens = True
                else:
                    backend.token_status = 404
                guard = reopen()
                guard.start(pin)
                with self.assertRaises(OwnerError):
                    list(guard.generate(pin, REQUEST))
                self.assertEqual(
                    [path for path, _ in backend.posts],
                    ["/v1/chat/completions/input_tokens"],
                )

    def test_retained_work_blocks_generation_and_fresh_controller_recovery(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
            backend.retain_work = True
            guard = reopen()
            guard.start(pin)
            stream = guard.generate(pin, REQUEST)
            self.assertEqual(next(stream), FIRST)
            stream.close()
            with self.assertRaises(OwnerError):
                list(guard.generate(pin, REQUEST))
            backend.busy = False
            with self.assertRaises(OwnerError):
                reopen().startup()
            guard.reconcile()  # Original controller knows this exact request was consumed.
            self.assertIsNotNone(reopen().startup())

    def test_missing_terminator_or_wrong_model_remains_reserved_without_replay(self):
        for frames in (
            [FIRST],
            [FIRST.replace(b"fixture-target", b"wrong-model"), LAST, DONE],
            [],
        ):
            with (
                self.subTest(frames=len(frames)),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
                backend.frames = frames
                guard = reopen()
                guard.start(pin)
                with self.assertRaises(OwnerError):
                    list(guard.generate(pin, REQUEST))
                with self.assertRaises(OwnerError):
                    reopen().reconcile()
                self.assertEqual(
                    [path for path, _ in backend.posts].count("/v1/chat/completions"), 1
                )

    def test_no_generation_admission_policy_defaults_to_denial(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(
                cleanup, Path(temporary), admission=False
            )
            guard = reopen()
            guard.start(pin)
            with self.assertRaises(OwnerError) as denied:
                list(guard.generate(pin, REQUEST))
            self.assertEqual(denied.exception.code, "admission_denied")
            self.assertEqual(backend.posts, [])

    def test_ownership_loss_during_counting_prevents_generation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, launcher, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            backend.count_hook = lambda: setattr(launcher, "server", None)
            with self.assertRaises(OwnerError) as denied:
                list(guard.generate(pin, REQUEST))
            self.assertEqual(denied.exception.code, "backend_failure")
            self.assertEqual(
                [path for path, _ in backend.posts],
                ["/v1/chat/completions/input_tokens"],
            )

    def test_live_stream_holds_host_generation_lock_and_cancellation_is_propagated(
        self,
    ):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, _, _, pin = self.setup_guard(cleanup, Path(temporary))
            guard = reopen()
            guard.start(pin)
            cancelled = Event()
            stream = guard.generate(pin, REQUEST, cancelled=cancelled.is_set)
            self.assertEqual(next(stream), FIRST)
            with self.assertRaises(OwnerError) as busy:
                list(reopen().generate(pin, REQUEST))
            self.assertEqual(busy.exception.code, "resource_conflict")
            cancelled.set()
            with self.assertRaises(OwnerError) as stopped:
                next(stream)
            self.assertEqual(stopped.exception.code, "cancelled")
            self.assertEqual(list(guard.generate(pin, REQUEST)), [FIRST, LAST, DONE])

    def test_boolean_choice_index_is_not_a_valid_single_slot_response(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, backend, _, pin = self.setup_guard(cleanup, Path(temporary))
            backend.frames = [FIRST.replace(b'"index":0', b'"index":false'), LAST, DONE]
            guard = reopen()
            guard.start(pin)
            with self.assertRaises(OwnerError) as failed:
                list(guard.generate(pin, REQUEST))
            self.assertEqual(failed.exception.code, "backend_failure")

    def test_reopened_controller_revalidates_ownership_before_token_counting(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, _, _, pin = self.setup_guard(cleanup, Path(temporary))
            reopen().start(pin)
            self.assertEqual(list(reopen().generate(pin, REQUEST)), [FIRST, LAST, DONE])


if __name__ == "__main__":
    unittest.main()
