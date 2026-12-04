"""Identity-bound attached HTTP inference. Never manage the external service."""

import json
import re
from collections.abc import Callable, Generator
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256

from .inference import LlamaCppChat
from .process_evidence import ProcessHost
from .process_probe import DarwinHost, ProcessIdentity
from .profiles import OwnerError, Profile
from .runtime import Allocation, GenerationRequest


def _unsupported() -> OwnerError:
    return OwnerError(
        "unsupported_feature",
        "Attached inference grants no provider or model lifecycle authority.",
    )


@dataclass(frozen=True, slots=True)
class AttachedProcessBinding:
    """Operator-reviewed external process, not identity inferred from HTTP model ID."""

    profile_pin: str
    process: ProcessIdentity
    argv: tuple[str, ...]
    executable_sha256: str
    port: int
    boot_session: str

    def __post_init__(self) -> None:
        if (
            not self.profile_pin
            or not self.boot_session
            or not isinstance(self.process, ProcessIdentity)
            or not 1 < self.process.pid == self.process.pgid < 2**31
            or self.process.birth_us <= 0
            or self.process.uid < 0
            or not self.process.executable.startswith("/")
            or not isinstance(self.argv, tuple)
            or not 1 <= len(self.argv) <= 128
            or any(not isinstance(arg, str) or "\0" in arg for arg in self.argv)
            or self.argv[0] != self.process.executable
            or re.fullmatch(r"[a-f0-9]{64}", self.executable_sha256) is None
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
        ):
            raise ValueError("Invalid attached process binding.")

    @property
    def handle(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


class DarwinAttachedEvidence:
    """Read-only evidence. This class has no start, exec or termination operation."""

    def __init__(
        self, binding: AttachedProcessBinding, *, host: ProcessHost | None = None
    ):
        self.binding = binding
        self.port = binding.port
        self._host = host or DarwinHost()

    def observe(self, profile: Profile, deadline: float) -> str | None:
        binding = self.binding
        process = binding.process
        if (
            profile.pin != binding.profile_pin
            or profile.ownership != "attached-provider"
            or self._host.boot_session() != binding.boot_session
            or self._host.identity(process.pid) != process
            or self._host.argv(process) != binding.argv
            or self._host.executable_digest(process.executable, deadline)
            != binding.executable_sha256
            or self._host.owns_listener(process, binding.port, deadline) is not True
            or self._host.identity(process.pid) != process
            or self._host.argv(process) != binding.argv
        ):
            return None
        return binding.handle

    def confirm_absent(
        self, profile: Profile, handle: str | None, deadline: float
    ) -> bool:
        binding = self.binding
        boot = self._host.boot_session()
        # The handle binds the old boot. A known current boot need not be that
        # old boot to prove absence, but cannot change during the probes.
        return (
            profile.pin == binding.profile_pin
            and profile.ownership == "attached-provider"
            and handle == binding.handle
            and bool(boot)
            and self._host.pid_absent(binding.process.pid) is True
            and self._host.group_absent(binding.process.pgid) is True
            and self._host.port_free(binding.port, deadline) is True
            and self._host.pid_absent(binding.process.pid) is True
            and self._host.group_absent(binding.process.pgid) is True
            and self._host.boot_session() == boot
        )


class AttachedHTTPAdapter:
    """Attach/detach and generate only, under an exclusive qualified request window.

    The native token and idle APIs are explicit conformance requirements. Merely
    advertising OpenAI-compatible routes cannot grant these capabilities.
    """

    def __init__(
        self,
        profile_pin: str,
        inference: LlamaCppChat,
        evidence: DarwinAttachedEvidence,
        *,
        host_admission: Callable[[Profile, float], bool],
        generation_admission: Callable[[Profile, float], bool],
    ):
        if (
            evidence.port != inference.port
            or evidence.binding.profile_pin != profile_pin
        ):
            raise ValueError("The attached endpoint bindings must agree.")
        self._pin = profile_pin
        self._inference = inference
        self._evidence = evidence
        self._host_admission = host_admission
        self._generation_admission = generation_admission

    def _identity(self, profile: Profile, deadline: float) -> str | None:
        if profile.pin != self._pin or profile.ownership != "attached-provider":
            return None
        return self._evidence.observe(profile, deadline)

    def _ready(self, profile: Profile, handle: str, deadline: float) -> bool:
        if self._identity(profile, deadline) != handle:
            return False
        # This is a readiness probe only, never ownership or mutation authority.
        self._inference.verify_model(
            deadline, verify=lambda: self._identity(profile, deadline) == handle
        )
        return self._identity(profile, deadline) == handle

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        handle = self._identity(profile, deadline)
        return (
            handle is not None
            and self._host_admission(profile, deadline) is True
            and self._ready(profile, handle, deadline)
            and self._inference.idle(
                handle,
                None,
                deadline,
                verify=lambda: self._identity(profile, deadline) == handle,
            )
        )

    def attach(self, profile: Profile, deadline: float) -> Allocation:
        if not self.can_admit(profile, deadline):
            raise OwnerError(
                "admission_denied", "The attached endpoint could not be verified."
            )
        handle = self._identity(profile, deadline)
        if handle is None:
            raise OwnerError("backend_failure", "The attached identity changed.")
        return Allocation(profile.pin, handle)

    def confirm_idle(
        self,
        profile: Profile,
        operation_id: str,
        handle: str,
        generation_id: str | None,
        deadline: float,
    ) -> bool:
        return self._ready(profile, handle, deadline) and self._inference.idle(
            handle,
            generation_id,
            deadline,
            verify=lambda: self._identity(profile, deadline) == handle,
        )

    def can_generate(self, profile: Profile, handle: str, deadline: float) -> bool:
        return (
            self._identity(profile, deadline) == handle
            and self._generation_admission(profile, deadline) is True
        )

    def rendered_tokens(
        self, profile: Profile, request: GenerationRequest, deadline: float
    ) -> int | None:
        handle = self._identity(profile, deadline)
        if handle is None or not self._ready(profile, handle, deadline):
            return None
        count = self._inference.rendered_tokens(
            profile,
            request,
            deadline,
            verify=lambda: self._identity(profile, deadline) == handle,
        )
        if self._identity(profile, deadline) != handle:
            raise OwnerError(
                "backend_failure", "The attached identity changed during counting."
            )
        return count

    def generate(
        self,
        profile: Profile,
        handle: str,
        generation_id: str,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Generator[bytes, None, None]:
        if self._identity(profile, deadline) != handle:
            raise OwnerError(
                "backend_failure", "The attached identity could not be verified."
            )
        with closing(
            self._inference.generate(
                profile,
                handle,
                generation_id,
                request,
                cancelled,
                deadline,
                verify=lambda: self._identity(profile, deadline) == handle,
            )
        ) as stream:
            for frame in stream:
                if self._identity(profile, deadline) != handle:
                    raise OwnerError(
                        "backend_failure",
                        "The attached identity changed during generation.",
                    )
                yield frame

    def cancel_generation(
        self, profile: Profile, handle: str, generation_id: str, deadline: float
    ) -> None:
        self._inference.cancel(handle, generation_id, deadline)

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return self._evidence.confirm_absent(profile, handle, deadline)

    def start(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        raise _unsupported()

    def load_model(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        raise _unsupported()

    def release(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        raise _unsupported()

    def unload_model(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        raise _unsupported()
