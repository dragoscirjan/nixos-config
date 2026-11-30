"""Exercise the shared admission boundary without starting native runtimes."""

import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from owner_fixture import catalog_fixture, seal

# The owner package is a source tool, not an installed distribution.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from owner.profiles import Catalog, OwnerError, Profile
from owner.runtime import Allocation, RuntimeGuard


class ControlledProvider:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.finish = threading.Event()
        self.resident: Allocation | None = None
        self.last_started: Allocation | None = None
        self.lose_start_reply = False
        self.verified_absence = False

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        return self.resident is None

    def start(self, profile: Profile, operation_id: str, deadline: float) -> Allocation:
        self.entered.set()
        if not self.finish.wait(5):
            raise TimeoutError
        self.resident = self.last_started = Allocation(profile.pin, operation_id)
        if self.lose_start_reply:
            raise TimeoutError
        return self.resident

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return (
            self.verified_absence
            and self.resident is None
            and self.last_started == Allocation(profile.pin, operation_id)
            and handle in (None, operation_id)
        )


def certified_catalog() -> tuple[Catalog, str, str]:
    data = catalog_fixture()
    provider = data["providers"][0]
    first = data["profiles"][0]
    first["qualification"] = {"tier": "certified", "evidence_ref": "fixture-evidence"}
    first["limits"]["startup_ms"] = 10_000
    first["limits"]["release_ms"] = 10_000
    second = first | {"id": "fixture-alternative"}
    first_pin = seal(first, provider)
    second_pin = seal(second, provider)
    data["profiles"].append(second)
    data["aliases"] = {}
    return Catalog(data), first_pin, second_pin


class RuntimeGuardTests(unittest.TestCase):
    def test_simultaneous_starts_through_one_host_boundary_admit_only_one(self):
        catalog, first_pin, second_pin = certified_catalog()
        provider = ControlledProvider()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory, ThreadPoolExecutor() as pool:
            first = RuntimeGuard(Path(directory), catalog, adapters)
            second = RuntimeGuard(Path(directory), catalog, adapters)
            pending = pool.submit(first.start, first_pin)
            try:
                self.assertTrue(provider.entered.wait(5))
                with self.assertRaises(OwnerError) as denied:
                    second.start(second_pin)
                self.assertEqual(denied.exception.code, "resource_conflict")
            finally:
                provider.finish.set()
            self.assertEqual(pending.result(timeout=5).profile_pin, first_pin)

    def test_reopened_guard_requires_verified_absence_after_lost_start_reply(self):
        catalog, first_pin, second_pin = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        provider.lose_start_reply = True
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            with self.assertRaises(OwnerError) as lost_reply:
                guard.start(first_pin)
            self.assertEqual(lost_reply.exception.code, "deadline_exceeded")

            reopened = RuntimeGuard(Path(directory), catalog, adapters)
            with self.assertRaises(OwnerError) as uncertain:
                reopened.reconcile()
            self.assertEqual(uncertain.exception.code, "resource_conflict")
            with self.assertRaises(OwnerError) as blocked:
                reopened.start(second_pin)
            self.assertEqual(blocked.exception.code, "resource_conflict")

            provider.resident = None  # The fixture reports an external release.
            provider.verified_absence = True
            reopened.reconcile()
            provider.lose_start_reply = False
            self.assertEqual(reopened.start(second_pin).profile_pin, second_pin)

    def test_unreadable_reservation_remains_blocked(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "reservation.json").write_text("{", encoding="utf-8")
            reopened = RuntimeGuard(state, catalog, adapters)
            with self.assertRaises(OwnerError) as failure:
                reopened.reconcile()
            self.assertEqual(failure.exception.code, "backend_failure")
            with self.assertRaises(OwnerError) as blocked:
                reopened.start(pin)
            self.assertEqual(blocked.exception.code, "resource_conflict")
