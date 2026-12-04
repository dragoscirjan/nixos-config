"""Host-local admission for registered providers. No transport or launcher access."""

import fcntl
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Protocol
from uuid import uuid4

from .profiles import (
    MAX_JSON_BYTES,
    Catalog,
    JsonObject,
    OwnerError,
    Profile,
    decode_json,
)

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


@dataclass(frozen=True, slots=True)
class GenerationRequest:
    """The selected model and output cap are separate from the protocol payload."""

    payload: bytes
    max_output_tokens: int


class ProviderAdapter(Protocol):
    """Trusted adapter; all calls must honor the absolute monotonic deadline."""

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        """Confirm ownership, current inventory and headroom without changing them."""
        ...

    def start(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        """Prepare only the recorded resource and verify identity and readiness."""
        ...

    def attach(self, profile: Profile, deadline: float) -> Allocation:
        """Verify an existing allocation without starting or changing it."""
        ...

    def load_model(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        """Load only an explicitly delegated, distinguishable new model allocation."""
        ...

    def release(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        """Idempotently release only verified owned resources of this operation."""
        ...

    def unload_model(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        """Unload only the verified delegated allocation; never stop its provider."""
        ...

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        """Verify no allocation or pending work can still result from this operation."""
        ...

    def can_generate(self, profile: Profile, handle: str, deadline: float) -> bool:
        """Check current host headroom, including external allocations, without mutation."""
        ...

    def rendered_tokens(
        self, profile: Profile, request: GenerationRequest, deadline: float
    ) -> int | None:
        """Validate allowed payload parameters and count the exact rendered input."""
        ...

    def generate(
        self,
        profile: Profile,
        handle: str,
        generation_id: str,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Generator[bytes, None, None]:
        """Stream only the pinned allocation within the deadline and output cap."""
        ...

    def confirm_idle(
        self,
        profile: Profile,
        operation_id: str,
        handle: str,
        generation_id: str | None,
        deadline: float,
    ) -> bool:
        """Verify this exact allocation is ready with no pending generation."""
        ...

    def cancel_generation(
        self, profile: Profile, handle: str, generation_id: str, deadline: float
    ) -> None:
        """Cancel only the identified generation. A reply is not proof of completion."""
        ...


@dataclass(frozen=True, slots=True)
class _Reservation:
    profile: Profile
    operation_id: str
    phase: str
    handle: str | None = None
    generation_id: str | None = None


def _busy() -> OwnerError:
    return OwnerError(
        "resource_conflict", "The host already has an operation or reservation."
    )


def _invalid_state() -> OwnerError:
    return OwnerError(
        "backend_failure", "The recorded admission state could not be verified."
    )


def _provider_call[T](operation: Callable[[float], T], deadline: float) -> T:
    if monotonic() >= deadline:
        raise OwnerError("deadline_exceeded", "The provider deadline expired.")
    try:
        result = operation(deadline)
    except TimeoutError:
        raise OwnerError(
            "deadline_exceeded", "The provider deadline expired."
        ) from None
    except OwnerError as error:
        # Preserve the structured contract, never arbitrary backend diagnostics.
        raise OwnerError(
            error.code,
            "The provider operation was rejected.",
            retryable=error.retryable,
        ) from None
    except Exception:
        raise OwnerError("backend_failure", "The provider operation failed.") from None
    if monotonic() >= deadline:
        raise OwnerError("deadline_exceeded", "The provider deadline expired.")
    return result


def _not_cancelled() -> bool:
    return False


def _check_cancelled(cancelled: Callable[[], bool]) -> None:
    if cancelled():
        raise OwnerError("cancelled", "The generation was cancelled.")


class RuntimeGuard:
    """Use one private, operator-provisioned state directory per managed host."""

    def __init__(
        self,
        state_directory: Path,
        catalog: Catalog,
        adapters: Mapping[tuple[str, str], ProviderAdapter],
        *,
        autoload_inference: bool = False,
    ) -> None:
        self._directory = state_directory.absolute()
        self._reservation = self._directory / "reservation.json"
        self._catalog = catalog
        self._adapters = dict(adapters)
        self._autoload_inference = autoload_inference

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        try:
            directory = self._directory.lstat()
            if (
                not stat.S_ISDIR(directory.st_mode)
                or directory.st_uid != os.geteuid()
                or directory.st_mode & 0o077
            ):
                raise _invalid_state()
            lock = os.open(
                self._directory / "admission.lock",
                os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
            )
            try:
                if not stat.S_ISREG(os.fstat(lock).st_mode):
                    raise _invalid_state()
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise _busy() from None
                yield
            finally:
                os.close(lock)
        except OSError:
            raise _invalid_state() from None

    def _sync_directory(self) -> None:
        directory = os.open(
            self._directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _record(self, state: _Reservation) -> None:
        row: JsonObject = {
            "version": 1,
            "profile_pin": state.profile.pin,
            "operation_id": state.operation_id,
            "ownership": state.profile.ownership,
            "state": state.phase,
        }
        if state.handle is not None:
            row["handle"] = state.handle
        if state.generation_id is not None:
            row["generation_id"] = state.generation_id
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self._directory, delete=False
        ) as staged:
            path = Path(staged.name)
            try:
                json.dump(row, staged)
                staged.flush()
                os.fsync(staged.fileno())
                os.replace(path, self._reservation)
                self._sync_directory()
            finally:
                path.unlink(missing_ok=True)

    def _read(self) -> _Reservation | None:
        try:
            fd = os.open(self._reservation, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as record:
            if not stat.S_ISREG(os.fstat(record.fileno()).st_mode):
                raise _invalid_state()
            data = record.read(_STATE_BYTES + 1)
        if len(data) > _STATE_BYTES:
            raise _invalid_state()
        try:
            row = decode_json(data)
        except ValueError:
            raise _invalid_state() from None
        if (
            not isinstance(row, dict)
            or type(row.get("version")) is not int
            or row["version"] != 1
        ):
            raise _invalid_state()
        pin = row.get("profile_pin")
        operation_id = row.get("operation_id")
        phase = row.get("state")
        handle = row.get("handle")
        generation_id = row.get("generation_id")
        fields = {"version", "profile_pin", "operation_id", "ownership", "state"}
        if (
            not isinstance(pin, str)
            or not isinstance(operation_id, str)
            or not _OPERATION_ID.fullmatch(operation_id)
            or phase not in ("starting", "ready", "releasing", "busy")
        ):
            raise _invalid_state()
        if "handle" in row:
            if (
                phase == "starting"
                or not isinstance(handle, str)
                or not _valid_handle(handle)
            ):
                raise _invalid_state()
            fields.add("handle")
        elif phase in ("ready", "busy"):
            raise _invalid_state()
        if phase == "busy":
            if not isinstance(generation_id, str) or not _OPERATION_ID.fullmatch(
                generation_id
            ):
                raise _invalid_state()
            fields.add("generation_id")
        if set(row) != fields:
            raise _invalid_state()
        try:
            profile = self._catalog.resolve(pin)
        except OwnerError:
            raise _invalid_state() from None
        if profile.pin != pin or profile.ownership != row.get("ownership"):
            raise _invalid_state()
        return _Reservation(profile, operation_id, phase, handle, generation_id)

    def _adapter_for(self, profile: Profile) -> ProviderAdapter:
        adapter = self._adapters.get((profile.provider_id, profile.resource_id))
        if adapter is None:
            raise OwnerError(
                "provider_unavailable", "No adapter is registered for this binding."
            )
        return adapter

    def _launchable(self, selection: str) -> Profile:
        profile = self._catalog.resolve(selection)
        profile.require_launchable()
        return profile

    def start(self, selection: str) -> Allocation:
        profile = self._launchable(selection)
        adapter = self._adapter_for(profile)
        with self._exclusive():
            if self._reservation.exists(follow_symlinks=False):
                raise _busy()
            return self._start(profile, adapter)

    def startup(self, preload: str | None = None) -> Allocation | None:
        """Reconcile before optional startup preload; never replace a resident model."""
        with self._exclusive():
            current = self._reconcile(self._read())
            profile = self._launchable(preload) if preload is not None else None
            if current is None:
                return (
                    self._start(profile, self._adapter_for(profile))
                    if profile is not None
                    else None
                )
            if profile is not None and current.profile.pin != profile.pin:
                raise _busy()
            if current.handle is None:
                raise _invalid_state()
            return Allocation(current.profile.pin, current.handle)

    def restart(self, selection: str) -> Allocation:
        """Restart only the selected reservation, with the same release gate as switch."""
        return self._replace(selection, restart=True)

    def switch(self, selection: str) -> Allocation:
        """Replace the current allocation, or keep it if already at the verified pin."""
        return self._replace(selection, restart=False)

    def _replace(self, selection: str, *, restart: bool) -> Allocation:
        profile = self._launchable(selection)
        adapter = self._adapter_for(profile)
        with self._exclusive():
            current = self._read()
            if restart and current is None:
                raise OwnerError(
                    "not_ready", "There is no recorded reservation to restart."
                )
            if current is not None:
                same_pin = current.profile.pin == profile.pin
                if restart and not same_pin:
                    raise _busy()
                if not restart and same_pin and current.phase == "ready":
                    deadline = monotonic() + profile.release_ms / 1000
                    if current.handle is None or not self._idle(
                        current, adapter, deadline
                    ):
                        raise OwnerError(
                            "not_ready", "The selected allocation is not verified idle."
                        )
                    return Allocation(profile.pin, current.handle)
                self._release(current)
            return self._start(profile, adapter)

    def stop(self, selection: str) -> None:
        """Release only the selected, recorded allocation; repeat safely."""
        profile = self._catalog.resolve(selection)
        with self._exclusive():
            current = self._read()
            if current is not None:
                if current.profile.pin != profile.pin:
                    raise _busy()
                self._release(current)

    def generate(
        self,
        selection: str,
        request: GenerationRequest,
        *,
        cancelled: Callable[[], bool] = _not_cancelled,
    ) -> Generator[bytes, None, None]:
        """Own the host generation slot until completion or stream close."""
        profile = self._launchable(selection)
        for feature in ("text_chat", "streaming", "cancellation"):
            profile.require_feature(feature)
        context, output, request_ms = profile.generation_limits()
        if (
            not isinstance(request.payload, bytes)
            or not 0 < len(request.payload) <= MAX_JSON_BYTES
            or type(request.max_output_tokens) is not int
            or not 0 < request.max_output_tokens <= output
        ):
            raise OwnerError(
                "invalid_request", "The request exceeds the profile limits."
            )
        deadline = monotonic() + request_ms / 1000
        adapter = self._adapter_for(profile)
        _check_cancelled(cancelled)
        with self._exclusive():
            current = self._read()
            if current is None and not self._autoload_inference:
                raise OwnerError("not_ready", "The selected allocation is not ready.")
            if current is not None and (
                current.profile.pin != profile.pin or current.phase != "ready"
            ):
                raise _busy()
            if current is None:
                # Explicit autoload may warm the approved model so its native
                # renderer exists. Token/context rejection still precedes generation.
                self._start(profile, adapter, deadline=deadline, cancelled=cancelled)
                current = self._read()
                if current is None:
                    raise _invalid_state()
            # Native rendering may itself allocate memory. Bind and admit the
            # warm allocation before counting; recheck both before dispatch.
            handle = current.handle
            if handle is None or not self._idle(current, adapter, deadline):
                raise OwnerError(
                    "not_ready", "The selected allocation is not verified idle."
                )
            self._require_generation_admission(adapter, profile, handle, deadline)
            tokens = _provider_call(
                lambda end: adapter.rendered_tokens(profile, request, end), deadline
            )
            if (
                type(tokens) is not int
                or not 0 < tokens <= context - request.max_output_tokens
            ):
                raise OwnerError(
                    "invalid_request",
                    "The rendered request exceeds the profile limits or is unsupported.",
                )
            _check_cancelled(cancelled)
            if not self._idle(current, adapter, deadline):
                raise OwnerError(
                    "not_ready", "The selected allocation is not verified idle."
                )
            self._require_generation_admission(adapter, profile, handle, deadline)
            _check_cancelled(cancelled)
            active = replace(current, phase="busy", generation_id=uuid4().hex)
            self._record(active)
            yield from self._stream(active, adapter, request, cancelled, deadline)

    @staticmethod
    def _require_generation_admission(
        adapter: ProviderAdapter, profile: Profile, handle: str, deadline: float
    ) -> None:
        if (
            _provider_call(
                lambda end: adapter.can_generate(profile, handle, end), deadline
            )
            is not True
        ):
            raise OwnerError(
                "admission_denied",
                "The adapter could not establish safe generation headroom.",
            )

    def _stream(
        self,
        active: _Reservation,
        adapter: ProviderAdapter,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Generator[bytes, None, None]:
        handle, generation_id = active.handle, active.generation_id
        if handle is None or generation_id is None:
            raise _invalid_state()
        stream: Generator[bytes, None, None] | None = None
        dispatched = False

        def dispatch(end: float) -> Generator[bytes, None, None]:
            nonlocal dispatched
            _check_cancelled(cancelled)
            dispatched = True
            return adapter.generate(
                active.profile, handle, generation_id, request, cancelled, end
            )

        try:
            stream = _provider_call(dispatch, deadline)
            while True:
                _check_cancelled(cancelled)
                chunk = _provider_call(lambda end: next(stream, None), deadline)
                _check_cancelled(cancelled)
                if chunk is None:
                    break
                if not isinstance(chunk, bytes) or len(chunk) > MAX_JSON_BYTES:
                    raise OwnerError(
                        "backend_failure", "Invalid provider output frame."
                    )
                yield chunk
            idle = self._idle(active, adapter, deadline)
            _check_cancelled(cancelled)
            if not idle:
                raise _busy()
        except BaseException as failure:
            if not dispatched:
                # No provider call could have started work under this reservation.
                self._mark_idle(active)
                raise
            # GeneratorExit and interruptions must clean up just like provider errors.
            confirmed = self._cancel(active, adapter, stream)
            if isinstance(failure, OwnerError) and cancelled():
                if not confirmed:
                    raise OwnerError(
                        "cancelled",
                        "Cancellation requested; backend stop is unverified.",
                    ) from None
                _check_cancelled(cancelled)
            raise
        self._mark_idle(active)

    def _cancel(
        self,
        active: _Reservation,
        adapter: ProviderAdapter,
        stream: Generator[bytes, None, None] | None,
    ) -> bool:
        deadline = monotonic() + active.profile.release_ms / 1000
        try:
            # The cancel reply is not proof either way. Check the allocation
            # independently if the stream closes and the cleanup budget remains.
            with suppress(OwnerError):
                self._signal_cancel(active, adapter, deadline)
            if stream is not None:
                stream.close()
            if not self._idle(active, adapter, deadline):
                return False
            self._mark_idle(active)
            return True
        except Exception:
            # Keep the busy record if close, inspection or persistence failed.
            return False

    @staticmethod
    def _signal_cancel(
        active: _Reservation, adapter: ProviderAdapter, deadline: float
    ) -> None:
        handle, generation_id = active.handle, active.generation_id
        if handle is None or generation_id is None:
            raise _invalid_state()
        _provider_call(
            lambda end: adapter.cancel_generation(
                active.profile, handle, generation_id, end
            ),
            deadline,
        )

    def _idle(
        self, current: _Reservation, adapter: ProviderAdapter, deadline: float
    ) -> bool:
        handle = current.handle
        if handle is None:
            return False
        return (
            _provider_call(
                lambda end: adapter.confirm_idle(
                    current.profile,
                    current.operation_id,
                    handle,
                    current.generation_id,
                    end,
                ),
                deadline,
            )
            is True
        )

    def _mark_idle(self, current: _Reservation) -> None:
        self._record(replace(current, phase="ready", generation_id=None))

    def reconcile(self) -> None:
        """Verify idle or absent state; never start, unload or replay."""
        with self._exclusive():
            self._reconcile(self._read())

    def _reconcile(self, current: _Reservation | None) -> _Reservation | None:
        if current is None:
            return None
        if (
            current.phase == "starting"
            and current.profile.ownership == "attached-provider"
        ):
            self._clear()  # No provider mutation or generation was permitted.
            return None
        adapter = self._adapter_for(current.profile)
        deadline = monotonic() + current.profile.release_ms / 1000
        if current.phase in ("ready", "busy") and self._idle(
            current, adapter, deadline
        ):
            if current.phase == "busy":
                current = replace(current, phase="ready", generation_id=None)
                self._record(current)
            return current
        self._confirm_release(current, adapter, deadline)
        return None

    def _start(
        self,
        profile: Profile,
        adapter: ProviderAdapter,
        *,
        deadline: float | None = None,
        cancelled: Callable[[], bool] = _not_cancelled,
    ) -> Allocation:
        startup_deadline = monotonic() + profile.startup_ms / 1000
        deadline = (
            startup_deadline if deadline is None else min(deadline, startup_deadline)
        )
        _check_cancelled(cancelled)
        if (
            _provider_call(lambda end: adapter.can_admit(profile, end), deadline)
            is not True
        ):
            raise OwnerError(
                "admission_denied", "The adapter could not establish safe admission."
            )
        _check_cancelled(cancelled)
        # Persist intent before touching the provider. A lost reply leaves a reservation.
        intent = _Reservation(profile, uuid4().hex, "starting")
        self._record(intent)
        dispatched = False

        def dispatch(end: float) -> Allocation:
            nonlocal dispatched
            _check_cancelled(cancelled)
            dispatched = True
            if profile.ownership == "attached-provider":
                return adapter.attach(profile, end)
            prepare = (
                adapter.load_model
                if profile.ownership == "managed-model"
                else adapter.start
            )
            return prepare(profile, intent.operation_id, cancelled, end)

        try:
            allocation = _provider_call(dispatch, deadline)
        except OwnerError:
            if not dispatched:
                # No adapter call began, so there is no provider work to verify.
                self._clear()
            elif cancelled():
                try:
                    self._reconcile(intent)
                except (OwnerError, OSError):
                    raise OwnerError(
                        "cancelled",
                        "Cancellation requested; load release is unverified.",
                    ) from None
            _check_cancelled(cancelled)
            raise
        if (
            not isinstance(allocation, Allocation)
            or allocation.profile_pin != profile.pin
            or not _valid_handle(allocation.handle)
        ):
            raise OwnerError(
                "backend_failure", "The selected allocation was not verified."
            )
        self._record(replace(intent, phase="ready", handle=allocation.handle))
        return allocation

    def _release(self, current: _Reservation) -> None:
        adapter = self._adapter_for(current.profile)
        deadline = monotonic() + current.profile.release_ms / 1000
        if current.phase == "busy" and not self._idle(current, adapter, deadline):
            # We hold the host lock. A live stream would have rejected the
            # operation. This can only address previously interrupted work.
            self._signal_cancel(current, adapter, deadline)
            if not self._idle(current, adapter, deadline):
                self._confirm_release(current, adapter, deadline)
                return
        if current.profile.ownership == "attached-provider":
            # Detach the guard only; the allocation still counts as external.
            self._clear()
            return
        self._record(replace(current, phase="releasing", generation_id=None))
        release = (
            adapter.unload_model
            if current.profile.ownership == "managed-model"
            else adapter.release
        )
        _provider_call(
            lambda end: release(
                current.profile, current.operation_id, current.handle, end
            ),
            deadline,
        )
        self._confirm_release(current, adapter, deadline)

    def _confirm_release(
        self, current: _Reservation, adapter: ProviderAdapter, deadline: float
    ) -> None:
        absent = _provider_call(
            lambda end: adapter.confirm_absent(
                current.profile, current.operation_id, current.handle, end
            ),
            deadline,
        )
        if absent is not True:
            raise _busy()
        self._clear()

    def _clear(self) -> None:
        self._reservation.unlink()
        self._sync_directory()
