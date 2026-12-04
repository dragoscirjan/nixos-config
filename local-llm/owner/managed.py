"""Guard adapter for a managed, single-model foreground server."""

from collections.abc import Callable, Generator, Mapping
from contextlib import closing
from time import monotonic, sleep
from typing import Protocol

from .inference import LlamaCppChat
from .launch_identity import OwnedServer as OwnedServer
from .launcher import verify_managed_server_model
from .profiles import OwnerError, Profile
from .runtime import Allocation, GenerationRequest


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
    """Connect a trusted launcher and explicitly qualified inference to RuntimeGuard."""

    def __init__(
        self,
        launcher: ForegroundLauncher,
        served_model_ids: Mapping[str, str],
        *,
        inference: Mapping[str, LlamaCppChat] | None = None,
        generation_admission: Callable[[Profile, OwnedServer, float], bool]
        | None = None,
    ) -> None:
        self._launcher = launcher
        self._served_model_ids = dict(served_model_ids)
        self._inference = dict(inference or {})
        self._generation_admission = generation_admission
        self._active: dict[str, OwnedServer] = {}

    def _model_id(self, profile: Profile) -> str | None:
        if profile.ownership == "managed-provider":
            return self._served_model_ids.get(profile.pin) or None
        return None

    def _owned(
        self,
        profile: Profile,
        operation_id: str,
        handle: str | None,
        deadline: float,
        *,
        for_stop: bool = False,
    ) -> OwnedServer | None:
        observe = (
            getattr(self._launcher, "observe_for_stop", self._launcher.observe)
            if for_stop
            else self._launcher.observe
        )
        server = observe(profile, operation_id, deadline)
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
            inference = self._inference.get(profile.pin)
            if inference is None:
                verify_managed_server_model(
                    port=server.port,
                    expected_model_id=model_id,
                    deadline=deadline,
                    verify=lambda: (
                        self._owned(
                            profile, server.operation_id, server.handle, deadline
                        )
                        == server
                    ),
                )
            elif self._bound(profile, server, inference):
                inference.verify_allocation(
                    server.handle,
                    deadline,
                    verify=lambda: (
                        self._owned(
                            profile, server.operation_id, server.handle, deadline
                        )
                        == server
                    ),
                )
            else:
                raise OwnerError(
                    "backend_failure", "Inference and ownership bindings disagree."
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

    def _readiness_bound(self, profile: Profile, model_id: str) -> bool:
        matches = getattr(self._launcher, "readiness_matches", None)
        if matches is None:
            return True
        inference = self._inference.get(profile.pin)
        endpoint = (
            inference.readiness_endpoint
            if inference is not None and inference.model_id == model_id
            else None
        )
        return matches(profile, endpoint) is True

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        model_id = self._model_id(profile)
        return (
            model_id is not None
            and self._readiness_bound(profile, model_id)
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
        if not self._readiness_bound(profile, model_id):
            raise OwnerError(
                "admission_denied", "Authenticated readiness is not bound."
            )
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
                self._active[profile.pin] = server
                return Allocation(profile.pin, server.handle)
            sleep(max(0, min(0.05, deadline - monotonic())))

    def release(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        if self._model_id(profile) is None:
            raise _unsupported()
        server = self._owned(profile, operation_id, handle, deadline, for_stop=True)
        if server is not None:
            self._launcher.stop(profile, server, deadline)
        self._active.pop(profile.pin, None)

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return (
            self._model_id(profile) is not None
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
        if model_id is None:
            return False
        server = self._owned(profile, operation_id, handle, deadline)
        if server is None or not self._ready(profile, server, model_id, deadline):
            return False
        # Cache ownership, not idle authority: a reconstructed controller may
        # need to fence recorded work before the separate idle proof succeeds.
        self._active[profile.pin] = server
        inference = self._inference.get(profile.pin)
        if inference is not None:
            if not self._bound(profile, server, inference) or not inference.idle(
                handle,
                generation_id,
                deadline,
                verify=lambda: (
                    self._owned(profile, server.operation_id, server.handle, deadline)
                    == server
                ),
            ):
                return False
        elif generation_id is not None:
            return False
        self._active[profile.pin] = server
        return True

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

    def _bound(
        self, profile: Profile, server: OwnedServer, inference: LlamaCppChat
    ) -> bool:
        return inference.port == server.port and inference.model_id == self._model_id(
            profile
        )

    def _generation_server(
        self, profile: Profile, deadline: float
    ) -> OwnedServer | None:
        server = self._active.get(profile.pin)
        inference = self._inference.get(profile.pin)
        if (
            server is None
            or inference is None
            or not self._bound(profile, server, inference)
        ):
            return None
        return (
            server
            if self._owned(profile, server.operation_id, server.handle, deadline)
            == server
            else None
        )

    def can_generate(self, profile: Profile, handle: str, deadline: float) -> bool:
        server = self._generation_server(profile, deadline)
        return (
            server is not None
            and server.handle == handle
            and self._generation_admission is not None
            and self._generation_admission(profile, server, deadline) is True
            and self._inference[profile.pin].generation_available(
                handle,
                deadline,
                verify=lambda: self._generation_server(profile, deadline) == server,
            )
            is True
        )

    def rendered_tokens(
        self, profile: Profile, request: GenerationRequest, deadline: float
    ) -> int | None:
        server = self._generation_server(profile, deadline)
        if server is None:
            return None
        tokens = self._inference[profile.pin].rendered_tokens(
            profile,
            request,
            deadline,
            verify=lambda: self._generation_server(profile, deadline) == server,
        )
        if self._generation_server(profile, deadline) != server:
            raise OwnerError(
                "backend_failure", "Ownership changed during token counting."
            )
        return tokens

    def generate(
        self,
        profile: Profile,
        handle: str,
        generation_id: str,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Generator[bytes, None, None]:
        server = self._generation_server(profile, deadline)
        if server is None or server.handle != handle:
            raise _unsupported()
        with closing(
            self._inference[profile.pin].generate(
                profile,
                handle,
                generation_id,
                request,
                cancelled,
                deadline,
                verify=lambda: self._generation_server(profile, deadline) == server,
            )
        ) as stream:
            for frame in stream:
                if self._generation_server(profile, deadline) != server:
                    raise OwnerError(
                        "backend_failure", "Ownership changed during generation."
                    )
                yield frame

    def cancel_generation(
        self, profile: Profile, handle: str, generation_id: str, deadline: float
    ) -> None:
        inference = self._inference.get(profile.pin)
        if inference is not None:
            server = self._active.get(profile.pin)
            inference.cancel(
                handle,
                generation_id,
                deadline,
                verify=lambda: (
                    server is not None
                    and server.handle == handle
                    and self._generation_server(profile, deadline) == server
                ),
            )
