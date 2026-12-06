from __future__ import annotations

import http.client
import socket
import subprocess
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass
from threading import Event, Lock

LOOPBACK = "127.0.0.1"
MAX_JSON = 1024 * 1024


class StartupError(Exception):
    pass


class Cancelled(Exception):
    pass


class Cancellation:
    def __init__(self) -> None:
        self.event = Event()
        self._lock = Lock()
        self._socket: socket.socket | None = None

    def cancel(self) -> None:
        with self._lock:
            self.event.set()
            if self._socket is not None:
                with suppress(OSError):
                    self._socket.shutdown(socket.SHUT_RDWR)

    def check(self) -> None:
        if self.event.is_set():
            raise Cancelled

    @contextmanager
    def watch(self, connection: socket.socket) -> Iterator[None]:
        with self._lock:
            self.check()
            self._socket = connection
        try:
            yield
        finally:
            with self._lock:
                self._socket = None


def available_port() -> int:
    with socket.socket() as reservation:
        reservation.bind((LOOPBACK, 0))
        return reservation.getsockname()[1]


@dataclass(frozen=True)
class Worker:
    name: str
    process: subprocess.Popen[bytes]
    port: int
    key: str | None = None

    def stop(self) -> int:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        return self.process.pid

    def request(
        self,
        path: str,
        cancel: Cancellation,
        *,
        timeout: float,
        body: bytes | None = None,
    ) -> AbstractContextManager[http.client.HTTPResponse]:
        return backend_request(
            self.port, path, cancel, timeout=timeout, body=body, key=self.key
        )


@contextmanager
def backend_request(
    port: int,
    path: str,
    cancel: Cancellation,
    *,
    timeout: float,
    body: bytes | None = None,
    key: str | None = None,
) -> Iterator[http.client.HTTPResponse]:
    cancel.check()
    # One connection and one request. No redirects or POST replay.
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=min(timeout, 2))
    headers = {"Connection": "close"}
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.connect()
        transport = connection.sock
        if transport is None:
            raise ConnectionError("Backend connection unavailable.")
        transport.settimeout(timeout)
        # Keep the actual socket even when HTTPConnection hands it to a close-delimited response.
        with cancel.watch(transport):
            connection.request("GET" if body is None else "POST", path, body, headers)
            with connection.getresponse() as response:
                yield response
    finally:
        connection.close()
