from __future__ import annotations

import http.client
import socket
import subprocess
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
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


class UnixClient(http.client.HTTPConnection):
    def __init__(self, path: str | Path, *, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX)
        try:
            sock.settimeout(self.timeout)
            sock.connect(str(self.path))
        except OSError:
            sock.close()
            raise
        self.sock = sock


@dataclass(frozen=True)
class Worker:
    name: str
    process: subprocess.Popen[bytes]
    endpoint: int | Path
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
            self.endpoint, path, cancel, timeout=timeout, body=body, key=self.key
        )


@contextmanager
def backend_request(
    endpoint: int | Path,
    path: str,
    cancel: Cancellation,
    *,
    timeout: float,
    body: bytes | None = None,
    key: str | None = None,
) -> Iterator[http.client.HTTPResponse]:
    cancel.check()
    # One connection and one request. No redirects or POST replay.
    connect_timeout = min(timeout, 2)
    connection = (
        UnixClient(endpoint, timeout=connect_timeout)
        if isinstance(endpoint, Path)
        else http.client.HTTPConnection(LOOPBACK, endpoint, timeout=connect_timeout)
    )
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
