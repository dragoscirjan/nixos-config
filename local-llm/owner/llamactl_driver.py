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
    operation_fenced: bool = False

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

    def management_endpoint_owned(
        self, port: int, deadline: float, operation_id: str | None = None
    ) -> bool:
        """Verify the connected dispatcher and any recorded operation before HTTP."""
        ...

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        """Verify launch definition, exclusive control, clean inventory and headroom."""
        ...

    def record_intent(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        """Durably bind dispatch intent to the operation, before any management POST."""
        ...

    def record_management_intent(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        """Durably block rearming before a fenced stop request is dispatched."""
        ...

    def record_management_reply(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        """Record handler completion, not allocation release; never retry implicitly."""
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
    options: dict
    operation_id: str | None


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
        self._bindings = dict(bindings)
        self._evidence = evidence
        if any(
            binding.operation_fenced != getattr(evidence, "operation_fenced", False)
            for binding in bindings.values()
        ):
            raise ValueError("The binding and evidence must use the same launch fence.")
        self._http = _LlamactlHttp(
            environment,
            verify=evidence.management_endpoint_owned
            if getattr(evidence, "operation_fenced", False)
            else None,
        )

    def readiness_matches(
        self, profile: Profile, endpoint: tuple[int, str | None] | None
    ) -> bool:
        binding = self._bindings.get(profile.pin)
        if binding is None:
            return False
        if not binding.operation_fenced:
            return True
        matches = getattr(self._evidence, "readiness_matches", None)
        return matches is not None and matches(profile, endpoint) is True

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
        if not isinstance(options, dict):
            raise _unverified()
        checked_options = options
        operation_id = None
        if binding.operation_fenced:
            backend = options.get("backend_options")
            if not isinstance(backend, dict):
                raise _unverified()
            args = backend.get("args")
            if (
                not isinstance(args, list)
                or len(args) < 2
                or not all(isinstance(arg, str) for arg in args)
                or args[-2] != "--operation"
                or (
                    args[-1] != "unarmed"
                    and re.fullmatch(r"[a-f0-9]{32}", args[-1]) is None
                )
            ):
                raise _unverified()
            operation_id = args[-1]
            checked_options = {
                **options,
                "backend_options": {**backend, "args": [*args[:-1], "unarmed"]},
            }
        if (
            type(instance_id) is not int
            or str(instance_id) != profile.launcher_instance_id
            or response.get("name") != binding.instance_name
            or not isinstance(status, str)
            or status
            not in {"stopped", "running", "failed", "restarting", "shutting_down"}
            or options_digest(checked_options) != binding.options_sha256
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
        return _Instance(path, port, status, options, operation_id)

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
        if self._bindings[profile.pin].operation_fenced:
            options = instance.options
            backend = options["backend_options"]
            updated = {
                **options,
                "backend_options": {
                    **backend,
                    "args": [*backend["args"][:-1], operation_id],
                },
            }
            self._http._request(
                "PUT", instance.path, deadline, body=json.dumps(updated).encode()
            )
            configured = self._checked(profile, deadline)
            if configured != _Instance(
                instance.path, instance.port, instance.status, updated, operation_id
            ):
                raise _unverified()
        self._http._request("POST", instance.path + "/start", deadline)
        if self._bindings[profile.pin].operation_fenced:
            self._evidence.record_management_reply(profile, operation_id, deadline)

    def _owned(
        self,
        instance: _Instance,
        profile: Profile,
        operation_id: str,
        deadline: float,
        *,
        for_stop: bool = False,
    ) -> OwnedServer | None:
        if instance.status != "running" or (
            self._bindings[profile.pin].operation_fenced
            and instance.operation_id != operation_id
        ):
            return None
        observe = (
            getattr(self._evidence, "observe_for_stop", self._evidence.observe)
            if for_stop
            else self._evidence.observe
        )
        server = observe(profile, operation_id, deadline)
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

    def observe_for_stop(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        return self._owned(
            self._checked(profile, deadline),
            profile,
            operation_id,
            deadline,
            for_stop=True,
        )

    def stop(self, profile: Profile, server: OwnedServer, deadline: float) -> None:
        instance = self._checked(profile, deadline)
        if (
            self._owned(instance, profile, server.operation_id, deadline, for_stop=True)
            != server
        ):
            raise _unverified()
        if self._checked(profile, deadline) != instance:
            raise _unverified()
        fenced = self._bindings[profile.pin].operation_fenced
        if fenced:
            self._evidence.record_management_intent(
                profile, server.operation_id, deadline
            )
        self._http._request(
            "POST",
            instance.path + "/stop",
            deadline,
            operation_id=server.operation_id if fenced else None,
        )
        if fenced:
            self._evidence.record_management_reply(
                profile, server.operation_id, deadline
            )

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        binding = self._bindings.get(profile.pin)
        if binding is None or profile.ownership != "managed-provider":
            raise _unverified()
        if binding.operation_fenced:
            # A closed durable gate and independent absence remain authoritative
            # when the dispatcher is gone. Never contact a replacement to prove it.
            return (
                self._evidence.confirm_absent(profile, operation_id, handle, deadline)
                is True
            )
        return (
            self._checked(profile, deadline).status in _INACTIVE_STATES
            and self._evidence.confirm_absent(profile, operation_id, handle, deadline)
            is True
        )
