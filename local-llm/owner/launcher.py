"""Read-only boundary to the qualified llamactl management surface."""

import http.client
import re
import socket
from collections.abc import Buffer, Mapping
from time import monotonic

from .profiles import (
    LAUNCHER_VERSION,
    MAX_JSON_BYTES,
    MAX_LAUNCHER_ID,
    OwnerError,
    decode_json,
)


OBSERVED_STATES = {"running", "starting", "stopped", "shutting_down", "failed", "error"}
OBSERVATION_SECONDS = 2


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


class _DeadlineSocket(socket.socket):
    """Apply the same deadline to each wire read, including buffered header reads."""

    def __init__(self, deadline: float):
        super().__init__(socket.AF_INET, socket.SOCK_STREAM)
        self._deadline = deadline

    def sendall(self, data: Buffer, flags: int = 0, /) -> None:
        self.settimeout(_remaining(self._deadline))
        super().sendall(data, flags)

    def recv_into(self, buffer: Buffer, nbytes: int = 0, flags: int = 0) -> int:
        # socket.makefile() uses recv_into for http.client's header and body IO.
        self.settimeout(_remaining(self._deadline))
        return super().recv_into(buffer, nbytes, flags)


class _DeadlineConnection(http.client.HTTPConnection):
    def __init__(self, port: int, deadline: float):
        super().__init__("127.0.0.1", port)
        self._deadline = deadline

    def connect(self) -> None:
        sock = _DeadlineSocket(self._deadline)
        self.sock = sock  # The connection owns cleanup even if connect fails.
        sock.settimeout(_remaining(self._deadline))
        sock.connect((self.host, self.port))


def _invalid_inventory() -> OwnerError:
    return OwnerError(
        "backend_failure", "Launcher returned invalid instance inventory."
    )


def _oversized_response() -> OwnerError:
    return OwnerError(
        "backend_failure", "Launcher observation exceeded its response limit."
    )


def _incomplete_response() -> OwnerError:
    return OwnerError(
        "backend_failure", "Launcher returned an incomplete observation response."
    )


class LlamactlObserver:
    def __init__(self, environment: Mapping[str, str]):
        port = environment.get("LOCAL_LLM_LLAMACTL_PORT", "")
        key = environment.get("LOCAL_LLM_LLAMACTL_MANAGEMENT_KEY", "")
        if not re.fullmatch(r"[A-Za-z0-9._~+/-]{1,512}={0,2}", key):
            raise OwnerError(
                "unauthenticated", "Provide a valid launcher management credential."
            )
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise OwnerError(
                "invalid_request", "Configure the trusted loopback launcher port."
            )
        self._port = int(port)
        self._key = key

    def _get(self, path: str, deadline: float) -> bytes:
        connection = _DeadlineConnection(self._port, deadline)
        try:
            connection.request(
                "GET", path, headers={"Authorization": "Bearer " + self._key}
            )
            with connection.getresponse() as response:
                _remaining(deadline)
                if response.status in (401, 403):
                    raise OwnerError(
                        "forbidden", "Launcher management access was denied."
                    )
                if response.status != 200:
                    raise OwnerError(
                        "provider_unavailable", "Launcher observation failed."
                    )
                # HTTPResponse.read(n) can return a short fixed-length body
                # without raising IncompleteRead. Capture the length before reading.
                expected = response.length
                if expected is not None and expected > MAX_JSON_BYTES:
                    raise _oversized_response()
                data = response.read(MAX_JSON_BYTES + 1)
                _remaining(deadline)
                if len(data) > MAX_JSON_BYTES:
                    raise _oversized_response()
                if expected is not None and len(data) != expected:
                    raise _incomplete_response()
                return data
        except http.client.IncompleteRead:
            raise _incomplete_response() from None
        except TimeoutError:
            raise OwnerError(
                "deadline_exceeded", "Launcher observation timed out.", retryable=True
            ) from None
        except (OSError, http.client.HTTPException, ValueError):
            raise OwnerError(
                "provider_unavailable", "Launcher observation failed.", retryable=True
            ) from None
        finally:
            connection.close()

    def state(self, instance_id: str) -> str:
        deadline = monotonic() + OBSERVATION_SECONDS
        try:
            version = (
                self._get("/api/v1/version", deadline)
                .split(b"\n", 1)[0]
                .decode("ascii")
            )
            if version != f"Version: {LAUNCHER_VERSION}":
                raise OwnerError(
                    "provider_unavailable",
                    "Launcher version does not match the reviewed boundary.",
                )
            instances = decode_json(self._get("/api/v1/instances", deadline))
        except ValueError:
            raise OwnerError(
                "backend_failure", "Launcher returned invalid observation data."
            ) from None
        if not isinstance(instances, list):
            raise _invalid_inventory()
        matches: list[object] = []
        for row in instances:
            if not isinstance(row, dict):
                raise _invalid_inventory()
            wire_id = row.get("id")
            if (
                isinstance(wire_id, bool)
                or not isinstance(wire_id, int)
                or not 1 <= wire_id <= MAX_LAUNCHER_ID
            ):
                raise _invalid_inventory()
            if str(wire_id) == instance_id:
                matches.append(row.get("status"))
        if len(matches) > 1:
            raise OwnerError(
                "resource_conflict", "Launcher returned an ambiguous instance binding."
            )
        if not matches:
            return "absent"
        status = matches[0]
        return (
            status
            if isinstance(status, str) and status in OBSERVED_STATES
            else "unknown"
        )
