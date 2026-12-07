from __future__ import annotations

import argparse
import http.client
import json
import re
import select
import signal
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingUnixStreamServer
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Lock, Thread

from backend_process import (
    LOOPBACK,
    MAX_JSON,
    Cancellation,
    Cancelled,
    StartupError,
    UnixClient,
    Worker,
)
from llama_backend import LlamaBackend, Profile
from lm_studio_backend import (
    LMStudioBackend,
    LMStudioError,
    LMStudioModelUnavailable,
    LMStudioProfile,
    LMStudioSession,
    LMStudioUnloadUnconfirmed,
)
from mlx_backend import MLXBackend, MLXProfile
from ollama_backend import (
    ALIASES,
    MODEL_IDS,
    ModelUnavailable,
    OllamaBackend,
    OllamaProfile,
    UnloadUnconfirmed,
)

ModelProfile = Profile | OllamaProfile | LMStudioProfile | MLXProfile


def absolute_path(value: object) -> bool:
    return isinstance(value, str) and "\0" not in value and Path(value).is_absolute()


def read_lm_studio_token(path: str) -> str:
    try:
        with Path(path).open("rb") as file:
            raw = file.read(4097)
        token = raw.decode("ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise ValueError("Cannot read the LM Studio tokenFile.") from exc
    if (
        len(raw) > 4096
        or not token
        or any(not 33 <= ord(char) <= 126 for char in token)
    ):
        raise ValueError("The LM Studio tokenFile must contain one ASCII token.")
    return token


def read_config(path: Path) -> tuple[int, dict[str, ModelProfile]]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or set(config) - {"port", "models"}:
        raise ValueError("Expected a JSON configuration with port and models.")
    port, models = config.get("port", 8080), config.get("models")
    if (
        type(port) is not int
        or not 0 <= port <= 65535
        or not isinstance(models, dict)
        or not models
    ):
        raise ValueError("Configure a valid port and at least one named model.")
    profiles: dict[str, ModelProfile] = {}
    for name, profile in models.items():
        if not isinstance(profile, dict):
            raise ValueError("Each named model needs a configuration object.")
        if profile.get("backend") == "mlx-lm":
            if (
                set(profile) != {"backend", "executable", "artifact"}
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
                or name in {".", ".."}
                or not absolute_path(profile.get("executable"))
                or not absolute_path(profile.get("artifact"))
            ):
                raise ValueError(
                    "Configure an MLX-LM Python executable and local model directory; "
                    "MLX-LM uses the model's context settings."
                )
            profiles[name] = MLXProfile(
                profile["executable"], Path(profile["artifact"])
            )
            continue
        if (
            type(size := profile.get("contextSize")) is not int
            or not 1 <= size <= 2147483647
        ):
            raise ValueError("Each model needs a positive contextSize.")
        if profile.get("backend") == "lm-studio":
            if (
                set(profile)
                - {"backend", "serverPort", "model", "contextSize", "tokenFile"}
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
                or type(server_port := profile.get("serverPort")) is not int
                or not 1 <= server_port <= 65535
                or server_port == port
                or not isinstance(key := profile.get("model"), str)
                or not 1 <= len(key) <= 512
                or not key.isprintable()
                or key != key.strip()
            ):
                raise ValueError(
                    "Configure an LM Studio model key and a separate loopback serverPort."
                )
            token = None
            if "tokenFile" in profile:
                if not absolute_path(token_file := profile["tokenFile"]):
                    raise ValueError(
                        "Use an absolute path for the LM Studio tokenFile."
                    )
                token = read_lm_studio_token(token_file)
            profiles[name] = LMStudioProfile(server_port, key, size, token)
            continue
        if not absolute_path(profile.get("executable")):
            raise ValueError("llama.cpp and Ollama need an absolute executable path.")
        if (
            profile.get("backend") == "llama.cpp"
            and set(profile) == {"backend", "executable", "artifact", "contextSize"}
            and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
            and absolute_path(profile.get("artifact"))
        ):
            profiles[name] = Profile(profile["executable"], profile["artifact"], size)
        elif (
            profile.get("backend") == "ollama"
            and set(profile)
            == {"backend", "executable", "modelStore", "model", "contextSize"}
            and ALIASES.fullmatch(name)
            and absolute_path(profile.get("modelStore"))
            and isinstance(model := profile.get("model"), str)
            and MODEL_IDS.fullmatch(model)
        ):
            profiles[name] = OllamaProfile(
                profile["executable"], Path(profile["modelStore"]), model, size
            )
        else:
            raise ValueError(
                "Configure a llama.cpp, Ollama, LM Studio, or MLX-LM model."
            )
    return port, profiles


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 15
    responding = False

    def log_message(self, format: str, *args: object) -> None:
        pass

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        pass

    def send_response(self, code: int, message: str | None = None) -> None:
        self.responding = True
        super().send_response(code, message)

    def send_json(self, status: int, data: object) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> object:
        if self.headers.get_content_type() != "application/json":
            raise ApiError(
                415, "invalid_content_type", "Use Content-Type: application/json."
            )
        lengths = self.headers.get_all("Content-Length") or []
        if (
            self.headers.get_all("Transfer-Encoding")
            or len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdecimal()
        ):
            raise ApiError(
                411, "length_required", "Send JSON with a single Content-Length."
            )
        digits = lengths[0].lstrip("0") or "0"
        if len(digits) > 7 or (length := int(digits)) > MAX_JSON:
            raise ApiError(413, "request_too_large", "JSON body exceeds 1 MiB.")
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete body")
            return json.loads(raw)
        except ValueError as exc:
            raise ApiError(
                400, "invalid_json", "Expected a JSON request body."
            ) from exc

    def handle_api(self) -> None:
        self.close_connection = True
        try:
            self.dispatch()
        except Cancelled:
            return
        except ApiError as exc:
            self.api_error(exc.status, exc.code, str(exc))
        except UnloadUnconfirmed:
            self.api_error(
                503,
                "backend_stop_unconfirmed",
                "Ollama unload was not confirmed. Retry stop.",
            )
        except LMStudioUnloadUnconfirmed as exc:
            self.api_error(503, "backend_stop_unconfirmed", str(exc))
        except (OSError, http.client.HTTPException):
            self.api_error(
                502,
                "backend_unavailable",
                "Completion interrupted or backend unavailable.",
            )

    def dispatch(self) -> None:
        raise ApiError(404, "not_found", "Unknown API endpoint.")

    def api_error(self, status: int, code: str, message: str) -> None:
        if not self.responding:
            with suppress(OSError):
                self.send_json(
                    status,
                    {
                        "error": {
                            "code": code,
                            "message": message,
                            "type": "invalid_request_error"
                            if status < 500
                            else "server_error",
                        }
                    },
                )

    do_GET = do_POST = handle_api


class PublicServer(ThreadingHTTPServer):
    def __init__(self, port: int, handler: type[Handler]) -> None:
        self._slots = BoundedSemaphore(32)
        super().__init__((LOOPBACK, port), handler)

    def verify_request(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
    ) -> bool:
        return self._slots.acquire(blocking=False)

    def process_request_thread(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
    ) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class Service:
    def __init__(
        self, profiles: dict[str, ModelProfile], runtime: Path, stopped: Event
    ) -> None:
        self.profiles = profiles
        self.llama = LlamaBackend(runtime)
        self.ollama = OllamaBackend(runtime)
        self.lm_studio = LMStudioBackend()
        self.mlx = MLXBackend(runtime)
        self.backend: (
            LlamaBackend | OllamaBackend | LMStudioBackend | MLXBackend | None
        ) = None
        self.lock = Lock()
        self.stopped = stopped

    @contextmanager
    def operation(self, client: socket.socket) -> Iterator[Cancellation]:
        if not self.lock.acquire(blocking=False):
            raise ApiError(
                503, "server_busy", "The server is handling another model operation."
            )
        if self.stopped.is_set():
            self.lock.release()
            raise Cancelled
        cancel, done = Cancellation(), Event()
        deadline = time.monotonic() + 600

        def watch_client() -> None:
            # Requests use one connection each. After the body, read activity means the peer
            # closed or sent data for an unsupported second request. Never consume a pipelined body.
            try:
                while not done.is_set():
                    if (
                        self.stopped.is_set()
                        or time.monotonic() >= deadline
                        or select.select([client], [], [], 0.1)[0]
                    ):
                        cancel.cancel()
                        return
            except OSError:
                cancel.cancel()

        watcher = Thread(target=watch_client)
        watcher.start()
        try:
            yield cancel
        finally:
            done.set()
            self.lock.release()
            watcher.join()

    def stop(self) -> int | None:
        if self.backend is None:
            return None
        pid = self.backend.stop()
        self.backend = None
        return pid

    def shutdown(self) -> None:
        if self.backend is self.ollama:
            self.ollama.shutdown()
        else:
            self.stop()

    def start(self, name: object, cancel: Cancellation) -> Worker | LMStudioSession:
        if not isinstance(name, str) or name not in self.profiles:
            raise ApiError(
                404, "model_not_found", "The requested model is not configured."
            )
        profile = self.profiles[name]
        if isinstance(profile, LMStudioProfile):
            backend = self.lm_studio
        elif isinstance(profile, OllamaProfile):
            backend = self.ollama
        elif isinstance(profile, MLXProfile):
            backend = self.mlx
        else:
            backend = self.llama
        if self.backend is not backend:
            self.stop()
            self.backend = backend
        try:
            if isinstance(profile, LMStudioProfile):
                return self.lm_studio.start(name, profile, cancel)
            if isinstance(profile, OllamaProfile):
                return self.ollama.start(name, profile, cancel)
            if isinstance(profile, MLXProfile):
                return self.mlx.start(name, profile, cancel)
            return self.llama.start(name, profile, cancel)
        except LMStudioModelUnavailable as exc:
            raise ApiError(404, "model_unavailable", str(exc)) from exc
        except LMStudioError as exc:
            raise ApiError(503, "backend_start_failed", str(exc)) from exc
        except ModelUnavailable as exc:
            raise ApiError(
                404,
                "model_unavailable",
                "The configured Ollama model is not available locally.",
            ) from exc
        except StartupError as exc:
            raise ApiError(
                503,
                "backend_start_failed",
                "The backend could not start or did not report the configured model ready.",
            ) from exc


def validate_chat(data: object) -> dict:
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("model"), str)
        or not data["model"]
    ):
        raise ApiError(400, "invalid_chat", "Provide a model name and text messages.")
    messages = data.get("messages")
    if (
        not isinstance(messages, list)
        or not messages
        or not all(
            isinstance(message, dict)
            and set(message) == {"role", "content"}
            and message["role"] in ("system", "user", "assistant")
            and isinstance(message["content"], str)
            for message in messages
        )
    ):
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, user, or assistant roles.",
        )
    if set(data) - {
        "model",
        "messages",
        "stream",
        "max_tokens",
        "temperature",
        "top_p",
    }:
        raise ApiError(
            400,
            "unsupported_option",
            "This server supports only model, messages, stream, max_tokens, temperature, and top_p.",
        )
    if (
        type(data.get("stream", False)) is not bool
        or (
            "max_tokens" in data
            and (
                type(data["max_tokens"]) is not int
                or not 1 <= data["max_tokens"] <= 2147483647
            )
        )
        or any(
            key in data
            and (type(data[key]) not in (int, float) or not 0 <= data[key] <= maximum)
            for key, maximum in (("temperature", 2), ("top_p", 1))
        )
    ):
        raise ApiError(
            400,
            "invalid_option",
            "Check the types and ranges of the completion options.",
        )
    return data


def serve(path: Path) -> None:
    port, profiles = read_config(path)
    stopped = Event()

    class Inference(Handler):
        def dispatch(self) -> None:
            hosts = [f"{name}:{server.server_port}" for name in (LOOPBACK, "localhost")]
            if server.server_port == 80:
                hosts.extend((LOOPBACK, "localhost"))
            host = self.headers.get_all("Host")
            if (
                not host
                or len(host) != 1
                or host[0] not in hosts
                or "Origin" in self.headers
            ):
                raise ApiError(
                    403, "local_only", "Use the loopback API from a local client."
                )
            if self.command == "GET" and self.path == "/v1/models":
                self.send_json(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {
                                "id": name,
                                "object": "model",
                                "created": 0,
                                "owned_by": "local",
                            }
                            for name in profiles
                        ],
                    },
                )
            elif self.command == "POST" and self.path == "/v1/chat/completions":
                body = validate_chat(self.read_json())
                with service.operation(self.connection) as cancel:
                    worker = service.start(body["model"], cancel)
                    with worker.request(
                        self.path, cancel, timeout=600, body=json.dumps(body).encode()
                    ) as response:
                        if response.status != 200:
                            # Upstream 421 describes this connection; some downstream clients replay it automatically.
                            status = (
                                response.status
                                if 400 <= response.status < 500
                                and response.status != 421
                                else 502
                            )
                            raise ApiError(
                                status,
                                "backend_rejected_request",
                                "The backend did not accept the completion request.",
                            )
                        media = (
                            "text/event-stream"
                            if body.get("stream")
                            else "application/json"
                        )
                        if response.headers.get_content_type() != media:
                            raise ApiError(
                                502,
                                "backend_unavailable",
                                "Unexpected backend response type.",
                            )
                        self.send_response(200)
                        self.send_header("Content-Type", media)
                        self.send_header("Transfer-Encoding", "chunked")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        while chunk := response.read1(65536):
                            self.wfile.write(
                                f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n"
                            )
                        cancel.check()
                        if response.length not in (None, 0):
                            raise http.client.IncompleteRead(b"")
                self.wfile.write(b"0\r\n\r\n")
            else:
                super().dispatch()

    class Operator(Handler):
        def dispatch(self) -> None:
            if self.command == "POST" and self.path == "/start":
                body = self.read_json()
                name = body.get("model") if isinstance(body, dict) else None
                with service.operation(self.connection) as cancel:
                    worker = service.start(name, cancel)
                    pid = worker.process.pid if isinstance(worker, Worker) else None
            elif self.command == "POST" and self.path == "/stop":
                self.read_json()
                with service.operation(self.connection):
                    pid = service.stop()
            else:
                super().dispatch()
                return
            self.send_json(200, {"pid": pid})

    with (
        TemporaryDirectory(prefix="llm-") as directory,
        PublicServer(port, Inference) as server,
    ):
        runtime = Path(directory)
        control_socket = str(runtime / "ctl")
        if len(control_socket.encode()) > 103:
            raise ValueError("Use a shorter TMPDIR for the control socket.")
        service = Service(profiles, runtime, stopped)
        with ThreadingUnixStreamServer(control_socket, Operator) as operator:
            operator.daemon_threads = True
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *_: stopped.set())
            listeners = (server, operator)
            threads = [
                Thread(target=listener.serve_forever, kwargs={"poll_interval": 0.1})
                for listener in listeners
            ]
            for thread in threads:
                thread.start()
            try:
                print(
                    json.dumps(
                        {
                            "url": f"http://{LOOPBACK}:{server.server_port}/v1",
                            "controlSocket": control_socket,
                        }
                    ),
                    flush=True,
                )
                stopped.wait()
            finally:
                stopped.set()
                for listener in listeners:
                    listener.shutdown()
                for thread in threads:
                    thread.join()
                with service.lock:
                    service.shutdown()


def control(command: str, path: str, model: str | None) -> None:
    connection = UnixClient(path, timeout=190)
    try:
        connection.request(
            "POST",
            f"/{command}",
            json.dumps({"model": model}),
            {"Content-Type": "application/json"},
        )
        with connection.getresponse() as response:
            data = json.loads(response.read(MAX_JSON))
            if response.status != 200:
                raise ValueError(data["error"]["message"])
            print(json.dumps(data))
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve").add_argument("config", type=Path)
    start = commands.add_parser("start")
    start.add_argument("control_socket")
    start.add_argument("model")
    commands.add_parser("stop").add_argument("control_socket")
    args = parser.parse_args()
    try:
        if args.command == "serve":
            serve(args.config)
        else:
            control(args.command, args.control_socket, getattr(args, "model", None))
    except (ValueError, OSError, http.client.HTTPException) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
