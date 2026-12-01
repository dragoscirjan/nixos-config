"""Manage a pinned local llamactl instance without inferring process ownership."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol

from .launcher import _LlamactlHttp
from .managed import OwnedServer
from .profiles import OwnerError, Profile, decode_json


_INACTIVE_STATES = frozenset({"stopped", "failed"})


@dataclass(frozen=True, slots=True)
class LlamactlBinding:
    """An approved instance name and fingerprint of its exact wire options."""

    instance_name: str
    options_sha256: str

    def __post_init__(self) -> None:
        if not re.fullmatch(
            r"[a-z0-9][a-z0-9-]{0,62}", self.instance_name
        ) or not re.fullmatch(r"[a-f0-9]{64}", self.options_sha256):
            raise ValueError("Invalid managed launcher binding.")


def options_digest(options: Mapping[str, object]) -> str:
    """Fingerprint reviewed options, never use an unreviewed live reply as policy."""
    encoded = json.dumps(
        dict(options), sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return sha256(encoded.encode("ascii")).hexdigest()


class LocalProcessEvidence(Protocol):
    """Trusted evidence independent of the launcher API; use the given deadline.

    The evidence provider must verify the pinned executable and effective argv,
    dedicate the instance to this controller, and account for host headroom.
    Management mutation and auto-start paths outside this driver must be disabled.
    """

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        """Verify launch definition, exclusive control, clean inventory and headroom."""
        ...

    def record_intent(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        """Durably bind dispatch intent to the operation, before any management POST."""
        ...

    def observe(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        """Verify exact process/group ownership and socket binding, not HTTP liveness."""
        ...

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        """Prove this operation cannot leave work or allocations, even after restart."""
        ...


@dataclass(frozen=True, slots=True)
class _Instance:
    path: str
    port: int
    status: str


def _unverified() -> OwnerError:
    return OwnerError(
        "backend_failure", "Managed launcher binding could not be verified."
    )


class LlamactlForegroundDriver:
    """Loopback management for preconfigured, non-Docker custom instances."""

    def __init__(
        self,
        environment: Mapping[str, str],
        bindings: Mapping[str, LlamactlBinding],
        evidence: LocalProcessEvidence,
    ) -> None:
        self._http = _LlamactlHttp(environment)
        self._bindings = dict(bindings)
        self._evidence = evidence

    def _checked(self, profile: Profile, deadline: float) -> _Instance:
        binding = self._bindings.get(profile.pin)
        if (
            binding is None
            or profile.ownership != "managed-provider"
            or not profile.launcher_instance_id
        ):
            raise _unverified()
        path = "/api/v1/instances/" + binding.instance_name
        try:
            self._http._verify_version(deadline)
            response = decode_json(self._http._request("GET", path, deadline))
        except ValueError:
            raise _unverified() from None
        if not isinstance(response, dict):
            raise _unverified()
        instance_id, status, options = (
            response.get("id"),
            response.get("status"),
            response.get("options"),
        )
        if (
            type(instance_id) is not int
            or str(instance_id) != profile.launcher_instance_id
            or response.get("name") != binding.instance_name
            or not isinstance(status, str)
            or status
            not in {"stopped", "running", "failed", "restarting", "shutting_down"}
            or not isinstance(options, dict)
            or options_digest(options) != binding.options_sha256
            or options.get("backend_type") != "custom"
            or options.get("auto_restart") is not False
            or options.get("on_demand_start") is not False
            or options.get("docker_enabled") is not False
            or type(options.get("idle_timeout")) is not int
            or options["idle_timeout"] != 0
        ):
            raise _unverified()
        backend = options.get("backend_options")
        if not isinstance(backend, dict) or backend.get("host") != "127.0.0.1":
            raise _unverified()
        port = backend.get("port")
        if type(port) is not int or not 1 <= port <= 65535 or port == self._http._port:
            raise _unverified()
        return _Instance(path, port, status)

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        if profile.pin not in self._bindings:
            return False
        return (
            self._checked(profile, deadline).status in _INACTIVE_STATES
            and self._evidence.can_admit(profile, deadline) is True
        )

    def launch(self, profile: Profile, operation_id: str, deadline: float) -> None:
        instance = self._checked(profile, deadline)
        if (
            instance.status not in _INACTIVE_STATES
            or self._evidence.can_admit(profile, deadline) is not True
        ):
            raise _unverified()
        self._evidence.record_intent(profile, operation_id, deadline)
        if self._checked(profile, deadline) != instance:
            raise _unverified()
        self._http._request("POST", instance.path + "/start", deadline)

    def _owned(
        self, instance: _Instance, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        if instance.status != "running":
            return None
        server = self._evidence.observe(profile, operation_id, deadline)
        if server is not None and (
            server.profile_pin != profile.pin
            or server.operation_id != operation_id
            or server.port != instance.port
            or not server.handle
        ):
            raise _unverified()
        return server

    def observe(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        return self._owned(
            self._checked(profile, deadline), profile, operation_id, deadline
        )

    def stop(self, profile: Profile, server: OwnedServer, deadline: float) -> None:
        instance = self._checked(profile, deadline)
        if self._owned(instance, profile, server.operation_id, deadline) != server:
            raise _unverified()
        if self._checked(profile, deadline) != instance:
            raise _unverified()
        self._http._request("POST", instance.path + "/stop", deadline)

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return (
            self._checked(profile, deadline).status in _INACTIVE_STATES
            and self._evidence.confirm_absent(profile, operation_id, handle, deadline)
            is True
        )
