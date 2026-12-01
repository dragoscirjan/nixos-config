"""Read-only Darwin process observations, not a production release authority."""

import ctypes
import errno
import os
import socket
import struct
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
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
