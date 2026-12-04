"""Bounded loopback transport for llamactl management and managed readiness."""

import http.client
import re
import socket
from collections.abc import Buffer, Callable, Mapping
from time import monotonic

from .credentials import bearer_headers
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
    def __init__(
        self, port: int, deadline: float, *, verify: Callable[[], bool] | None = None
    ):
        super().__init__("127.0.0.1", port)
        self._deadline = deadline
        self._verify = verify

    def connect(self) -> None:
        sock = _DeadlineSocket(self._deadline)
        self.sock = sock  # The connection owns cleanup even if connect fails.
        sock.settimeout(_remaining(self._deadline))
        sock.connect((self.host, self.port))
        # An established TCP stream cannot be retargeted by later port reuse.
        # Check the qualified fixed listener again before sending any HTTP bytes.
        if self._verify is not None and self._verify() is not True:
            raise OwnerError(
                "backend_failure", "The connected endpoint could not be verified."
            )
        sock.settimeout(_remaining(self._deadline))


def _managed_json(
    connection: _DeadlineConnection,
    path: str,
    deadline: float,
    headers: Mapping[str, str],
) -> object:
    connection.request("GET", path, headers=headers)
    with connection.getresponse() as response:
        _remaining(deadline)
        size = response.length
        loading = path == "/health" and response.status == 503
        if (response.status != 200 and not loading) or (
            size is not None and size > MAX_JSON_BYTES
        ):
            raise ValueError
        data = response.read(MAX_JSON_BYTES + 1)
        _remaining(deadline)
        if len(data) > MAX_JSON_BYTES or (size is not None and len(data) != size):
            raise ValueError
        if loading:
            raise OwnerError("not_ready", "The managed server is still loading.")
        return decode_json(data)


def verify_managed_server_model(
    *,
    port: int,
    expected_model_id: str,
    deadline: float,
    bearer_token: str | None = None,
    verify: Callable[[], bool] | None = None,
) -> None:
    """Check readiness and exact served ID on an independently verified endpoint.

    This is a single loopback probe for a single-model server. The caller must
    bind the endpoint and expected served ID to the pinned launch definition;
    an HTTP model ID does not attest to the artifact, engine, or ownership.
    """
    if type(port) is not int or not 1 <= port <= 65535 or not expected_model_id:
        raise ValueError("Invalid managed-server probe configuration.")
    headers = bearer_headers(bearer_token)
    connection = _DeadlineConnection(port, deadline, verify=verify)
    try:
        health = _managed_json(connection, "/health", deadline, headers)
        if not isinstance(health, dict) or health.get("status") != "ok":
            raise OwnerError("not_ready", "The managed server is not ready.")
        models = _managed_json(connection, "/v1/models", deadline, headers)
        rows = models.get("data") if isinstance(models, dict) else None
        if (
            not isinstance(rows, list)
            or len(rows) != 1
            or not isinstance(rows[0], dict)
            or rows[0].get("id") != expected_model_id
        ):
            raise OwnerError(
                "backend_failure",
                "The managed server did not report the expected model.",
            )
    except TimeoutError:
        raise
    except (OSError, http.client.HTTPException, ValueError):
        raise OwnerError(
            "backend_failure", "The managed server readiness probe failed."
        ) from None
    finally:
        connection.close()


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


class _LlamactlHttp:
    def __init__(
        self,
        environment: Mapping[str, str],
        *,
        verify: Callable[[int, float, str | None], bool] | None = None,
    ):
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
        self._verify_endpoint = verify

    def _request(
        self,
        method: str,
        path: str,
        deadline: float,
        *,
        body: bytes | None = None,
        operation_id: str | None = None,
    ) -> bytes:
        port, verify = self._port, self._verify_endpoint
        if operation_id is not None and verify is None:
            raise OwnerError(
                "backend_failure", "A launcher operation requires a fence."
            )
        connection = _DeadlineConnection(
            port,
            deadline,
            verify=(lambda: verify(port, deadline, operation_id))
            if verify is not None
            else None,
        )
        try:
            headers = {"Authorization": "Bearer " + self._key}
            if body is not None:
                if len(body) > MAX_JSON_BYTES:
                    raise _oversized_response()
                headers["Content-Type"] = "application/json"
            connection.request(method, path, body=body, headers=headers)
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

    def _verify_version(self, deadline: float) -> None:
        response = self._request("GET", "/api/v1/version", deadline)
        if (
            response.split(b"\n", 1)[0].decode("ascii")
            != f"Version: {LAUNCHER_VERSION}"
        ):
            raise OwnerError(
                "provider_unavailable",
                "Launcher version does not match the reviewed boundary.",
            )


class LlamactlObserver(_LlamactlHttp):
    """Read-only launcher observation for the owner CLI."""

    def state(self, instance_id: str) -> str:
        deadline = monotonic() + OBSERVATION_SECONDS
        try:
            self._verify_version(deadline)
            instances = decode_json(self._request("GET", "/api/v1/instances", deadline))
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
