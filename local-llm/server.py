from __future__ import annotations

import argparse
import hmac
import http.client
import ipaddress
import json
import re
import select
import signal
import socket
import ssl
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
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
from llama_backend import LlamaBackend, Profile, validate_speculative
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


def read_ascii_token(path: str, *, label: str) -> str:
    try:
        with Path(path).open("rb") as file:
            raw = file.read(4097)
        token = raw.decode("ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"Cannot read the {label}.") from exc
    if (
        len(raw) > 4096
        or not token
        or any(not 33 <= ord(char) <= 126 for char in token)
    ):
        raise ValueError(f"The {label} must contain one ASCII token.")
    return token


def read_lm_studio_token(path: str) -> str:
    return read_ascii_token(path, label="LM Studio tokenFile")


@dataclass(frozen=True)
class TlsConfig:
    cert_file: Path
    key_file: Path


@dataclass(frozen=True)
class ServerSettings:
    port: int
    profiles: dict[str, ModelProfile]
    allowed_hosts: tuple[str, ...] = ()
    bind: str = LOOPBACK
    api_key: str | None = field(default=None, repr=False)
    tls: TlsConfig | None = None


HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
ALIAS_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _is_valid_alias(name: object) -> bool:
    return (
        isinstance(name, str)
        and bool(ALIAS_RE.fullmatch(name))
        and name not in {".", ".."}
    )


def _parse_mlx_profile(name: object, profile: dict[str, object]) -> MLXProfile:
    allowed = {"backend", "executable", "artifact", "draftArtifact", "draftMaxTokens"}
    draft_raw = profile.get("draftArtifact")
    draft_tokens = profile.get("draftMaxTokens")
    if (
        set(profile) - allowed
        or not {"backend", "executable", "artifact"}.issubset(profile)
        or not _is_valid_alias(name)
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
    executable = str(profile["executable"])
    artifact = Path(str(profile["artifact"]))
    draft_path = Path(str(draft_raw)) if draft_raw is not None else None
    return MLXProfile(executable, artifact, draft_path, draft_tokens)


def _parse_lm_studio_profile(
    name: object, profile: dict[str, object], port: int, context_size: int
) -> LMStudioProfile:
    allowed = {"backend", "serverPort", "model", "contextSize", "tokenFile"}
    if (
        set(profile) - allowed
        or not _is_valid_alias(name)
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
        token_file = profile["tokenFile"]
        if not absolute_path(token_file):
            raise ValueError("Use an absolute path for the LM Studio tokenFile.")
        token = read_lm_studio_token(str(token_file))
    return LMStudioProfile(server_port, key, context_size, token)


def _parse_llama_profile(
    name: object, profile: dict[str, object], context_size: int
) -> Profile:
    allowed = {
        "backend",
        "executable",
        "artifact",
        "contextSize",
        "specType",
        "draftArtifact",
        "draftMaxTokens",
    }
    if (
        not {"backend", "executable", "artifact", "contextSize"}.issubset(profile)
        or set(profile) - allowed
        or not _is_valid_alias(name)
        or not absolute_path(profile.get("artifact"))
    ):
        raise ValueError("Configure a llama.cpp, Ollama, LM Studio, or MLX-LM model.")
    spec_type, draft_artifact, draft_tokens = validate_speculative(
        profile.get("specType"),
        profile.get("draftArtifact"),
        profile.get("draftMaxTokens"),
        require_absolute_draft=True,
    )
    return Profile(
        str(profile["executable"]),
        str(profile["artifact"]),
        context_size,
        spec_type,
        draft_artifact,
        draft_tokens,
    )


def _parse_ollama_profile(
    name: object, profile: dict[str, object], context_size: int
) -> OllamaProfile:
    required = {"backend", "executable", "modelStore", "model", "contextSize"}
    if (
        set(profile) != required
        or not isinstance(name, str)
        or not ALIASES.fullmatch(name)
        or not absolute_path(profile.get("modelStore"))
        or not isinstance(model := profile.get("model"), str)
        or not MODEL_IDS.fullmatch(model)
    ):
        raise ValueError("Configure a llama.cpp, Ollama, LM Studio, or MLX-LM model.")
    return OllamaProfile(
        str(profile["executable"]),
        Path(str(profile["modelStore"])),
        model,
        context_size,
    )


def _parse_profile(name: object, profile: object, port: int) -> ModelProfile:
    if not isinstance(profile, dict):
        raise ValueError("Each named model needs a configuration object.")
    backend = profile.get("backend")
    if backend == "mlx-lm":
        return _parse_mlx_profile(name, profile)
    context_size = profile.get("contextSize")
    if type(context_size) is not int or not 1 <= context_size <= 2147483647:
        raise ValueError("Each model needs a positive contextSize.")
    if backend == "lm-studio":
        return _parse_lm_studio_profile(name, profile, port, context_size)
    if not absolute_path(profile.get("executable")):
        raise ValueError("llama.cpp and Ollama need an absolute executable path.")
    if backend == "llama.cpp":
        return _parse_llama_profile(name, profile, context_size)
    if backend == "ollama":
        return _parse_ollama_profile(name, profile, context_size)
    raise ValueError("Configure a llama.cpp, Ollama, LM Studio, or MLX-LM model.")


def _parse_tls_config(raw: object) -> TlsConfig | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"certFile", "keyFile"}:
        raise ValueError("tls must be an object with certFile and keyFile.")
    cert_raw, key_raw = raw.get("certFile"), raw.get("keyFile")
    if not absolute_path(cert_raw) or not absolute_path(key_raw):
        raise ValueError("Use absolute paths for tls.certFile and tls.keyFile.")
    cert_path, key_path = Path(str(cert_raw)), Path(str(key_raw))
    if not cert_path.is_file() or not key_path.is_file():
        raise ValueError("Configured TLS certFile and keyFile must exist.")
    return TlsConfig(cert_path, key_path)


def read_server_config(path: Path) -> ServerSettings:
    config = json.loads(path.read_text(encoding="utf-8"))
    allowed_top = {"port", "models", "allowedHosts", "bind", "apiKeyFile", "tls"}
    if not isinstance(config, dict) or set(config) - allowed_top:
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

    bind_raw = config.get("bind", LOOPBACK)
    if not isinstance(bind_raw, str):
        raise ValueError("bind must be a valid IP address string.")
    try:
        bind_ip = ipaddress.ip_address(bind_raw)
    except ValueError as exc:
        raise ValueError("bind must be a valid IP address string.") from exc

    api_key: str | None = None
    if (key_file := config.get("apiKeyFile")) is not None:
        if not absolute_path(key_file):
            raise ValueError("Use an absolute path for apiKeyFile.")
        api_key = read_ascii_token(str(key_file), label="API key file")
    if not bind_ip.is_loopback and api_key is None:
        raise ValueError("Non-loopback bind requires apiKeyFile.")

    tls = _parse_tls_config(config.get("tls"))
    profiles = {
        name: _parse_profile(name, profile, port) for name, profile in models.items()
    }
    return ServerSettings(
        port=port,
        profiles=profiles,
        allowed_hosts=tuple(raw_hosts),
        bind=str(bind_ip),
        api_key=api_key,
        tls=tls,
    )


def read_server_settings(
    path: Path,
) -> tuple[int, dict[str, ModelProfile], tuple[str, ...]]:
    settings = read_server_config(path)
    return settings.port, settings.profiles, settings.allowed_hosts


def read_config(path: Path) -> tuple[int, dict[str, ModelProfile]]:
    settings = read_server_config(path)
    return settings.port, settings.profiles


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.headers = headers or {}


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

    def send_json(
        self, status: int, data: object, *, headers: dict[str, str] | None = None
    ) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        for header_name, header_val in (headers or {}).items():
            self.send_header(header_name, header_val)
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
            self.api_error(exc.status, exc.code, str(exc), headers=exc.headers)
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

    def api_error(
        self,
        status: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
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
                    headers=headers,
                )

    do_GET = do_POST = handle_api


class PublicServer(ThreadingHTTPServer):
    def __init__(
        self,
        bind: str,
        port: int,
        handler: type[Handler],
        *,
        tls: TlsConfig | None = None,
    ) -> None:
        self._slots = BoundedSemaphore(32)
        self.address_family = (
            socket.AF_INET6
            if ipaddress.ip_address(bind).version == 6
            else socket.AF_INET
        )
        super().__init__((bind, port), handler)
        if tls is not None:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(certfile=str(tls.cert_file), keyfile=str(tls.key_file))
            self.socket = ctx.wrap_socket(self.socket, server_side=True)

    def handle_error(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
    ) -> None:
        pass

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

    def _switch_backend(
        self, backend: LlamaBackend | OllamaBackend | LMStudioBackend | MLXBackend
    ) -> None:
        if self.backend is not backend:
            self.stop()
            self.backend = backend

    def start(self, name: object, cancel: Cancellation) -> Worker | LMStudioSession:
        if not isinstance(name, str) or name not in self.profiles:
            raise ApiError(
                404, "model_not_found", "The requested model is not configured."
            )
        profile = self.profiles[name]
        try:
            if isinstance(profile, LMStudioProfile):
                self._switch_backend(self.lm_studio)
                return self.lm_studio.start(name, profile, cancel)
            if isinstance(profile, OllamaProfile):
                self._switch_backend(self.ollama)
                return self.ollama.start(name, profile, cancel)
            if isinstance(profile, MLXProfile):
                self._switch_backend(self.mlx)
                return self.mlx.start(name, profile, cancel)
            self._switch_backend(self.llama)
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


def _normalize_text_content(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content:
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
        return "".join(parts)
    raise ApiError(
        400,
        "invalid_chat",
        "Use text messages with system, developer, user, assistant, or tool roles.",
    )


def _validate_tool_calls(tool_calls: object) -> list[dict[str, object]]:
    if not isinstance(tool_calls, list) or not 1 <= len(tool_calls) <= 128:
        raise ApiError(400, "invalid_chat", "tool_calls must be a non-empty list.")
    normalized: list[dict[str, object]] = []
    for call in tool_calls:
        if not isinstance(call, dict) or set(call) - {"id", "type", "function"}:
            raise ApiError(400, "invalid_chat", "Invalid assistant tool_calls entry.")
        call_id = call.get("id")
        fn = call.get("function")
        if (
            not isinstance(call_id, str)
            or not 1 <= len(call_id) <= 256
            or call.get("type") != "function"
            or not isinstance(fn, dict)
            or set(fn) - {"name", "arguments"}
            or not isinstance(fn.get("name"), str)
            or not 1 <= len(fn["name"]) <= 256
            or not isinstance(fn.get("arguments"), str)
        ):
            raise ApiError(400, "invalid_chat", "Invalid assistant tool_calls entry.")
        normalized.append(
            {
                "id": call_id,
                "type": "function",
                "function": {"name": fn["name"], "arguments": fn["arguments"]},
            }
        )
    return normalized


def _normalize_message(message: object) -> dict[str, object]:
    if not isinstance(message, dict):
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, developer, user, assistant, or tool roles.",
        )
    role = message.get("role")
    if role not in ("system", "developer", "user", "assistant", "tool"):
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, developer, user, assistant, or tool roles.",
        )
    allowed_fields = {"role", "content", "name"}
    if role == "assistant":
        allowed_fields.add("tool_calls")
    elif role == "tool":
        allowed_fields.add("tool_call_id")
    if set(message) - allowed_fields:
        raise ApiError(
            400,
            "invalid_chat",
            "Use text messages with system, developer, user, assistant, or tool roles.",
        )
    name = message.get("name")
    if name is not None and (not isinstance(name, str) or len(name) > 256):
        raise ApiError(400, "invalid_chat", "Message name must be a short string.")

    if role == "tool":
        tool_call_id = message.get("tool_call_id")
        if not isinstance(tool_call_id, str) or not 1 <= len(tool_call_id) <= 256:
            raise ApiError(
                400, "invalid_chat", "Tool messages require a valid tool_call_id."
            )
        result: dict[str, object] = {
            "role": "tool",
            "tool_call_id": tool_call_id,
            "content": _normalize_text_content(message.get("content")),
        }
        if name is not None:
            result["name"] = name
        return result

    normalized_role = "system" if role == "developer" else role
    raw_calls = message.get("tool_calls")
    if role == "assistant" and raw_calls is not None:
        calls = _validate_tool_calls(raw_calls)
        content_raw = message.get("content")
        content_val: str | None = (
            None if content_raw is None else _normalize_text_content(content_raw)
        )
        return {"role": "assistant", "content": content_val, "tool_calls": calls}

    return {
        "role": normalized_role,
        "content": _normalize_text_content(message.get("content")),
    }


def _validate_tools(tools: object) -> list[dict[str, object]]:
    if not isinstance(tools, list) or len(tools) > 128:
        raise ApiError(
            400, "invalid_option", "tools must be a list of up to 128 tool definitions."
        )
    validated: list[dict[str, object]] = []
    for item in tools:
        if not isinstance(item, dict) or set(item) - {"type", "function"}:
            raise ApiError(400, "invalid_option", "Invalid tool definition.")
        if item.get("type") != "function":
            raise ApiError(
                400, "unsupported_option", "Only function tools are supported."
            )
        fn = item.get("function")
        if (
            not isinstance(fn, dict)
            or set(fn) - {"name", "description", "parameters", "strict"}
            or not isinstance(fn.get("name"), str)
            or not 1 <= len(fn["name"]) <= 256
        ):
            raise ApiError(400, "invalid_option", "Invalid function tool definition.")
        if "description" in fn and fn["description"] is not None:
            if not isinstance(fn["description"], str):
                raise ApiError(
                    400, "invalid_option", "Tool description must be a string."
                )
        if "parameters" in fn and fn["parameters"] is not None:
            if not isinstance(fn["parameters"], dict):
                raise ApiError(
                    400, "invalid_option", "Tool parameters must be a JSON object."
                )
        if "strict" in fn and fn["strict"] is not None:
            if type(fn["strict"]) is not bool:
                raise ApiError(400, "invalid_option", "Tool strict must be a boolean.")
        validated.append(item)
    return validated


def _validate_tool_choice(choice: object) -> object:
    if isinstance(choice, str):
        if choice in ("none", "auto", "required"):
            return choice
        raise ApiError(
            400,
            "invalid_option",
            "tool_choice must be 'none', 'auto', 'required', or a function selector.",
        )
    if (
        isinstance(choice, dict)
        and set(choice) == {"type", "function"}
        and choice.get("type") == "function"
        and isinstance(fn := choice.get("function"), dict)
        and set(fn) == {"name"}
        and isinstance(fn.get("name"), str)
        and 1 <= len(fn["name"]) <= 256
    ):
        return choice
    raise ApiError(
        400,
        "invalid_option",
        "tool_choice must be 'none', 'auto', 'required', or a function selector.",
    )


_ALLOWED_CHAT_KEYS = frozenset(
    {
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
        "tools",
        "tool_choice",
        "parallel_tool_calls",
    }
)
_NUMERIC_CHAT_RANGES = (
    ("temperature", 0, 2),
    ("top_p", 0, 1),
    ("frequency_penalty", -2, 2),
    ("presence_penalty", -2, 2),
)


def _validate_stop_option(stop: object) -> str | list[str]:
    if isinstance(stop, str) and len(stop) <= 256:
        return stop
    if (
        isinstance(stop, list)
        and 1 <= len(stop) <= 4
        and all(isinstance(item, str) and len(item) <= 256 for item in stop)
    ):
        return stop
    raise ApiError(
        400, "invalid_option", "stop must be a string or a list of up to 4 strings."
    )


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
    if set(data) - _ALLOWED_CHAT_KEYS:
        raise ApiError(
            400,
            "unsupported_option",
            "Unsupported chat completion option.",
        )

    stream = False if data.get("stream") is None else data["stream"]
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

    for key, minimum, maximum in _NUMERIC_CHAT_RANGES:
        value = data.get(key)
        if value is not None:
            if type(value) not in (int, float) or not minimum <= value <= maximum:
                raise ApiError(
                    400,
                    "invalid_option",
                    "Check the types and ranges of the completion options.",
                )
            cleaned[key] = value

    if (stop := data.get("stop")) is not None:
        cleaned["stop"] = _validate_stop_option(stop)

    if (seed := data.get("seed")) is not None:
        if type(seed) is not int:
            raise ApiError(400, "invalid_option", "seed must be an integer.")
        cleaned["seed"] = seed

    if (n := data.get("n")) is not None:
        if type(n) is not int or n < 1:
            raise ApiError(400, "invalid_option", "n must be a positive integer.")
        if n != 1:
            raise ApiError(400, "unsupported_option", "Only n=1 is supported.")

    if (user := data.get("user")) is not None:
        if not isinstance(user, str) or len(user) > 256:
            raise ApiError(400, "invalid_option", "user must be a short string.")

    if (opts := data.get("stream_options")) is not None:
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

    if (tools := data.get("tools")) is not None:
        cleaned["tools"] = _validate_tools(tools)

    if (tool_choice := data.get("tool_choice")) is not None:
        cleaned["tool_choice"] = _validate_tool_choice(tool_choice)

    if (parallel_tools := data.get("parallel_tool_calls")) is not None:
        if type(parallel_tools) is not bool:
            raise ApiError(
                400, "invalid_option", "parallel_tool_calls must be a boolean."
            )
        cleaned["parallel_tool_calls"] = parallel_tools

    return cleaned


def serve(path: Path) -> None:
    settings = read_server_config(path)
    port = settings.port
    profiles = settings.profiles
    stopped = Event()
    permitted_names = (LOOPBACK, "localhost", *settings.allowed_hosts)
    scheme = "https" if settings.tls is not None else "http"
    default_port = 443 if settings.tls is not None else 80

    class Inference(Handler):
        def _authorize(self) -> None:
            host = self.headers.get_all("Host")
            if not host or len(host) != 1 or "Origin" in self.headers:
                raise ApiError(
                    403, "local_only", "Use the API from a non-browser client."
                )
            if settings.api_key is not None:
                auth_headers = self.headers.get_all("Authorization") or []
                token = (
                    auth_headers[0][7:]
                    if len(auth_headers) == 1 and auth_headers[0].startswith("Bearer ")
                    else ""
                )
                if not token or not hmac.compare_digest(token, settings.api_key):
                    raise ApiError(
                        401,
                        "invalid_api_key",
                        "Provide a valid Authorization: Bearer API key.",
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                return
            hosts = [f"{name}:{server.server_port}" for name in permitted_names]
            if server.server_port == default_port:
                hosts.extend(permitted_names)
            if host[0] not in hosts:
                raise ApiError(
                    403, "local_only", "Use the loopback API from a local client."
                )

        def dispatch(self) -> None:
            self._authorize()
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
        PublicServer(settings.bind, port, Inference, tls=settings.tls) as server,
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
                display_host = (
                    f"[{settings.bind}]" if ":" in settings.bind else settings.bind
                )
                print(
                    json.dumps(
                        {
                            "url": f"{scheme}://{display_host}:{server.server_port}/v1",
                            "controlSocket": control_socket,
                            "authRequired": settings.api_key is not None,
                            "tls": settings.tls is not None,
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
