"""Host-local admission for registered providers. No transport or launcher access."""

import fcntl
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Protocol
from uuid import uuid4

from .profiles import Catalog, JsonObject, OwnerError, Profile, decode_json


_STATE_BYTES = 4096
_OPERATION_ID = re.compile(r"[a-f0-9]{32}")
_HANDLE = re.compile(r"[A-Za-z0-9._-]{1,128}")


def _valid_handle(value: object) -> bool:
    return isinstance(value, str) and _HANDLE.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class Allocation:
    """Provider-verified readiness for the exact profile, with an opaque handle."""

    profile_pin: str
    handle: str


class ProviderAdapter(Protocol):
    """Trusted adapter; all calls must honor the absolute monotonic deadline."""

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        """Confirm ownership, current inventory and headroom without changing them."""
        ...

    def start(self, profile: Profile, operation_id: str, deadline: float) -> Allocation:
        """Prepare only the recorded resource and verify identity and readiness."""
        ...

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        """Verify no allocation or pending work can still result from this operation."""
        ...


def _busy() -> OwnerError:
    return OwnerError(
        "resource_conflict", "The host already has an operation or reservation."
    )


class RuntimeGuard:
    """Use one private, operator-provisioned state directory per managed host."""

    def __init__(
        self,
        state_directory: Path,
        catalog: Catalog,
        adapters: Mapping[tuple[str, str], ProviderAdapter],
    ) -> None:
        self._directory = state_directory
        self._reservation = state_directory / "reservation.json"
        self._catalog = catalog
        self._adapters = dict(adapters)

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        lock = os.open(
            self._directory / "admission.lock",
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise _busy() from None
            yield
        finally:
            os.close(lock)

    def _sync_directory(self) -> None:
        directory = os.open(self._directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _record(self, state: JsonObject) -> None:
        # Commit the intent before touching the provider. Keep it even if the
        # caller, controller, or provider fails before readiness is recorded.
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self._directory, delete=False
        ) as staged:
            path = Path(staged.name)
            try:
                json.dump(state, staged)
                staged.flush()
                os.fsync(staged.fileno())
                os.replace(path, self._reservation)
                self._sync_directory()
            finally:
                path.unlink(missing_ok=True)

    def _read(self) -> tuple[Profile, str, str | None] | None:
        try:
            fd = os.open(self._reservation, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as record:
            if not stat.S_ISREG(os.fstat(record.fileno()).st_mode):
                raise self._invalid_state()
            data = record.read(_STATE_BYTES + 1)
        if len(data) > _STATE_BYTES:
            raise self._invalid_state()
        try:
            state = decode_json(data)
        except ValueError:
            raise self._invalid_state() from None
        if (
            not isinstance(state, dict)
            or type(state.get("version")) is not int
            or state["version"] != 1
        ):
            raise self._invalid_state()
        pin = state.get("profile_pin")
        operation_id = state.get("operation_id")
        handle = state.get("handle")
        fields = {"version", "profile_pin", "operation_id", "ownership", "state"}
        if state.get("state") == "ready":
            if set(state) != fields | {"handle"} or not _valid_handle(handle):
                raise self._invalid_state()
        elif state.get("state") != "starting" or set(state) != fields:
            raise self._invalid_state()
        if (
            not isinstance(pin, str)
            or not isinstance(operation_id, str)
            or not _OPERATION_ID.fullmatch(operation_id)
        ):
            raise self._invalid_state()
        try:
            profile = self._catalog.resolve(pin)
        except OwnerError:
            raise self._invalid_state() from None
        if profile.pin != pin or profile.ownership != state.get("ownership"):
            raise self._invalid_state()
        return profile, operation_id, handle if isinstance(handle, str) else None

    @staticmethod
    def _invalid_state() -> OwnerError:
        return OwnerError(
            "backend_failure", "The recorded admission state could not be verified."
        )

    def _adapter_for(self, profile: Profile) -> ProviderAdapter:
        adapter = self._adapters.get((profile.provider_id, profile.resource_id))
        if adapter is None:
            raise OwnerError(
                "provider_unavailable", "No adapter is registered for this binding."
            )
        return adapter

    def start(self, selection: str) -> Allocation:
        profile = self._catalog.resolve(selection)
        profile.require_launchable()
        if profile.ownership != "managed-provider":
            raise OwnerError(
                "unsupported_feature", "This start requires a managed provider."
            )
        adapter = self._adapter_for(profile)
        deadline = monotonic() + profile.startup_ms / 1000
        try:
            with self._exclusive():
                if self._reservation.exists(follow_symlinks=False):
                    raise _busy()
                return self._start(profile, adapter, deadline)
        except OSError:
            raise self._invalid_state() from None

    def reconcile(self) -> None:
        """Clear only a verified absent reservation; never start, unload or replay."""
        try:
            with self._exclusive():
                reservation = self._read()
                if reservation is None:
                    return
                profile, operation_id, handle = reservation
                adapter = self._adapter_for(profile)
                deadline = monotonic() + profile.release_ms / 1000
                absent = self._provider_call(
                    lambda end: adapter.confirm_absent(
                        profile, operation_id, handle, end
                    ),
                    deadline,
                )
                if absent is not True:
                    raise _busy()
                self._reservation.unlink()
                self._sync_directory()
        except OSError:
            raise self._invalid_state() from None

    def _start(
        self, profile: Profile, adapter: ProviderAdapter, deadline: float
    ) -> Allocation:
        operation_id = uuid4().hex
        intent: JsonObject = {
            "version": 1,
            "operation_id": operation_id,
            "profile_pin": profile.pin,
            "ownership": profile.ownership,
            "state": "starting",
        }
        if (
            self._provider_call(lambda end: adapter.can_admit(profile, end), deadline)
            is not True
        ):
            raise OwnerError(
                "admission_denied", "The adapter could not establish safe admission."
            )
        self._record(intent)
        allocation = self._provider_call(
            lambda end: adapter.start(profile, operation_id, end), deadline
        )
        if (
            not isinstance(allocation, Allocation)
            or allocation.profile_pin != profile.pin
            or not _valid_handle(allocation.handle)
        ):
            raise OwnerError(
                "backend_failure", "The selected allocation was not verified."
            )
        self._record(intent | {"state": "ready", "handle": allocation.handle})
        return allocation

    @staticmethod
    def _provider_call[T](operation: Callable[[float], T], deadline: float) -> T:
        if monotonic() >= deadline:
            raise OwnerError("deadline_exceeded", "The provider deadline expired.")
        try:
            result = operation(deadline)
        except TimeoutError:
            raise OwnerError(
                "deadline_exceeded", "The provider deadline expired."
            ) from None
        except Exception:
            raise OwnerError(
                "backend_failure", "The provider operation failed."
            ) from None
        if monotonic() >= deadline:
            raise OwnerError("deadline_exceeded", "The provider deadline expired.")
        return result
