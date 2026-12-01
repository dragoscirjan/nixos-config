"""Guard adapter for a managed, single-model foreground server."""

from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass
from time import monotonic, sleep
from typing import Protocol

from .launcher import verify_managed_server_model
from .profiles import OwnerError, Profile
from .runtime import Allocation, GenerationRequest


@dataclass(frozen=True, slots=True)
class OwnedServer:
    """Driver-verified launch identity and its assigned loopback port."""

    profile_pin: str
    operation_id: str
    handle: str
    port: int


class ForegroundLauncher(Protocol):
    """Trusted launch driver; honor each absolute monotonic deadline.

    Resolve only approved launch definitions for exact profile pins. Keep enough
    operation-scoped evidence to distinguish stale identities and unknown ownership.
    Keep the endpoint private and exclude independent work that bypasses the guard.
    Caller-provided model names and a listening port are not ownership evidence.
    """

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        """Check launch authorization, host headroom and inventory without mutation."""
        ...

    def launch(self, profile: Profile, operation_id: str, deadline: float) -> None:
        """Dispatch only this launch, recording its identity even if the reply is lost."""
        ...

    def observe(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        """Verify ownership of the launch and its endpoint; None is not release."""
        ...

    def stop(self, profile: Profile, server: OwnedServer, deadline: float) -> None:
        """Revalidate ownership at mutation time and stop only this allocation."""
        ...

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        """Prove this operation cannot leave work or allocations, even after restart."""
        ...


def _unsupported() -> OwnerError:
    return OwnerError(
        "unsupported_feature", "This adapter supports managed lifecycle only."
    )


class ManagedForegroundAdapter:
    """Connect a trusted launcher to RuntimeGuard; inference remains disabled."""

    def __init__(
        self, launcher: ForegroundLauncher, served_model_ids: Mapping[str, str]
    ) -> None:
        self._launcher = launcher
        self._served_model_ids = dict(served_model_ids)

    def _model_id(self, profile: Profile) -> str | None:
        if profile.ownership == "managed-provider":
            return self._served_model_ids.get(profile.pin) or None
        return None

    def _owned(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> OwnedServer | None:
        server = self._launcher.observe(profile, operation_id, deadline)
        if server is not None and (
            server.profile_pin != profile.pin
            or server.operation_id != operation_id
            or not server.handle
            or (handle is not None and server.handle != handle)
        ):
            raise OwnerError(
                "backend_failure", "Managed server ownership could not be verified."
            )
        return server

    def _ready(
        self, profile: Profile, server: OwnedServer, model_id: str, deadline: float
    ) -> bool:
        try:
            verify_managed_server_model(
                port=server.port, expected_model_id=model_id, deadline=deadline
            )
        except OwnerError as error:
            if error.code != "not_ready":
                raise
            return False
        if self._owned(profile, server.operation_id, server.handle, deadline) != server:
            raise OwnerError(
                "backend_failure",
                "Ownership changed during managed readiness verification.",
            )
        return True

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        return (
            self._model_id(profile) is not None
            and self._launcher.can_admit(profile, deadline) is True
        )

    def start(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        model_id = self._model_id(profile)
        if model_id is None:
            raise _unsupported()
        if cancelled():
            raise InterruptedError
        self._launcher.launch(profile, operation_id, deadline)
        while True:
            if cancelled():
                raise InterruptedError
            if monotonic() >= deadline:
                raise TimeoutError
            server = self._owned(profile, operation_id, None, deadline)
            if server is not None and self._ready(profile, server, model_id, deadline):
                if cancelled():
                    raise InterruptedError
                return Allocation(profile.pin, server.handle)
            sleep(max(0, min(0.05, deadline - monotonic())))

    def release(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        if self._model_id(profile) is None:
            raise _unsupported()
        server = self._owned(profile, operation_id, handle, deadline)
        if server is not None:
            self._launcher.stop(profile, server, deadline)

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return (
            self._model_id(profile) is not None
            and self._owned(profile, operation_id, handle, deadline) is None
            and self._launcher.confirm_absent(profile, operation_id, handle, deadline)
            is True
        )

    def confirm_idle(
        self,
        profile: Profile,
        operation_id: str,
        handle: str,
        generation_id: str | None,
        deadline: float,
    ) -> bool:
        model_id = self._model_id(profile)
        if model_id is None or generation_id is not None:
            return False
        server = self._owned(profile, operation_id, handle, deadline)
        return server is not None and self._ready(profile, server, model_id, deadline)

    def attach(self, profile: Profile, deadline: float) -> Allocation:
        raise _unsupported()

    def load_model(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        raise _unsupported()

    def unload_model(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        raise _unsupported()

    def can_generate(self, profile: Profile, handle: str, deadline: float) -> bool:
        return False

    def rendered_tokens(
        self, profile: Profile, request: GenerationRequest, deadline: float
    ) -> int | None:
        return None

    def generate(
        self,
        profile: Profile,
        handle: str,
        generation_id: str,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Generator[bytes, None, None]:
        raise _unsupported()

    def cancel_generation(
        self, profile: Profile, handle: str, generation_id: str, deadline: float
    ) -> None:
        raise _unsupported()
