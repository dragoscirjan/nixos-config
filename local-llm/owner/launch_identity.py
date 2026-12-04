"""Shared launch identity with no controller or SDK dependencies."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OwnedServer:
    """Driver-verified launch identity and its assigned loopback port."""

    profile_pin: str
    operation_id: str
    handle: str
    port: int
