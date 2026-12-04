"""Conservative unified-memory admission for one managed Mac inference slot."""

import ctypes
import os
import struct
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic

from .managed import OwnedServer
from .process_probe import darwin_sysctl
from .profiles import Profile


@dataclass(frozen=True, slots=True)
class MemorySample:
    physical_bytes: int
    free_bytes: int
    normal_pressure: bool


def _memory_sample(deadline: float) -> MemorySample | None:
    if monotonic() >= deadline:
        raise TimeoutError
    # Darwin host_statistics64(HOST_VM_INFO64) counts speculative pages in
    # free_count. Subtract them; do not credit inactive, purgeable or swapped pages.
    physical = darwin_sysctl(b"hw.memsize", 8)
    pressure = darwin_sysctl(b"kern.memorystatus_vm_pressure_level", 4)
    if physical is None or len(physical) != 8 or pressure != struct.pack("=i", 1):
        return None
    try:
        lib = ctypes.CDLL(None)
        lib.mach_host_self.argtypes = []
        lib.mach_host_self.restype = ctypes.c_uint
        lib.host_statistics64.argtypes = [
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint),
        ]
        lib.host_statistics64.restype = ctypes.c_int
        lib.mach_port_deallocate.argtypes = [ctypes.c_uint, ctypes.c_uint]
        lib.mach_port_deallocate.restype = ctypes.c_int
        task = ctypes.c_uint.in_dll(lib, "mach_task_self_").value
        host = lib.mach_host_self()
        if not host or not task:
            return None
        data = (ctypes.c_int * 64)()
        count = ctypes.c_uint(len(data))
        try:
            result = lib.host_statistics64(host, 4, data, ctypes.byref(count))
        finally:
            released = lib.mach_port_deallocate(task, host)
        if result != 0 or released != 0 or not 24 <= count.value <= len(data):
            return None
    except (AttributeError, OSError, ValueError):
        return None
    free, speculative = data[0], data[23]
    if not 0 <= speculative <= free:
        return None
    if monotonic() >= deadline:
        raise TimeoutError
    if darwin_sysctl(b"kern.memorystatus_vm_pressure_level", 4) != pressure:
        return None
    return MemorySample(
        struct.unpack("=Q", physical)[0],
        (free - speculative) * os.sysconf("SC_PAGE_SIZE"),
        True,
    )


class DarwinMemoryAdmission:
    """Use measured physical headroom and reviewed positive memory budgets.

    Launch charges the profile's whole peak on top of current system usage.
    Generation also keeps that full budget as a conservative additional charge
    above measured resident usage, plus an explicit generation safety margin.
    RuntimeGuard supplies exclusive managed inventory; host-wide physical usage
    includes external resident memory. This is not a reservation against racing
    external allocators; the operator must exclude competing inference writers.
    """

    def __init__(
        self,
        system_reserve_bytes: int,
        generation_margin_bytes: int,
        *,
        sample: Callable[[float], MemorySample | None] = _memory_sample,
    ) -> None:
        if any(
            type(n) is not int or n <= 0
            for n in (system_reserve_bytes, generation_margin_bytes)
        ):
            raise ValueError("Admission requires explicit positive memory margins.")
        self._reserve = system_reserve_bytes
        self._margin = generation_margin_bytes
        self._sample = sample

    def _admit(self, profile: Profile, extra: int, deadline: float) -> bool:
        limits = profile.describe()["limits"]
        budget = limits.get("memory_bytes") if isinstance(limits, dict) else None
        if type(budget) is not int or budget <= 0:
            return False
        snapshot = self._sample(deadline)
        if monotonic() >= deadline:
            raise TimeoutError
        return (
            snapshot is not None
            and snapshot.normal_pressure is True
            and type(snapshot.free_bytes) is int
            and type(snapshot.physical_bytes) is int
            and self._reserve + budget + extra
            <= snapshot.free_bytes
            <= snapshot.physical_bytes
        )

    def launch(self, profile: Profile, deadline: float) -> bool:
        return self._admit(profile, 0, deadline)

    def generation(
        self, profile: Profile, server: OwnedServer, deadline: float
    ) -> bool:
        return server.profile_pin == profile.pin and self._admit(
            profile, self._margin, deadline
        )
