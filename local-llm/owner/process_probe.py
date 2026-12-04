"""Darwin observations and the OS boundary for the operation-fenced entrypoint."""

import ctypes
import errno
import os
import resource
import socket
import stat
import struct
import subprocess
import sys
import uuid
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from time import monotonic


@dataclass(frozen=True, slots=True)
class ProcessIdentity:
    pid: int
    pgid: int
    uid: int
    birth_us: int
    executable: str


# Darwin SDK sys/proc_info.h: PROC_PIDTBSDINFO and struct proc_bsdinfo.
_PROC_PIDTBSDINFO = 3
_BSD_INFO_SIZE = 136


@lru_cache(maxsize=1)
def _libproc() -> ctypes.CDLL:
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    lib.proc_pidinfo.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    lib.proc_pidinfo.restype = ctypes.c_int
    lib.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    lib.proc_pidpath.restype = ctypes.c_int
    return lib


def _birth(pid: int) -> tuple[int, int, int] | None:
    buf = ctypes.create_string_buffer(_BSD_INFO_SIZE)
    if _libproc().proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, buf, len(buf)) != len(buf):
        return None
    reported_pid = struct.unpack_from("=I", buf, 12)[0]
    uid = struct.unpack_from("=I", buf, 20)[0]
    pgid = struct.unpack_from("=I", buf, 100)[0]
    sec, usec = struct.unpack_from("=QQ", buf, 120)
    if reported_pid != pid or pgid <= 1 or sec <= 0 or usec >= 1_000_000:
        return None
    return pgid, uid, sec * 1_000_000 + usec


def darwin_sysctl(name: bytes, capacity: int) -> bytes | None:
    if sys.platform != "darwin":
        return None
    output = ctypes.create_string_buffer(capacity)
    size = ctypes.c_size_t(capacity)
    if (
        _libc().sysctlbyname(name, output, ctypes.byref(size), None, 0) != 0
        or not 0 < size.value <= capacity
    ):
        return None
    return output.raw[: size.value]


def process_identity(pid: int) -> ProcessIdentity | None:
    """Return a stable same-user snapshot; unavailable is not proof of exit."""
    if sys.platform != "darwin" or type(pid) is not int or not 1 < pid < 2**31:
        return None
    try:
        before = _birth(pid)
        if before is None or before[1] != os.geteuid():
            return None
        path = ctypes.create_string_buffer(4096)
        if _libproc().proc_pidpath(pid, path, len(path)) <= 0 or not path.value:
            return None
        executable = os.path.realpath(os.fsdecode(path.value), strict=True)
        if _birth(pid) != before:
            return None
    except (OSError, ValueError):
        return None
    return ProcessIdentity(pid, *before, executable)


def _valid_port(port: int) -> bool:
    return type(port) is int and 1 <= port <= 65535


def owns_loopback_listener(
    leader: ProcessIdentity, listener_pid: int, port: int, deadline: float
) -> bool:
    """Check the exact live leader and a same-group owner of the expected socket."""
    if (
        not _valid_port(port)
        or leader.pid != leader.pgid
        or process_identity(leader.pid) != leader
    ):
        return False
    listener = process_identity(listener_pid)
    remaining = deadline - monotonic()
    if listener is None or listener.pgid != leader.pgid or remaining <= 0:
        return False
    try:
        result = subprocess.run(
            [
                "/usr/sbin/lsof",
                "-nP",
                "-a",
                "-p",
                str(listener_pid),
                f"-iTCP@127.0.0.1:{port}",
                "-sTCP:LISTEN",
                "-Fpn",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
            timeout=remaining,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    fields = result.stdout.splitlines()
    return (
        result.returncode == 0
        and f"p{listener_pid}".encode() in fields
        and f"n127.0.0.1:{port}".encode() in fields
        and process_identity(listener_pid) == listener
        and process_identity(leader.pid) == leader
        and monotonic() < deadline
    )


def group_has_no_members(pgid: int) -> bool:
    """A reused, live or unreadable group is not treated as absent."""
    if sys.platform != "darwin" or type(pgid) is not int or not 1 < pgid < 2**31:
        return False
    try:
        os.killpg(pgid, 0)  # Query existence; do not deliver a signal.
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def group_and_listener_absent(pgid: int, port: int, deadline: float) -> bool:
    """Observe an absent group and non-listening endpoint; not durable proof."""
    if not _valid_port(port) or not group_has_no_members(pgid):
        return False
    remaining = deadline - monotonic()
    if remaining <= 0:
        return False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(remaining)
            if probe.connect_ex(("127.0.0.1", port)) != errno.ECONNREFUSED:
                return False
    except OSError:
        return False
    return group_has_no_members(pgid) and monotonic() < deadline


@lru_cache(maxsize=1)
def _libc() -> ctypes.CDLL:
    lib = ctypes.CDLL(None, use_errno=True)
    lib.sysctl.argtypes = [
        ctypes.POINTER(ctypes.c_int),
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    lib.sysctl.restype = ctypes.c_int
    lib.sysctlbyname.argtypes = [
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    lib.sysctlbyname.restype = ctypes.c_int
    return lib


def process_arguments(identity: ProcessIdentity) -> tuple[str, ...] | None:
    """KERN_PROCARGS2 preserves argv boundaries; ps text cannot do so."""
    if process_identity(identity.pid) != identity:
        return None
    buffer = ctypes.create_string_buffer(256 * 1024)
    size = ctypes.c_size_t(len(buffer))
    mib = (ctypes.c_int * 3)(1, 49, identity.pid)  # CTL_KERN, KERN_PROCARGS2
    if _libc().sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0:
        return None
    data = buffer.raw[: size.value]
    if len(data) < 5:
        return None
    argc = struct.unpack_from("=i", data)[0]
    if not 1 <= argc <= 128:
        return None
    try:
        offset = data.index(b"\0", 4) + 1  # Skip exec_path and alignment padding.
        while offset < len(data) and data[offset] == 0:
            offset += 1
        arguments = []
        for _ in range(argc):
            end = data.index(b"\0", offset)
            arguments.append(os.fsdecode(data[offset:end]))
            offset = end + 1
    except ValueError:
        return None
    return tuple(arguments) if process_identity(identity.pid) == identity else None


def pid_has_no_process(pid: int) -> bool:
    """An inaccessible or reused PID is not evidence that the old work is gone."""
    if sys.platform != "darwin" or type(pid) is not int or not 1 < pid < 2**31:
        return False
    try:
        os.kill(pid, 0)  # Existence query only; never deliver a termination signal.
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


class DarwinHost:
    """Native OS boundary. Only begin_group/exec mutate, inside the entrypoint."""

    identity = staticmethod(process_identity)
    argv = staticmethod(process_arguments)
    group_absent = staticmethod(group_has_no_members)
    pid_absent = staticmethod(pid_has_no_process)

    def boot_session(self) -> str | None:
        if sys.platform != "darwin":
            return None
        buffer = ctypes.create_string_buffer(128)
        size = ctypes.c_size_t(len(buffer))
        if (
            _libc().sysctlbyname(
                b"kern.bootsessionuuid", buffer, ctypes.byref(size), None, 0
            )
            != 0
        ):
            return None
        value = buffer.value.decode("ascii", errors="replace").lower()
        try:
            return str(uuid.UUID(value))
        except ValueError:
            return None

    def executable_digest(self, path: str, deadline: float) -> str | None:
        if monotonic() >= deadline or os.path.realpath(path, strict=True) != path:
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > 512 * 1024 * 1024:
                return None
            digest = sha256()
            while block := source.read(1024 * 1024):
                if monotonic() >= deadline:
                    return None
                digest.update(block)

            def fingerprint(info: os.stat_result) -> tuple[int, ...]:
                # Reading the opened file can change atime without changing identity.
                return (
                    info.st_dev,
                    info.st_ino,
                    info.st_mode,
                    info.st_nlink,
                    info.st_uid,
                    info.st_gid,
                    info.st_size,
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                )

            expected = fingerprint(before)
            if (
                fingerprint(os.fstat(source.fileno())) != expected
                or fingerprint(os.stat(path, follow_symlinks=False)) != expected
            ):
                return None
        return digest.hexdigest() if monotonic() < deadline else None

    def listener_identity(self, port: int, deadline: float) -> ProcessIdentity | None:
        remaining = deadline - monotonic()
        if sys.platform != "darwin" or not _valid_port(port) or remaining <= 0:
            return None
        try:
            result = subprocess.run(
                [
                    "/usr/sbin/lsof",
                    "-nP",
                    f"-iTCP@127.0.0.1:{port}",
                    "-sTCP:LISTEN",
                    "-Fp",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={},
                timeout=remaining,
                check=False,
            )
            owners = {
                int(line[1:])
                for line in result.stdout.splitlines()
                if line.startswith(b"p")
            }
            if result.returncode != 0 or len(owners) != 1:
                return None
            identity = process_identity(owners.pop())
            if identity is not None and owns_loopback_listener(
                identity, identity.pid, port, deadline
            ):
                return identity
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return None

    def owns_listener(
        self, identity: ProcessIdentity, port: int, deadline: float
    ) -> bool:
        return owns_loopback_listener(identity, identity.pid, port, deadline)

    def port_free(self, port: int, deadline: float) -> bool:
        if not _valid_port(port) or monotonic() >= deadline:
            return False
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(
                    ("127.0.0.1", port)
                )  # No listen, no packets, no SO_REUSEADDR.
        except OSError:
            return False
        return monotonic() < deadline

    def parent_identity(self) -> ProcessIdentity | None:
        pid = os.getppid()
        identity = process_identity(pid)
        return identity if os.getppid() == pid else None

    def begin_group(self) -> ProcessIdentity:
        if sys.platform != "darwin":
            raise OSError("The launch entrypoint requires Darwin.")
        if os.getpgrp() != os.getpid():
            os.setsid()
        identity = process_identity(os.getpid())
        if identity is None or identity.pid != identity.pgid:
            raise OSError("The private launch group could not be verified.")
        return identity

    def exec(self, argv: tuple[str, ...]) -> None:
        os.execve(argv[0], argv, {"PATH": "/usr/bin:/bin"})

    def exec_native(self, argv: tuple[str, ...]) -> None:
        # Do not inherit the dispatcher's environment, working directory, logs,
        # credentials, or core-dump policy into the in-process SDK.
        os.chdir("/")
        os.umask(0o077)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        sink = os.open("/dev/null", os.O_RDWR | os.O_NOFOLLOW)
        try:
            for fd in (0, 1, 2):
                os.dup2(sink, fd, inheritable=True)
        finally:
            if sink > 2:
                os.close(sink)
        os.execve(
            argv[0],
            argv,
            {
                "PATH": "/usr/bin:/bin",
                "HOME": "/var/empty",
                "HF_HOME": "/var/empty",
                "XDG_CACHE_HOME": "/var/empty",
                "HF_HUB_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "TOKENIZERS_PARALLELISM": "false",
                "DYLD_FALLBACK_LIBRARY_PATH": "",
                "DYLD_FALLBACK_FRAMEWORK_PATH": "",
            },
        )
