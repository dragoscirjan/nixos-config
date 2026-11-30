"""Read-only boundary to the qualified llamactl management surface."""

import http.client
import re
from collections.abc import Mapping

from .profiles import LAUNCHER_VERSION, MAX_JSON_BYTES, OwnerError, decode_json


OBSERVED_STATES = {"running", "starting", "stopped", "shutting_down", "failed", "error"}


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

    def _get(self, path: str) -> bytes:
        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=2)
        try:
            connection.request(
                "GET", path, headers={"Authorization": "Bearer " + self._key}
            )
            with connection.getresponse() as response:
                if response.status in (401, 403):
                    raise OwnerError(
                        "forbidden", "Launcher management access was denied."
                    )
                if response.status != 200:
                    raise OwnerError(
                        "provider_unavailable", "Launcher observation failed."
                    )
                data = response.read(MAX_JSON_BYTES + 1)
                if len(data) > MAX_JSON_BYTES:
                    raise OwnerError(
                        "backend_failure",
                        "Launcher observation exceeded its response limit.",
                    )
                return data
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
        try:
            version = self._get("/api/v1/version").split(b"\n", 1)[0].decode("ascii")
            if version != f"Version: {LAUNCHER_VERSION}":
                raise OwnerError(
                    "provider_unavailable",
                    "Launcher version does not match the reviewed boundary.",
                )
            instances = decode_json(self._get("/api/v1/instances"))
        except ValueError:
            raise OwnerError(
                "backend_failure", "Launcher returned invalid observation data."
            ) from None
        if not isinstance(instances, list) or not all(
            isinstance(row, dict) for row in instances
        ):
            raise OwnerError(
                "backend_failure", "Launcher returned invalid instance inventory."
            )
        matches = [row for row in instances if row.get("id") == instance_id]
        if len(matches) > 1:
            raise OwnerError(
                "resource_conflict", "Launcher returned an ambiguous instance binding."
            )
        if not matches:
            return "absent"
        status = matches[0].get("status")
        return (
            status
            if isinstance(status, str) and status in OBSERVED_STATES
            else "unknown"
        )
