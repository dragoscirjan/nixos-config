"""Bounded llama.cpp chat transport. HTTP liveness is never release evidence."""

import http.client
import json
import re
import socket
from collections.abc import Callable, Generator
from time import monotonic

from .credentials import bearer_headers, read_private_inference_key
from .launcher import _DeadlineConnection, verify_managed_server_model
from .profiles import MAX_JSON_BYTES, OwnerError, Profile, decode_json
from .runtime import GenerationRequest

_MAX_STREAM_BYTES = 16 * MAX_JSON_BYTES


def _failure() -> OwnerError:
    return OwnerError(
        "backend_failure", "The inference response could not be verified."
    )


def _invalid() -> OwnerError:
    return OwnerError("invalid_request", "Unsupported or invalid chat request.")


def _valid_tool_deltas(calls: object) -> bool:
    if calls is None:
        return True
    if not isinstance(calls, list):
        return False
    for call in calls:
        if (
            not isinstance(call, dict)
            or set(call) - {"index", "id", "type", "function"}
            or type(call.get("index")) is not int
            or call["index"] < 0
            or ("type" in call and call["type"] != "function")
            or ("id" in call and not isinstance(call["id"], str))
        ):
            return False
        if "function" in call:
            function = call["function"]
            if (
                not isinstance(function, dict)
                or set(function) - {"name", "arguments"}
                or not all(isinstance(value, str) for value in function.values())
            ):
                return False
    return True


class LlamaCppChat:
    """One single-slot loopback endpoint with native rendered-token counting.

    This is the contract inspected at llama.cpp 919794500475862f6768c353255469dc661cb734,
    not a claim about an installed binary. The owner must qualify the exact tuple.
    Aborted/uncertain streams never establish idleness from a free slot alone.
    """

    def __init__(
        self,
        port: int,
        model_id: str,
        *,
        bearer_token: str | None = None,
        bearer_token_file: str | None = None,
    ) -> None:
        if type(port) is not int or not 1 <= port <= 65535 or not model_id:
            raise ValueError("Invalid inference binding.")
        self.port = port
        self.model_id = model_id
        if bearer_token is not None and bearer_token_file is not None:
            raise ValueError("Configure only one inference credential source.")
        bearer_headers(bearer_token)
        self._bearer_token = bearer_token
        self._bearer_token_file = bearer_token_file
        self._active: (
            tuple[str, str, _DeadlineConnection, http.client.HTTPResponse] | None
        ) = None
        self._completed: tuple[str, str] | None = None
        self._consumed: tuple[str, str] | None = None
        self._cancelled: tuple[str, str] | None = None

    @property
    def readiness_endpoint(self) -> tuple[int, str | None]:
        return self.port, self._bearer_token_file

    def _credential(self, deadline: float) -> str | None:
        return (
            self._bearer_token
            if self._bearer_token_file is None
            else read_private_inference_key(self._bearer_token_file, deadline)
        )

    def verify_allocation(
        self, handle: str, deadline: float, *, verify: Callable[[], bool]
    ) -> None:
        self.verify_model(deadline, verify=verify)

    def verify_model(self, deadline: float, *, verify: Callable[[], bool]) -> None:
        verify_managed_server_model(
            port=self.port,
            expected_model_id=self.model_id,
            deadline=deadline,
            bearer_token=self._credential(deadline),
            verify=verify,
        )

    def _body(self, profile: Profile, request: GenerationRequest) -> bytes:
        try:
            row = decode_json(request.payload)
        except ValueError:
            raise _invalid() from None
        if (
            not isinstance(row, dict)
            or set(row)
            - {
                "model",
                "messages",
                "stream",
                "max_tokens",
                "tools",
                "tool_choice",
                "parallel_tool_calls",
            }
            or row.get("model", self.model_id) not in (self.model_id, profile.pin)
            or row.get("stream", True) is not True
            or type(row.get("max_tokens", request.max_output_tokens)) is not int
            or row.get("max_tokens", request.max_output_tokens)
            != request.max_output_tokens
        ):
            raise _invalid()
        if any(key in row for key in ("tools", "tool_choice", "parallel_tool_calls")):
            profile.require_feature("tools")
            tools = row.get("tools")
            if not isinstance(tools, list) or not 1 <= len(tools) <= 64:
                raise _invalid()
            names = set()
            for tool in tools:
                function = tool.get("function") if isinstance(tool, dict) else None
                if (
                    not isinstance(tool, dict)
                    or set(tool) != {"type", "function"}
                    or tool["type"] != "function"
                    or not isinstance(function, dict)
                    or set(function) - {"name", "description", "parameters", "strict"}
                    or not isinstance(function.get("name"), str)
                    or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", function["name"]) is None
                    or function["name"] in names
                    or not isinstance(function.get("parameters", {}), dict)
                    or not isinstance(function.get("description", ""), str)
                    or type(function.get("strict", False)) is not bool
                ):
                    raise _invalid()
                names.add(function["name"])
            choice = row.get("tool_choice", "auto")
            if isinstance(choice, dict):
                selected = choice.get("function")
                if (
                    choice.get("type") != "function"
                    or set(choice) != {"type", "function"}
                    or not isinstance(selected, dict)
                    or set(selected) != {"name"}
                    or not isinstance(selected["name"], str)
                    or selected["name"] not in names
                ):
                    raise _invalid()
                # The pinned llama.cpp parser reads a string and otherwise uses auto.
                raise OwnerError(
                    "unsupported_feature", "This backend cannot select a named tool."
                )
            elif choice not in ("auto", "none", "required"):
                raise _invalid()
            if type(row.get("parallel_tool_calls", False)) is not bool:
                raise _invalid()
        messages = row.get("messages")
        if not isinstance(messages, list) or not 1 <= len(messages) <= 128:
            raise _invalid()
        for message in messages:
            if not isinstance(message, dict):
                raise _invalid()
            role = message.get("role")
            if role == "tool":
                profile.require_feature("tools")
                if (
                    set(message) != {"role", "content", "tool_call_id"}
                    or not isinstance(message["content"], str)
                    or not isinstance(message["tool_call_id"], str)
                    or not 1 <= len(message["tool_call_id"]) <= 256
                ):
                    raise _invalid()
            elif role == "assistant" and "tool_calls" in message:
                profile.require_feature("tools")
                calls = message["tool_calls"]
                if (
                    set(message) - {"role", "content", "tool_calls"}
                    or (
                        message.get("content") is not None
                        and not isinstance(message["content"], str)
                    )
                    or not isinstance(calls, list)
                    or not 1 <= len(calls) <= 64
                ):
                    raise _invalid()
                identifiers = set()
                for call in calls:
                    function = call.get("function") if isinstance(call, dict) else None
                    if (
                        not isinstance(call, dict)
                        or set(call) != {"id", "type", "function"}
                        or call["type"] != "function"
                        or not isinstance(call["id"], str)
                        or not 1 <= len(call["id"]) <= 256
                        or call["id"] in identifiers
                        or not isinstance(function, dict)
                        or set(function) != {"name", "arguments"}
                        or not isinstance(function["name"], str)
                        or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", function["name"])
                        is None
                        or not isinstance(function["arguments"], str)
                    ):
                        raise _invalid()
                    identifiers.add(call["id"])
            elif (
                set(message) != {"role", "content"}
                or role not in ("system", "user", "assistant")
                or not isinstance(message["content"], str)
            ):
                raise _invalid()
        try:
            body = json.dumps(
                {
                    **row,
                    "model": self.model_id,
                    "stream": True,
                    "max_tokens": request.max_output_tokens,
                },
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        except ValueError:
            raise _invalid() from None
        if len(body) > MAX_JSON_BYTES:
            raise _invalid()
        return body

    def _raise_response_error(self, response: http.client.HTTPResponse) -> None:
        return

    def _raise_stream_error(self, row: object, generation_id: str) -> None:
        return

    @staticmethod
    def _json_response(response: http.client.HTTPResponse) -> object:
        expected = response.length
        if expected is not None and expected > MAX_JSON_BYTES:
            raise _failure()
        data = response.read(MAX_JSON_BYTES + 1)
        if len(data) > MAX_JSON_BYTES or (
            expected is not None and len(data) != expected
        ):
            raise _failure()
        return decode_json(data)

    def _json(
        self,
        method: str,
        path: str,
        deadline: float,
        body: bytes | None = None,
        *,
        verify: Callable[[], bool],
    ) -> object:
        connection = _DeadlineConnection(self.port, deadline, verify=verify)
        try:
            headers = {
                **bearer_headers(self._credential(deadline)),
                **({"Content-Type": "application/json"} if body is not None else {}),
            }
            connection.request(method, path, body=body, headers=headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    self._raise_response_error(response)
                if response.status in (404, 501):
                    raise OwnerError(
                        "unsupported_feature",
                        "The pinned inference API is unavailable.",
                    )
                if response.status != 200:
                    raise _failure()
                return self._json_response(response)
        except TimeoutError:
            raise
        except (OSError, ValueError, http.client.HTTPException):
            raise _failure() from None
        finally:
            connection.close()

    def rendered_tokens(
        self,
        profile: Profile,
        request: GenerationRequest,
        deadline: float,
        *,
        verify: Callable[[], bool],
    ) -> int:
        row = self._json(
            "POST",
            "/v1/chat/completions/input_tokens",
            deadline,
            self._body(profile, request),
            verify=verify,
        )
        if (
            not isinstance(row, dict)
            or row.get("object") != "response.input_tokens"
            or type(row.get("input_tokens")) is not int
            or row["input_tokens"] <= 0
        ):
            raise _failure()
        return row["input_tokens"]

    def idle(
        self,
        handle: str,
        generation_id: str | None,
        deadline: float,
        *,
        verify: Callable[[], bool],
    ) -> bool:
        if generation_id is not None and self._completed != (handle, generation_id):
            known_cancel = (
                self._cancelled == self._consumed == (handle, generation_id)
                and self._active is None
            )
            if not known_cancel:
                return False
        rows = self._json("GET", "/slots", deadline, verify=verify)
        return (
            isinstance(rows, list)
            and len(rows) == 1
            and isinstance(rows[0], dict)
            and type(rows[0].get("id")) is int
            and rows[0]["id"] == 0
            and rows[0].get("is_processing") is False
        )

    def generation_available(
        self, handle: str, deadline: float, *, verify: Callable[[], bool]
    ) -> bool:
        """The single-slot llama.cpp route has no additional lease ledger."""
        return True

    def _generation_headers(self, handle: str, generation_id: str) -> dict[str, str]:
        return {}

    def generate(
        self,
        profile: Profile,
        handle: str,
        generation_id: str,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
        *,
        verify: Callable[[], bool],
    ) -> Generator[bytes, None, None]:
        if self._active is not None:
            raise _failure()
        body = self._body(profile, request)
        connection = _DeadlineConnection(self.port, deadline, verify=verify)
        response = None
        self._completed = self._consumed = self._cancelled = None
        try:
            if cancelled():
                raise OwnerError("cancelled", "Generation was cancelled.")
            connection.request(
                "POST",
                "/v1/chat/completions",
                body=body,
                headers={
                    **bearer_headers(self._credential(deadline)),
                    "Content-Type": "application/json",
                    **self._generation_headers(handle, generation_id),
                },
            )
            response = connection.getresponse()
            self._active = (handle, generation_id, connection, response)
            if response.status != 200:
                self._raise_response_error(response)
            if (
                response.status != 200
                or response.getheader("Content-Type", "")
                .split(";", 1)[0]
                .strip()
                .lower()
                != "text/event-stream"
            ):
                raise _failure()
            total = 0
            identity = None
            finished = False
            while True:
                frame = bytearray()
                data_lines = []
                while True:
                    line = response.readline(MAX_JSON_BYTES + 1)
                    if not line:
                        raise _failure()  # EOF without a terminal, complete SSE event.
                    frame.extend(line)
                    total += len(line)
                    if (
                        len(frame) > MAX_JSON_BYTES
                        or total > _MAX_STREAM_BYTES
                        or monotonic() >= deadline
                    ):
                        raise _failure()
                    if line in (b"\n", b"\r\n"):
                        break
                    if line.startswith(b"data:"):
                        data_lines.append(line[5:].lstrip(b" ").rstrip(b"\r\n"))
                    elif not line.startswith(b":"):
                        raise _failure()
                if not data_lines:
                    continue  # Heartbeats do not prove completion.
                data = b"\n".join(data_lines)
                if data == b"[DONE]":
                    if (
                        not finished
                        or response.read(1)
                        or response.length not in (0, None)
                    ):
                        raise _failure()
                    self._completed = (handle, generation_id)
                    yield bytes(frame)
                    return
                if finished:
                    raise _failure()
                row = decode_json(data)
                self._raise_stream_error(row, generation_id)
                if (
                    not isinstance(row, dict)
                    or row.get("model") != self.model_id
                    or not isinstance(row.get("id"), str)
                    or not row["id"]
                ):
                    raise _failure()
                if identity is None:
                    identity = row["id"]
                if row["id"] != identity or "error" in row:
                    raise _failure()
                choices = row.get("choices")
                if (
                    not isinstance(choices, list)
                    or len(choices) != 1
                    or not isinstance(choices[0], dict)
                    or type(choices[0].get("index")) is not int
                    or choices[0]["index"] != 0
                    or not isinstance(choices[0].get("delta"), dict)
                ):
                    raise _failure()
                delta = choices[0]["delta"]
                if (
                    set(delta) - {"role", "content", "tool_calls", "reasoning_content"}
                    or delta.get("role") not in (None, "assistant")
                    or any(
                        delta.get(key) is not None and not isinstance(delta[key], str)
                        for key in ("content", "reasoning_content")
                    )
                    or not _valid_tool_deltas(delta.get("tool_calls"))
                ):
                    raise _failure()
                if "tool_calls" in delta:
                    profile.require_feature("tools")
                if "reasoning_content" in delta:
                    profile.require_feature("reasoning_separation")
                reason = choices[0].get("finish_reason")
                if reason == "tool_calls":
                    profile.require_feature("tools")
                if reason is not None:
                    if reason not in ("stop", "length", "tool_calls"):
                        raise _failure()
                    finished = True
                self._consumed = (handle, generation_id)
                if cancelled():
                    raise OwnerError("cancelled", "Generation was cancelled.")
                yield bytes(frame)
        except TimeoutError:
            raise
        except (OSError, ValueError, http.client.HTTPException):
            raise _failure() from None
        finally:
            if response is not None:
                response.close()
            connection.close()
            self._active = None

    def cancel(
        self,
        handle: str,
        generation_id: str,
        deadline: float,
        *,
        verify: Callable[[], bool] | None = None,
    ) -> None:
        active = self._active
        if active is None or active[:2] != (handle, generation_id):
            return
        _, _, connection, response = active
        self._cancelled = (handle, generation_id)
        # Only a consumed, non-retried, single-slot request can later be verified
        # idle by /slots. No frame means unknown queued work, even after close.
        if connection.sock is not None:
            try:
                connection.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        response.close()
        connection.close()
