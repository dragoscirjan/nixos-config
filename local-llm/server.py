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
from llama_backend import DRAFT_REQUIRED_SPEC_TYPES, SPEC_TYPES, LlamaBackend, Profile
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


HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def read_server_settings(
    path: Path,
) -> tuple[int, dict[str, ModelProfile], tuple[str, ...]]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or set(config) - {"port", "models", "allowedHosts"}:
        raise ValueError("Expected a JSON configuration with port and models.")
    port, models = config.get("port", 8080), config.get("models")
    if (
        type(port) is not int
        or not 0 <= port <= 65535
        or not isinstance(models, dict)
        or not models
    ):
        raise ValueError("Configure a valid port and at least one named model.")
    raw_hosts = config.get("allowedHosts", [])
    if not isinstance(raw_hosts, list) or not all(
        isinstance(host, str) and HOSTNAME_RE.fullmatch(host) for host in raw_hosts
    ):
        raise ValueError("allowedHosts must be a list of valid hostnames.")
    allowed_hosts = tuple(raw_hosts)
    profiles: dict[str, ModelProfile] = {}
    for name, profile in models.items():
        if not isinstance(profile, dict):
            raise ValueError("Each named model needs a configuration object.")
        if profile.get("backend") == "mlx-lm":
            allowed_mlx = {
                "backend",
                "executable",
                "artifact",
                "draftArtifact",
                "draftMaxTokens",
            }
            draft_raw = profile.get("draftArtifact")
            draft_tokens = profile.get("draftMaxTokens")
            if (
                set(profile) - allowed_mlx
                or not {"backend", "executable", "artifact"}.issubset(profile)
                or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
                or name in {".", ".."}
                or not absolute_path(profile.get("executable"))
                or not absolute_path(profile.get("artifact"))
                or (draft_raw is not None and not absolute_path(draft_raw))
                or (
                    draft_tokens is not None
                    and (
                        draft_raw is None
                        or type(draft_tokens) is not int
                        or not 1 <= draft_tokens <= 64
                    )
                )
            ):
                raise ValueError(
                    "Configure an MLX-LM Python executable and local model directory; "
                    "MLX-LM uses the model's context settings."
                )
            profiles[name] = MLXProfile(
                profile["executable"],
                Path(profile["artifact"]),
                Path(draft_raw) if draft_raw is not None else None,
                draft_tokens,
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
            and {"backend", "executable", "artifact", "contextSize"}.issubset(profile)
            and not (
                set(profile)
                - {
                    "backend",
                    "executable",
                    "artifact",
                    "contextSize",
                    "specType",
                    "draftArtifact",
                    "draftMaxTokens",
                }
            )
            and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
            and absolute_path(profile.get("artifact"))
        ):
            spec_type = profile.get("specType")
            draft_artifact = profile.get("draftArtifact")
            draft_tokens = profile.get("draftMaxTokens")
            if spec_type is not None and spec_type not in SPEC_TYPES:
                raise ValueError("Unsupported llama.cpp specType.")
            if draft_artifact is not None and not absolute_path(draft_artifact):
                raise ValueError("llama.cpp draftArtifact must be an absolute path.")
            if spec_type in DRAFT_REQUIRED_SPEC_TYPES and draft_artifact is None:
                raise ValueError(
                    f"llama.cpp specType '{spec_type}' requires draftArtifact."
                )
            if (
                spec_type is not None
                and spec_type.startswith("ngram-")
                and draft_artifact is not None
            ):
                raise ValueError(
                    f"llama.cpp specType '{spec_type}' does not use a draftArtifact."
                )
            if draft_artifact is not None and spec_type is None:
                spec_type = "draft-simple"
            if draft_tokens is not None and (
                type(draft_tokens) is not int or not 1 <= draft_tokens <= 64
            ):
                raise ValueError("draftMaxTokens must be an integer between 1 and 64.")
            profiles[name] = Profile(
                profile["executable"],
                profile["artifact"],
                size,
                spec_type,
                draft_artifact,
                draft_tokens,
            )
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
    return port, profiles, allowed_hosts


def read_config(path: Path) -> tuple[int, dict[str, ModelProfile]]:
    port, profiles, _ = read_server_settings(path)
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
            base = "The backend could not start or did not report the configured model ready."
            detail = str(exc).strip()
            raise ApiError(
                503,
                "backend_start_failed",
                f"{base} ({detail})" if detail else base,
            ) from exc


def _normalize_message(message: object) -> dict[str, str]:
    if not isinstance(message, dict) or set(message) - {"role", "content", "name"}:
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, developer, user, or assistant roles.",
        )
    role = message.get("role")
    if role not in ("system", "developer", "user", "assistant"):
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, developer, user, or assistant roles.",
        )
    if "name" in message and message["name"] is not None:
        if not isinstance(message["name"], str) or len(message["name"]) > 256:
            raise ApiError(400, "invalid_chat", "Message name must be a short string.")
    content = message.get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list) and content:
        parts: list[str] = []
        for part in content:
            if not isinstance(part, dict) or not isinstance(part.get("type"), str):
                raise ApiError(400, "invalid_chat", "Invalid message content part.")
            if part["type"] != "text":
                raise ApiError(
                    400,
                    "unsupported_option",
                    "This server supports text message content only.",
                )
            if set(part) != {"type", "text"} or not isinstance(part.get("text"), str):
                raise ApiError(400, "invalid_chat", "Invalid text content part.")
            parts.append(part["text"])
        text = "".join(parts)
    else:
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, developer, user, or assistant roles.",
        )
    normalized_role = "system" if role == "developer" else role
    return {"role": normalized_role, "content": text}


def validate_chat(data: object) -> dict:
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("model"), str)
        or not data["model"]
    ):
        raise ApiError(400, "invalid_chat", "Provide a model name and text messages.")
    messages = data.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, developer, user, or assistant roles.",
        )
    normalized_messages = [_normalize_message(message) for message in messages]
    allowed_keys = {
        "model",
        "messages",
        "stream",
        "max_tokens",
        "max_completion_tokens",
        "temperature",
        "top_p",
        "stop",
        "frequency_penalty",
        "presence_penalty",
        "seed",
        "n",
        "user",
        "stream_options",
    }
    if set(data) - allowed_keys:
        raise ApiError(
            400,
            "unsupported_option",
            "Unsupported chat completion option.",
        )

    stream = data.get("stream", False)
    if stream is None:
        stream = False
    if type(stream) is not bool:
        raise ApiError(
            400,
            "invalid_option",
            "Check the types and ranges of the completion options.",
        )

    cleaned: dict[str, object] = {
        "model": data["model"],
        "messages": normalized_messages,
    }
    if "stream" in data and data["stream"] is not None:
        cleaned["stream"] = stream

    max_tokens = data.get("max_tokens")
    max_completion_tokens = data.get("max_completion_tokens")
    if max_tokens is not None and max_completion_tokens is not None:
        raise ApiError(
            400,
            "invalid_option",
            "Provide either max_tokens or max_completion_tokens, not both.",
        )
    token_limit = max_tokens if max_tokens is not None else max_completion_tokens
    if token_limit is not None:
        if type(token_limit) is not int or not 1 <= token_limit <= 2147483647:
            raise ApiError(
                400,
                "invalid_option",
                "Check the types and ranges of the completion options.",
            )
        cleaned["max_tokens"] = token_limit

    for key, minimum, maximum in (
        ("temperature", 0, 2),
        ("top_p", 0, 1),
        ("frequency_penalty", -2, 2),
        ("presence_penalty", -2, 2),
    ):
        if key in data and data[key] is not None:
            value = data[key]
            if type(value) not in (int, float) or not minimum <= value <= maximum:
                raise ApiError(
                    400,
                    "invalid_option",
                    "Check the types and ranges of the completion options.",
                )
            cleaned[key] = value

    if "stop" in data and data["stop"] is not None:
        stop = data["stop"]
        if isinstance(stop, str) and len(stop) <= 256:
            cleaned["stop"] = stop
        elif (
            isinstance(stop, list)
            and 1 <= len(stop) <= 4
            and all(isinstance(item, str) and len(item) <= 256 for item in stop)
        ):
            cleaned["stop"] = stop
        else:
            raise ApiError(
                400,
                "invalid_option",
                "stop must be a string or a list of up to 4 strings.",
            )

    if "seed" in data and data["seed"] is not None:
        if type(data["seed"]) is not int:
            raise ApiError(400, "invalid_option", "seed must be an integer.")
        cleaned["seed"] = data["seed"]

    if "n" in data and data["n"] is not None:
        if type(data["n"]) is not int or data["n"] < 1:
            raise ApiError(400, "invalid_option", "n must be a positive integer.")
        if data["n"] != 1:
            raise ApiError(400, "unsupported_option", "Only n=1 is supported.")

    if "user" in data and data["user"] is not None:
        if not isinstance(data["user"], str) or len(data["user"]) > 256:
            raise ApiError(400, "invalid_option", "user must be a short string.")

    if "stream_options" in data and data["stream_options"] is not None:
        opts = data["stream_options"]
        if not stream:
            raise ApiError(
                400, "invalid_option", "stream_options requires stream=true."
            )
        if (
            not isinstance(opts, dict)
            or set(opts) - {"include_usage"}
            or any(type(v) is not bool for v in opts.values())
        ):
            raise ApiError(400, "invalid_option", "Invalid stream_options.")
        cleaned["stream_options"] = opts

    return cleaned


def serve(path: Path) -> None:
    port, profiles, allowed_hosts = read_server_settings(path)
    stopped = Event()
    permitted_names = (LOOPBACK, "localhost", *allowed_hosts)

    class Inference(Handler):
        def dispatch(self) -> None:
            hosts = [f"{name}:{server.server_port}" for name in permitted_names]
            if server.server_port == 80:
                hosts.extend(permitted_names)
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
