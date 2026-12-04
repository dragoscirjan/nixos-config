"""Private single-model serving shim. Numerical work belongs to a pinned SDK.

This module imports no native runtime. A reviewed SDK binding supplies NativeEngine;
fixture engines cannot confer qualification on a deployment or model profile.
"""

import hmac
import json
import re
import socket
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Protocol

from .credentials import bearer_headers
from .profiles import MAX_JSON_BYTES, OwnerError, decode_json

_LEASE_LIMIT = 512
NATIVE_ERROR_TYPE = "application/vnd.owner.native-error+json"
NATIVE_ERROR_STATUS = {
    "admission_denied": 503,
    "backend_failure": 503,
    "cancelled": 409,
    "deadline_exceeded": 504,
    "invalid_request": 400,
    "not_ready": 503,
    "provider_unavailable": 503,
    "resource_conflict": 409,
    "unsupported_feature": 501,
}


def _wire_error(error: OwnerError) -> dict:
    if error.code not in NATIVE_ERROR_STATUS or type(error.retryable) is not bool:
        return {"code": "backend_failure", "retryable": False}
    return {"code": error.code, "retryable": error.retryable}


@dataclass(frozen=True, slots=True)
class NativePrompt:
    input_tokens: int
    value: object


@dataclass(frozen=True, slots=True)
class NativeChunk:
    text: str
    output_tokens: int
    finish_reason: str | None = None


class NativeEngine(Protocol):
    @property
    def ready(self) -> bool: ...

    def prepare(self, payload: dict) -> NativePrompt:
        """Render with the exact native template/tokenizer, without generation."""
        ...

    def stream(
        self, prompt: NativePrompt, maximum: int
    ) -> Generator[NativeChunk, None, None]: ...

    def synchronize(self) -> None:
        """Return only after the closed stream's native work cannot resume.

        A binding must cover its actual native streams/workers, not merely the
        HTTP writer or a default GPU stream unrelated to its generation stream.
        An uncertain observation must raise, never manufacture idle success.
        """
        ...


class _WireSocket(socket.socket):
    def __init__(self, fd: int, deadline: float):
        super().__init__(fileno=fd)
        self.deadline = deadline

    def _before(self):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        self.settimeout(remaining)

    def recv_into(self, buffer, nbytes=0, flags=0):
        self._before()
        return super().recv_into(buffer, nbytes, flags)

    def sendall(self, data, flags=0):
        self._before()
        return super().sendall(data, flags)


class _Server(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, address, handler, timeout):
        self._capacity = BoundedSemaphore(8)
        self._wire_timeout = timeout
        super().__init__(address, handler)

    def get_request(self):
        connection, address = super().get_request()
        return _WireSocket(
            connection.detach(), monotonic() + self._wire_timeout
        ), address

    def process_request(self, request, client_address):
        if not self._capacity.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._capacity.release()
            raise

    def handle_error(self, request, client_address):
        # socketserver's fallback prints chained SDK exceptions on reply failure.
        # HTTP callers receive generic errors; native details are not diagnostics.
        pass

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._capacity.release()


class NativeBridge:
    """One fixed allocation and a bounded, non-replayable generation ledger."""

    def __init__(
        self,
        allocation: str,
        model_id: str,
        key: str,
        engine: NativeEngine,
        *,
        context_tokens: int,
        output_tokens: int,
        request_seconds: float = 30,
        dispatcher_health: bool = False,
    ):
        if (
            not allocation
            or len(allocation) > 256
            or not model_id
            or len(model_id) > 256
            or not 1 <= output_tokens < context_tokens
            or not 0 < request_seconds <= 600
        ):
            raise ValueError("Invalid native bridge configuration.")
        bearer_headers(key)
        self._allocation = allocation
        self._model_id = model_id
        self._authorization = ("Bearer " + key).encode("ascii")
        self._engine = engine
        self._context = context_tokens
        self._output = output_tokens
        self._timeout = request_seconds
        self._dispatcher_health = dispatcher_health
        self._lock = Lock()
        self._engine_lock = Lock()
        self._leases: dict[str, dict] = {}
        self._active: str | None = None
        self._preparing = False

    def _idle(self) -> bool:
        return (
            self._engine.ready is True
            and not self._preparing
            and self._active is None
            and not any(row["state"] == "armed" for row in self._leases.values())
        )

    def _identity(self, row: dict) -> str:
        generation = row.get("generation")
        if (
            row.get("allocation") != self._allocation
            or not isinstance(generation, str)
            or re.fullmatch(r"[a-f0-9]{32}", generation) is None
        ):
            raise OwnerError("backend_failure", "Invalid native lease identity.")
        return generation

    def _prepare(self, row: dict) -> NativePrompt:
        if self._engine.ready is not True:
            raise OwnerError("not_ready", "Native model is not ready.")
        if set(row) - {"model", "messages", "stream", "max_tokens"}:
            raise OwnerError(
                "unsupported_feature", "Native feature is not implemented."
            )
        messages = row.get("messages")
        if (
            row.get("model") != self._model_id
            or row.get("stream") is not True
            or type(row.get("max_tokens")) is not int
            or not 0 < row["max_tokens"] <= self._output
            or not isinstance(messages, list)
            or not 1 <= len(messages) <= 128
        ):
            raise ValueError
        for message in messages:
            if (
                not isinstance(message, dict)
                or set(message) != {"role", "content"}
                or message["role"] not in ("system", "user", "assistant")
                or not isinstance(message["content"], str)
            ):
                raise OwnerError(
                    "unsupported_feature", "Native message feature is not implemented."
                )
        prompt = self._engine.prepare(row)
        if type(prompt.input_tokens) is not int or prompt.input_tokens <= 0:
            raise ValueError
        return prompt

    def server(self, port: int) -> ThreadingHTTPServer:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass  # Neither prompts nor credential-bearing diagnostics are logs.

            def _authorized(self):
                values = self.headers.get_all("Authorization", [])
                return len(values) == 1 and hmac.compare_digest(
                    values[0].encode("utf-8"), bridge._authorization
                )

            def _reply(self, status, row, media_type="application/json"):
                body = json.dumps(row, separators=(",", ":")).encode()
                self.send_response(status)
                self.send_header("Content-Type", media_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def _error(self, error):
                row = _wire_error(error)
                self._reply(NATIVE_ERROR_STATUS[row["code"]], row, NATIVE_ERROR_TYPE)

            def do_GET(self):
                try:
                    if bridge._dispatcher_health and self.path == "/owner/live":
                        self.send_response(204 if bridge._engine.ready is True else 503)
                        self.send_header("Content-Length", "0")
                        self.send_header("Connection", "close")
                        self.end_headers()
                    elif not self._authorized():
                        self._reply(401, {})
                    elif self.path == "/health":
                        ready = bridge._engine.ready is True
                        self._reply(
                            200 if ready else 503,
                            {"status": "ok" if ready else "loading"},
                        )
                    elif self.path == "/owner/ready":
                        if bridge._engine.ready is not True:
                            self._error(
                                OwnerError(
                                    "not_ready", "Native allocation is not ready."
                                )
                            )
                        else:
                            self._reply(
                                200,
                                {
                                    "allocation": bridge._allocation,
                                    "model": bridge._model_id,
                                    "ready": True,
                                },
                            )
                    elif self.path == "/v1/models":
                        self._reply(
                            200,
                            {
                                "data": [{"id": bridge._model_id}]
                                if bridge._engine.ready is True
                                else []
                            },
                        )
                    elif self.path == "/owner/capacity":
                        with bridge._lock:
                            available = (
                                bridge._idle() and len(bridge._leases) < _LEASE_LIMIT
                            )
                        self._reply(
                            200,
                            {"allocation": bridge._allocation, "available": available},
                        )
                    elif self.path == "/slots":
                        with bridge._lock:
                            self._reply(
                                200, [{"id": 0, "is_processing": not bridge._idle()}]
                            )
                    else:
                        self._reply(404, {})
                except (OSError, ValueError):
                    self.close_connection = True

            @contextmanager
            def _engine_access(self):
                connection = self.connection
                assert isinstance(connection, _WireSocket)
                remaining = connection.deadline - monotonic()
                if remaining <= 0 or not bridge._engine_lock.acquire(timeout=remaining):
                    yield False
                    return
                try:
                    yield monotonic() < connection.deadline
                finally:
                    bridge._engine_lock.release()

            @staticmethod
            def _expired():
                return OwnerError(
                    "deadline_exceeded", "The native wire deadline expired."
                )

            def do_POST(self):
                try:
                    if not self._authorized():
                        self._reply(401, {})
                        return
                    lengths = self.headers.get_all("Content-Length", [])
                    if (
                        self.headers.get("Transfer-Encoding") is not None
                        or len(lengths) != 1
                        or not lengths[0].isdigit()
                        or not 0 < int(lengths[0]) <= MAX_JSON_BYTES
                    ):
                        self._reply(400, {})
                        return
                    raw = self.rfile.read(int(lengths[0]))
                    if len(raw) != int(lengths[0]):
                        raise ValueError
                    row = decode_json(raw)
                    if not isinstance(row, dict):
                        raise ValueError
                    if self.path == "/v1/chat/completions/input_tokens":
                        with self._engine_access() as available:
                            if not available:
                                raise self._expired()
                            with bridge._lock:
                                if not bridge._idle():
                                    self._reply(409, {})
                                    return
                                bridge._preparing = True
                            try:
                                prompt = bridge._prepare(row)
                            finally:
                                with bridge._lock:
                                    bridge._preparing = False
                            self._reply(
                                200,
                                {
                                    "object": "response.input_tokens",
                                    "input_tokens": prompt.input_tokens,
                                },
                            )
                    elif self.path == "/owner/arm":
                        generation = bridge._identity(row)
                        digest = row.get("sha256")
                        with bridge._lock:
                            if (
                                not isinstance(digest, str)
                                or re.fullmatch(r"[a-f0-9]{64}", digest) is None
                                or generation in bridge._leases
                                or not bridge._idle()
                                or len(bridge._leases) >= _LEASE_LIMIT
                            ):
                                self._reply(409, {})
                                return
                            bridge._leases[generation] = {
                                "sha256": digest,
                                "state": "armed",
                            }
                        self._reply(200, {})
                    elif self.path == "/owner/cancel":
                        generation = bridge._identity(row)
                        with bridge._lock:
                            lease = bridge._leases.get(generation)
                            if lease is None:
                                if len(bridge._leases) >= _LEASE_LIMIT:
                                    self._reply(503, {})
                                    return
                                bridge._leases[generation] = {"state": "closed"}
                            elif lease["state"] == "armed":
                                lease["state"] = "closed"
                            else:
                                lease["cancelled"] = True
                        self._reply(200, {})
                    elif self.path == "/owner/status":
                        generation = bridge._identity(row)
                        with bridge._lock:
                            lease = bridge._leases.get(generation)
                            self._reply(
                                200,
                                {
                                    "allocation": bridge._allocation,
                                    "generation": generation,
                                    "state": lease["state"] if lease else "unknown",
                                    "worker_idle": bridge._idle()
                                    and lease is not None
                                    and lease["state"] == "closed",
                                },
                            )
                    elif self.path == "/v1/chat/completions":
                        self._stream(row, raw)
                    else:
                        self._reply(501, {})
                except OwnerError as error:
                    self._error(error)
                except (ValueError, KeyError, TypeError):
                    self._reply(400, {})
                except OSError:
                    self.close_connection = True
                except Exception:
                    self._reply(503, {})  # Never echo SDK exceptions, paths or prompts.

            def _frame(self, generation, delta, reason):
                row = {
                    "id": "chatcmpl-" + generation,
                    "model": bridge._model_id,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
                }
                self.wfile.write(
                    b"data: "
                    + json.dumps(row, separators=(",", ":")).encode()
                    + b"\n\n"
                )

            def _stream(self, row, raw):
                generation = bridge._identity(
                    {
                        "allocation": self.headers.get("X-Owner-Allocation"),
                        "generation": self.headers.get("X-Owner-Generation"),
                    }
                )
                with bridge._lock:
                    lease = bridge._leases.get(generation)
                    if (
                        lease is None
                        or lease["state"] != "armed"
                        or lease["sha256"] != sha256(raw).hexdigest()
                        or bridge._active is not None
                    ):
                        self._reply(409, {})
                        return
                    lease["state"] = "running"
                    bridge._active = generation
                reason = None
                started = False
                try:
                    with self._engine_access() as available:
                        if not available:
                            with bridge._lock:
                                # This lease never reached the SDK.
                                lease["state"] = "closed"
                                bridge._active = None
                            raise self._expired()
                        stream_closed = True
                        known_outcome = False
                        try:
                            prompt = bridge._prepare(row)
                            if (
                                prompt.input_tokens
                                > bridge._context - row["max_tokens"]
                            ):
                                raise ValueError
                            try:
                                self.send_response(200)
                                self.send_header("Content-Type", "text/event-stream")
                                self.send_header("Connection", "close")
                                self.end_headers()
                            except OSError:
                                known_outcome = (
                                    True  # A transport error, not an SDK error.
                                )
                                raise
                            started = True
                            stream = bridge._engine.stream(prompt, row["max_tokens"])
                            stream_closed = False
                            try:
                                while True:
                                    with bridge._lock:
                                        if lease.get("cancelled") is True:
                                            break
                                    try:
                                        chunk = next(stream)
                                    except StopIteration:
                                        break
                                    with bridge._lock:
                                        if lease.get("cancelled") is True:
                                            break
                                    if (
                                        not isinstance(chunk.text, str)
                                        or type(chunk.output_tokens) is not int
                                        or not 0
                                        <= chunk.output_tokens
                                        <= row["max_tokens"]
                                        or reason is not None
                                    ):
                                        raise ValueError
                                    if chunk.text:
                                        try:
                                            self._frame(
                                                generation,
                                                {"content": chunk.text},
                                                None,
                                            )
                                        except OSError:
                                            known_outcome = True
                                            raise
                                    if chunk.finish_reason is not None:
                                        if chunk.finish_reason not in (
                                            "stop",
                                            "length",
                                        ):
                                            raise ValueError
                                        reason = chunk.finish_reason
                                known_outcome = True
                            finally:
                                stream.close()
                                stream_closed = True
                        finally:
                            # A writer failure does not invalidate proven native cleanup.
                            # Unknown SDK failures or failed cleanup stay uncertain.
                            bridge._engine.synchronize()
                            if stream_closed and known_outcome:
                                with bridge._lock:
                                    lease["state"] = "closed"
                                    bridge._active = None
                        if reason is None:
                            raise ValueError
                        self._frame(generation, {}, reason)
                        self.wfile.write(b"data: [DONE]\n\n")
                except Exception as error:
                    with bridge._lock:
                        if lease["state"] != "closed":
                            lease["state"] = "uncertain"
                    self.close_connection = True
                    if isinstance(error, OwnerError):
                        try:
                            if not started:
                                self._error(error)
                            else:
                                row = {
                                    "id": "chatcmpl-" + generation,
                                    "model": bridge._model_id,
                                    "owner_error": _wire_error(error),
                                }
                                self.wfile.write(
                                    b"data: "
                                    + json.dumps(row, separators=(",", ":")).encode()
                                    + b"\n\n"
                                )
                        except OSError:
                            pass

        return _Server(("127.0.0.1", port), Handler, self._timeout)
