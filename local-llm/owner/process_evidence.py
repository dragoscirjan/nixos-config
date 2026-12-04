"""Operation-fenced ownership for one operator-provisioned Darwin server.

The private journal is authority, not a cache. Never discard it to recover space or
silence an error. Closed operation IDs remain fenced across controller restarts.
"""

import fcntl
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep
from typing import Protocol, runtime_checkable

from .credentials import read_private_inference_key
from .launch_identity import OwnedServer
from .native_runtime import (
    DarwinRuntimeHost,
    NativeRuntime,
    PinnedTree,
    RuntimeHost,
    runtime_verified,
)
from .process_probe import DarwinHost, ProcessIdentity
from .profiles import OwnerError, Profile, decode_json

_OPERATION = re.compile(r"[a-f0-9]{32}")
_LIMIT = 1024 * 1024
_MAX_OPERATIONS = 512


def _unverified() -> OwnerError:
    return OwnerError("backend_failure", "Local launch evidence could not be verified.")


def _before(deadline: float) -> None:
    if monotonic() >= deadline:
        raise TimeoutError


@dataclass(frozen=True, slots=True)
class PinnedDispatcher:
    """Dedicated foreground launcher owning the private management listener."""

    executable: str
    executable_sha256: str
    argv: tuple[str, ...]
    port: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.executable, str)
            or not self.executable.startswith("/")
            or not isinstance(self.executable_sha256, str)
            or re.fullmatch(r"[a-f0-9]{64}", self.executable_sha256) is None
            or not isinstance(self.argv, tuple)
            or not 1 <= len(self.argv) <= 128
            or self.argv[0] != self.executable
            or any(not isinstance(arg, str) or "\0" in arg for arg in self.argv)
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
        ):
            raise ValueError("Invalid pinned dispatcher definition.")


@dataclass(frozen=True, slots=True)
class PinnedLlamaServer:
    """One exact, foreground, single-slot GGUF configuration; no extra arguments."""

    profile_pin: str
    executable: str
    executable_sha256: str
    model: str
    port: int
    context_size: int
    dispatcher: PinnedDispatcher
    api_key_file: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.profile_pin, str)
            or not self.profile_pin
            or not isinstance(self.executable_sha256, str)
            or re.fullmatch(r"[a-f0-9]{64}", self.executable_sha256) is None
            or any(
                not isinstance(path, str) or not path.startswith("/") or "\0" in path
                for path in (self.executable, self.model)
            )
            or (
                self.api_key_file is not None
                and (
                    not isinstance(self.api_key_file, str)
                    or not self.api_key_file.startswith("/")
                    or "\0" in self.api_key_file
                )
            )
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
            or type(self.context_size) is not int
            or not 1 <= self.context_size <= 2**20
            or not isinstance(self.dispatcher, PinnedDispatcher)
            or self.dispatcher.port == self.port
        ):
            raise ValueError("Invalid pinned llama-server definition.")

    @property
    def argv(self) -> tuple[str, ...]:
        return (
            self.executable,
            "--model",
            self.model,
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--ctx-size",
            str(self.context_size),
            "--parallel",
            "1",
        ) + (
            ("--api-key-file", self.api_key_file)
            if self.api_key_file is not None
            else ()
        )

    def argv_for(self, operation_id: str) -> tuple[str, ...]:
        return self.argv

    @property
    def digest(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class PinnedNativeWorker:
    """One fixed local target-only SDK allocation behind the journal gate."""

    profile_pin: str
    runtime: NativeRuntime
    model: PinnedTree
    model_id: str
    api_key_file: str
    template_sha256: str
    template_target: str | None
    port: int
    context_size: int
    output_size: int
    request_ms: int
    directory: str
    dispatcher: PinnedDispatcher

    def __post_init__(self) -> None:
        if (
            not isinstance(self.runtime, NativeRuntime)
            or not isinstance(self.model, PinnedTree)
            or not isinstance(self.dispatcher, PinnedDispatcher)
            or not re.fullmatch(r"[a-z0-9._-]+@sha256:[a-f0-9]{64}", self.profile_pin)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,255}", self.model_id)
            or not re.fullmatch(r"[a-f0-9]{64}", self.template_sha256)
            or any(
                not isinstance(p, str) or not p.startswith("/") or "\0" in p
                for p in (self.directory, self.api_key_file)
            )
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
            or self.port == self.dispatcher.port
            or any(
                type(n) is not int
                for n in (self.output_size, self.context_size, self.request_ms)
            )
            or not 1 <= self.output_size < self.context_size <= 2**20
            or not 1 <= self.request_ms <= 600_000
            or (
                self.template_target not in ("processor", "tokenizer")
                if self.runtime.kind == "mlx-vlm"
                else self.template_target is not None
            )
            or any(
                Path(self.model.path).is_relative_to(Path(tree.path))
                or Path(tree.path).is_relative_to(Path(self.model.path))
                for tree in (self.runtime.python, self.runtime.sdk, self.runtime.worker)
            )
        ):
            raise ValueError("Invalid approved native launch definition.")

    @property
    def executable(self) -> str:
        return str(self.runtime.interpreter)

    @property
    def executable_sha256(self) -> str:
        return self.runtime.interpreter_sha256

    @property
    def digest(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()

    def argv_for(self, operation_id: str) -> tuple[str, ...]:
        return (
            self.executable,
            "-I",
            "-S",
            "-B",
            str(self.runtime.script),
            "--directory",
            self.directory,
            "--definition",
            self.digest,
            "--port",
            str(self.port),
            "--operation",
            operation_id,
        )


LaunchDefinition = PinnedLlamaServer | PinnedNativeWorker


class ProcessHost(Protocol):
    """OS/exec boundary; unknown observations must never mean absent."""

    def boot_session(self) -> str | None: ...
    def executable_digest(self, path: str, deadline: float) -> str | None: ...
    def identity(self, pid: int) -> ProcessIdentity | None: ...
    def listener_identity(
        self, port: int, deadline: float
    ) -> ProcessIdentity | None: ...
    def argv(self, identity: ProcessIdentity) -> tuple[str, ...] | None: ...
    def owns_listener(
        self, identity: ProcessIdentity, port: int, deadline: float
    ) -> bool: ...
    def group_absent(self, pgid: int) -> bool: ...
    def pid_absent(self, pid: int) -> bool: ...
    def port_free(self, port: int, deadline: float) -> bool: ...
    def parent_identity(self) -> ProcessIdentity | None: ...
    def begin_group(self) -> ProcessIdentity: ...
    def exec(self, argv: tuple[str, ...]) -> None: ...


@runtime_checkable
class NativeExecHost(Protocol):
    def exec_native(self, argv: tuple[str, ...]) -> None: ...


class _Store:
    def __init__(self, directory: Path, *, wait: bool = False) -> None:
        self.directory = directory.absolute()
        self._wait = wait

    @contextmanager
    def locked(self, deadline: float, *, wait: bool = False) -> Iterator[None]:
        _before(deadline)
        info = self.directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise _unverified()
        fd = os.open(
            self.directory / "launch.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
            ):
                raise _unverified()
            while True:
                _before(deadline)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if not (wait or self._wait):
                        raise
                    sleep(min(0.01, max(0, deadline - monotonic())))
            _before(deadline)
            yield
            _before(deadline)
        finally:
            os.close(fd)

    def read(self, name: str) -> object:
        fd = os.open(self.directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
                or info.st_nlink != 1
            ):
                raise _unverified()
            data = source.read(_LIMIT + 1)
        if len(data) > _LIMIT:
            raise _unverified()
        return decode_json(data)

    def write(self, name: str, row: object) -> None:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.directory, delete=False
        ) as staged:
            path = Path(staged.name)
            try:
                json.dump(row, staged, allow_nan=False)
                staged.flush()
                os.fsync(staged.fileno())
                os.replace(path, self.directory / name)
                directory = os.open(
                    self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                )
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                path.unlink(missing_ok=True)


def _definition(store: _Store) -> LaunchDefinition:
    value = store.read("definition.json")
    if not isinstance(value, dict):
        raise _unverified()
    dispatcher = value.get("dispatcher")
    if not isinstance(dispatcher, dict) or not isinstance(dispatcher.get("argv"), list):
        raise _unverified()
    value["dispatcher"] = PinnedDispatcher(
        **{**dispatcher, "argv": tuple(dispatcher["argv"])}
    )
    if "runtime" in value:
        runtime = value["runtime"]
        if not isinstance(runtime, dict) or not isinstance(value.get("model"), dict):
            raise _unverified()
        for tree in ("python", "sdk", "worker"):
            row = runtime.get(tree)
            if not isinstance(row, dict):
                raise _unverified()
            runtime[tree] = PinnedTree(**row)
        value["runtime"] = NativeRuntime(**runtime)
        value["model"] = PinnedTree(**value["model"])
        definition = PinnedNativeWorker(**value)
        if Path(definition.directory) != store.directory.resolve(strict=True):
            raise _unverified()
        return definition
    return PinnedLlamaServer(**value)


def _journal(store: _Store, definition: LaunchDefinition, host: ProcessHost) -> dict:
    row = store.read("launches.json")
    boot = host.boot_session()
    if (
        not isinstance(row, dict)
        or set(row) != {"version", "definition_sha256", "boot_session", "operations"}
        or type(row["version"]) is not int
        or row["version"] != 1
        or row["definition_sha256"] != definition.digest
        or not boot
        or row["boot_session"] != boot
        or not isinstance(row["operations"], dict)
        or len(row["operations"]) > _MAX_OPERATIONS
    ):
        raise _unverified()
    for operation, record in row["operations"].items():
        if (
            not isinstance(operation, str)
            or not _OPERATION.fullmatch(operation)
            or not isinstance(record, dict)
            or set(record) != {"closed", "leader", "dispatcher", "management_pending"}
            or type(record["closed"]) is not bool
            or type(record["management_pending"]) is not bool
        ):
            raise _unverified()
        dispatcher = record["dispatcher"]
        if (
            not isinstance(dispatcher, dict)
            or set(dispatcher) != {"pid", "pgid", "uid", "birth_us"}
            or any(type(v) is not int for v in dispatcher.values())
            or not 1 < dispatcher["pid"] == dispatcher["pgid"] < 2**31
            or dispatcher["uid"] < 0
            or dispatcher["birth_us"] <= 0
        ):
            raise _unverified()
        leader = record["leader"]
        if leader is not None and (
            not isinstance(leader, dict)
            or set(leader) != {"pid", "pgid", "uid", "birth_us"}
            or any(type(v) is not int for v in leader.values())
            or not 1 < leader["pid"] == leader["pgid"] < 2**31
            or leader["uid"] < 0
            or leader["birth_us"] <= 0
        ):
            raise _unverified()
    return row


def provision_evidence(
    directory: Path, definition: LaunchDefinition, *, host: ProcessHost | None = None
) -> None:
    """Explicit first-use provisioning only; never initialize a missing live journal."""
    host = host or DarwinHost()
    store = _Store(directory)
    if isinstance(definition, PinnedNativeWorker) and Path(
        definition.directory
    ) != store.directory.resolve(strict=True):
        raise _unverified()
    # Even a leftover lock means this is not a fresh provisioning directory.
    if any(directory.iterdir()):
        raise _unverified()
    with store.locked(monotonic() + 5):
        if any(path.name != "launch.lock" for path in directory.iterdir()):
            raise _unverified()
        boot = host.boot_session()
        if not boot:
            raise _unverified()
        store.write("definition.json", asdict(definition))
        store.write(
            "launches.json",
            {
                "version": 1,
                "definition_sha256": definition.digest,
                "boot_session": boot,
                "operations": {},
            },
        )


def _private_key_ready(definition: LaunchDefinition, deadline: float) -> bool:
    if definition.api_key_file is None:
        return False
    try:
        read_private_inference_key(definition.api_key_file, deadline)
        return True
    except OwnerError:
        return False


def _handle(operation: str, leader: dict) -> str:
    return sha256(json.dumps([operation, leader], sort_keys=True).encode()).hexdigest()


class DarwinLocalProcessEvidence:
    """Durable gate plus independent OS evidence, for one immutable definition.

    host_admission is the trusted host policy for external inventory/headroom.
    It is required, not silently replaced by the launcher instance limit.
    """

    operation_fenced = True

    def __init__(
        self,
        directory: Path,
        definition: LaunchDefinition,
        *,
        host_admission: Callable[[float], bool] | None = None,
        profile_admission: Callable[[Profile, float], bool] | None = None,
        host: ProcessHost | None = None,
        runtime_host: RuntimeHost | None = None,
    ) -> None:
        self._store = _Store(directory, wait=isinstance(definition, PinnedNativeWorker))
        self._definition = definition
        self._host = host or DarwinHost()
        if (host_admission is None) == (profile_admission is None):
            raise ValueError("Exactly one host admission policy is required.")
        self._host_admission = host_admission
        self._profile_admission = profile_admission
        self._runtime_host = (
            runtime_host if runtime_host is not None else DarwinRuntimeHost()
        )

    def _read(self, profile: Profile) -> dict:
        if (
            profile.pin != self._definition.profile_pin
            or profile.ownership != "managed-provider"
            or _definition(self._store) != self._definition
        ):
            raise _unverified()
        description = profile.describe()
        mode = description["mode"]
        if not isinstance(mode, dict) or mode.get("kind") != "target-only":
            raise OwnerError(
                "unsupported_feature",
                "This launch definition supports target-only execution.",
            )
        if isinstance(self._definition, PinnedNativeWorker):
            execution = description["execution"]
            runtime = execution.get("runtime") if isinstance(execution, dict) else None
            format_ = description["format"]
            capabilities = description["capabilities"]
            if (
                profile.provider_kind != self._definition.runtime.kind
                or not isinstance(runtime, dict)
                or runtime.get("platform") != "aarch64-darwin"
                or not isinstance(format_, dict)
                or format_.get("template")
                != "sha256:" + self._definition.template_sha256
                or profile.generation_limits()
                != (
                    self._definition.context_size,
                    self._definition.output_size,
                    self._definition.request_ms,
                )
                or not isinstance(capabilities, dict)
                or any(
                    feature.get("state") == "supported"
                    for name, feature in capabilities.items()
                    if name not in ("text_chat", "streaming", "cancellation")
                )
            ):
                raise OwnerError(
                    "unsupported_feature",
                    "The native launch definition does not support this profile.",
                )
        return _journal(self._store, self._definition, self._host)

    def _clean(self, row: dict, profile: Profile, deadline: float) -> bool:
        definition = self._definition
        return (
            all(
                record["closed"] and self._released(record)
                for record in row["operations"].values()
            )
            and len(row["operations"]) < _MAX_OPERATIONS
            and _private_key_ready(definition, deadline)
            and self._host.executable_digest(definition.executable, deadline)
            == definition.executable_sha256
            and self._host.port_free(definition.port, deadline) is True
            and (
                self._profile_admission(profile, deadline) is True
                if self._profile_admission is not None
                else self._host_admission is not None
                and self._host_admission(deadline) is True
            )
        )

    def _identity_absent(self, identity: dict) -> bool:
        return (
            self._host.group_absent(identity["pgid"]) is True
            and self._host.pid_absent(identity["pid"]) is True
        )

    def _released(self, record: dict) -> bool:
        leader = record["leader"]
        # A gate cannot fence an HTTP handler that has not read its arguments,
        # or a lost stop request that could target a future allocation. Only the
        # old dispatcher's disappearance closes that uncertainty independently.
        if (
            record["management_pending"] or leader is None
        ) and not self._identity_absent(record["dispatcher"]):
            return False
        return leader is None or self._identity_absent(leader)

    def _dispatcher(self, deadline: float) -> dict:
        pin = self._definition.dispatcher
        identity = self._host.listener_identity(pin.port, deadline)
        if (
            identity is None
            or identity.pid != identity.pgid
            or identity.uid != os.geteuid()
            or identity.executable != pin.executable
            or self._host.argv(identity) != pin.argv
            or self._host.executable_digest(pin.executable, deadline)
            != pin.executable_sha256
            or self._host.owns_listener(identity, pin.port, deadline) is not True
            or self._host.identity(identity.pid) != identity
        ):
            raise _unverified()
        return {
            key: value for key, value in asdict(identity).items() if key != "executable"
        }

    def management_endpoint_owned(
        self, port: int, deadline: float, operation_id: str | None = None
    ) -> bool:
        if port != self._definition.dispatcher.port:
            return False
        try:
            with self._store.locked(deadline, wait=True):
                if _definition(self._store) != self._definition:
                    return False
                row = _journal(self._store, self._definition, self._host)
                dispatcher = self._dispatcher(deadline)
                if operation_id is None:
                    return True
                record = row["operations"].get(operation_id)
                return (
                    record is not None
                    and record["management_pending"] is True
                    and record["dispatcher"] == dispatcher
                )
        except TimeoutError:
            raise
        except (OwnerError, OSError, ValueError, TypeError, KeyError):
            return False

    def readiness_matches(
        self, profile: Profile, endpoint: tuple[int, str | None] | None
    ) -> bool:
        definition = self._definition
        return (
            profile.pin == definition.profile_pin
            and bool(definition.api_key_file)
            and endpoint == (definition.port, definition.api_key_file)
        )

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        with self._store.locked(deadline):
            if not self._clean(self._read(profile), profile, deadline):
                return False
        return not isinstance(self._definition, PinnedNativeWorker) or runtime_verified(
            self._definition.runtime, deadline, host=self._runtime_host
        )

    def record_intent(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        with self._store.locked(deadline):
            row = self._read(profile)
            if (
                not _OPERATION.fullmatch(operation_id)
                or operation_id in row["operations"]
                or not self._clean(row, profile, deadline)
            ):
                raise _unverified()
            row["operations"][operation_id] = {
                "closed": False,
                "leader": None,
                "dispatcher": self._dispatcher(deadline),
                "management_pending": True,
            }
            self._store.write("launches.json", row)

    def _management(
        self, profile: Profile, operation_id: str, pending: bool, deadline: float
    ) -> None:
        # The start handler may return while the gate is still holding the lock
        # through exec. Wait to record its reply; do not resend the request.
        with self._store.locked(deadline, wait=not pending):
            row = self._read(profile)
            record = row["operations"].get(operation_id)
            if (
                record is None
                or record["management_pending"] is pending
                or self._dispatcher(deadline) != record["dispatcher"]
            ):
                raise _unverified()
            record["management_pending"] = pending
            self._store.write("launches.json", row)

    def record_management_intent(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        self._management(profile, operation_id, True, deadline)

    def record_management_reply(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> None:
        self._management(profile, operation_id, False, deadline)

    def observe(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        return self._observe(
            profile, operation_id, deadline, require_listener=True, wait_for_gate=True
        )

    def observe_for_stop(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        # A native worker may be stuck in trusted SDK preload before binding.
        # Exact group/exec authority is sufficient to stop, never to send HTTP.
        return self._observe(
            profile,
            operation_id,
            deadline,
            require_listener=not isinstance(self._definition, PinnedNativeWorker),
        )

    def _observe(
        self,
        profile: Profile,
        operation_id: str,
        deadline: float,
        *,
        require_listener: bool,
        wait_for_gate: bool = False,
    ) -> OwnedServer | None:
        with self._store.locked(deadline, wait=wait_for_gate):
            record = self._read(profile)["operations"].get(operation_id)
            if record is None or record["leader"] is None:
                return None
            leader = record["leader"]
            expected = ProcessIdentity(**leader, executable=self._definition.executable)
            if (
                self._dispatcher(deadline) != record["dispatcher"]
                or self._host.identity(expected.pid) != expected
                or self._host.argv(expected) != self._definition.argv_for(operation_id)
                or self._host.executable_digest(expected.executable, deadline)
                != self._definition.executable_sha256
                or (
                    require_listener
                    and self._host.owns_listener(
                        expected, self._definition.port, deadline
                    )
                    is not True
                )
                or self._host.identity(expected.pid) != expected
                or self._host.argv(expected) != self._definition.argv_for(operation_id)
            ):
                return None
            return OwnedServer(
                profile.pin,
                operation_id,
                _handle(operation_id, leader),
                self._definition.port,
            )

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        with self._store.locked(deadline):
            row = self._read(profile)
            record = row["operations"].get(operation_id)
            if record is None:
                # No configure or launch mutation precedes durable journal intent.
                return (
                    handle is None
                    and _OPERATION.fullmatch(operation_id) is not None
                    and self._host.port_free(self._definition.port, deadline) is True
                )
            if handle is not None and (
                record["leader"] is None
                or handle != _handle(operation_id, record["leader"])
            ):
                return False
            # Fence before checking absence. The entrypoint holds this same lock
            # through exec, so no successful pre-exec claim can be overlooked.
            if not record["closed"]:
                record["closed"] = True
                self._store.write("launches.json", row)
            return (
                self._released(record)
                and self._host.port_free(self._definition.port, deadline) is True
                and self._released(record)
            )


def launch_once(
    directory: Path,
    operation_id: str,
    port: int,
    *,
    host: ProcessHost | None = None,
    runtime_host: RuntimeHost | None = None,
) -> None:
    """Entrypoint capability: claim exactly one operation and exec its pinned argv.

    The non-inherited lock remains held until exec, including durable group
    recording. A late invocation for a closed operation can never execute.
    """
    host = host or DarwinHost()
    store = _Store(directory, wait=True)
    deadline = monotonic() + 5
    with store.locked(deadline):
        definition = _definition(store)
        _claimable(store, host, definition, operation_id, port, deadline)
    native_exec = None
    if isinstance(definition, PinnedNativeWorker):
        if not isinstance(host, NativeExecHost):
            raise _unverified()
        native_exec = host.exec_native
        # Do not hold the journal lock while hashing. A concurrent release can
        # close the gate; the second check below must then reject this launch.
        deadline = monotonic() + 120
        if not runtime_verified(
            definition.runtime, deadline, host=runtime_host or DarwinRuntimeHost()
        ):
            raise _unverified()
    with store.locked(deadline):
        if _definition(store) != definition:
            raise _unverified()
        row, record = _claimable(store, host, definition, operation_id, port, deadline)
        identity = host.begin_group()
        if identity.pid != identity.pgid or identity.uid != os.geteuid():
            raise _unverified()
        record["leader"] = {
            key: value for key, value in asdict(identity).items() if key != "executable"
        }
        store.write("launches.json", row)
        _before(deadline)
        execute = host.exec if native_exec is None else native_exec
        execute(definition.argv_for(operation_id))


def _claimable(
    store: _Store,
    host: ProcessHost,
    definition: LaunchDefinition,
    operation_id: str,
    port: int,
    deadline: float,
) -> tuple[dict, dict]:
    row = _journal(store, definition, host)
    record = row["operations"].get(operation_id)
    if (
        record is None
        or record["closed"]
        or record["leader"] is not None
        or port != definition.port
        or not _private_key_ready(definition, deadline)
        or host.executable_digest(definition.executable, deadline)
        != definition.executable_sha256
    ):
        raise _unverified()
    parent = host.parent_identity()
    expected_parent = ProcessIdentity(
        **record["dispatcher"], executable=definition.dispatcher.executable
    )
    if (
        parent is None
        or parent != expected_parent
        or host.identity(parent.pid) != parent
        or host.argv(parent) != definition.dispatcher.argv
    ):
        raise _unverified()
    return row, record


def authorize_native_worker(
    directory: Path,
    operation_id: str,
    port: int,
    definition_sha256: str,
    *,
    pid: int,
    host: ProcessHost,
    deadline: float,
) -> tuple[PinnedNativeWorker, str]:
    """Prove this is the operation's exact exec'd leader, not a direct invocation."""
    store = _Store(directory, wait=True)
    with store.locked(deadline):
        definition = _definition(store)
        if (
            not isinstance(definition, PinnedNativeWorker)
            or definition.digest != definition_sha256
            or port != definition.port
        ):
            raise _unverified()
        record = _journal(store, definition, host)["operations"].get(operation_id)
        if record is None or record["closed"] or record["leader"] is None:
            raise _unverified()
        leader = record["leader"]
        expected = ProcessIdentity(**leader, executable=definition.executable)
        if (
            expected.pid != pid
            or expected.uid != os.geteuid()
            or host.identity(pid) != expected
            or host.argv(expected) != definition.argv_for(operation_id)
            or host.parent_identity()
            != ProcessIdentity(
                **record["dispatcher"], executable=definition.dispatcher.executable
            )
            or host.identity(pid) != expected
        ):
            raise _unverified()
        return definition, _handle(operation_id, leader)
