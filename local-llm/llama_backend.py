from __future__ import annotations

import http.client
import json
import os
import secrets
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock

LOOPBACK = "127.0.0.1"
MAX_JSON = 1024 * 1024


@dataclass(frozen=True)
class Profile:
    executable: str
    artifact: str
    context_size: int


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


@dataclass(frozen=True)
class Worker:
    name: str
    process: subprocess.Popen[bytes]
    port: int
    key: str

    @contextmanager
    def request(
        self,
        path: str,
        cancel: Cancellation,
        *,
        timeout: float,
        body: bytes | None = None,
    ) -> Iterator[http.client.HTTPResponse]:
        cancel.check()
        # One connection and one request; http.client does not follow redirects or replay POSTs.
        connection = http.client.HTTPConnection(
            LOOPBACK, self.port, timeout=min(timeout, 2)
        )
        headers = {"Authorization": f"Bearer {self.key}", "Connection": "close"}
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
                connection.request(
                    "GET" if body is None else "POST", path, body, headers
                )
                with connection.getresponse() as response:
                    yield response
        finally:
            connection.close()


class StartupError(Exception):
    pass


class LlamaBackend:
    def __init__(self, runtime: Path) -> None:
        self.key_file = runtime / "key"
        self.worker: Worker | None = None

    def stop(self) -> int | None:
        if self.worker is None:
            return None
        process = self.worker.process
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        self.worker = None
        self.key_file.unlink(missing_ok=True)
        return process.pid

    def start(self, name: str, profile: Profile, cancel: Cancellation) -> Worker:
        cancel.check()
        if (
            self.worker
            and self.worker.name == name
            and self.worker.process.poll() is None
        ):
            return self.worker
        try:
            self.stop()
            with socket.socket() as reservation:
                reservation.bind((LOOPBACK, 0))
                port = reservation.getsockname()[1]
            cancel.check()
            key = secrets.token_hex(32)
            with os.fdopen(
                os.open(self.key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
            ) as file:
                file.write(key + "\n")
            process = subprocess.Popen(
                [
                    profile.executable,
                    "--host",
                    LOOPBACK,
                    "--port",
                    str(port),
                    "--model",
                    profile.artifact,
                    "--alias",
                    name,
                    "--ctx-size",
                    str(profile.context_size),
                    "--parallel",
                    "1",
                    "--api-key-file",
                    str(self.key_file),
                    "--no-webui",
                ],
                env={
                    key: value
                    for key, value in os.environ.items()
                    if not key.startswith("LLAMA_ARG_")
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.worker = Worker(name, process, port, key)
            self.wait_ready(self.worker, cancel)
            return self.worker
        except (Cancelled, StartupError, OSError, subprocess.SubprocessError) as exc:
            self.stop()
            self.key_file.unlink(missing_ok=True)
            if isinstance(exc, Cancelled):
                raise
            raise StartupError from exc

    @staticmethod
    def wait_ready(worker: Worker, cancel: Cancellation) -> None:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline and worker.process.poll() is None:
            cancel.check()
            try:
                with worker.request("/health", cancel, timeout=1) as health:
                    healthy = health.status == 200
                if healthy:
                    with worker.request("/v1/models", cancel, timeout=1) as response:
                        if response.status == 200:
                            body = response.read(MAX_JSON + 1)
                            catalog = (
                                json.loads(body) if len(body) <= MAX_JSON else None
                            )
                            entries = (
                                catalog.get("data")
                                if isinstance(catalog, dict)
                                else None
                            )
                            if (
                                isinstance(entries, list)
                                and len(entries) == 1
                                and isinstance(entries[0], dict)
                                and entries[0].get("id") == worker.name
                            ):
                                cancel.check()
                                return
            except (OSError, http.client.HTTPException, ValueError):
                pass
            cancel.event.wait(0.2)
        raise StartupError
