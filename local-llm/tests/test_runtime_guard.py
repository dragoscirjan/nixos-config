"""Exercise the shared admission boundary without starting native runtimes."""

import io
import json
import multiprocessing
import os
import sys
import threading
import unittest
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from owner_fixture import catalog_fixture, seal

# The owner package is a source tool, not an installed distribution.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from owner.cli import dispatch, main
from owner.profiles import Catalog, OwnerError, Profile
from owner.runtime import Allocation, GenerationRequest, RuntimeGuard


class ControlledProvider:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.finish = threading.Event()
        self.resident: Allocation | None = None
        self.last_started: Allocation | None = None
        self.lose_start_reply = False
        self.verified_absence = False
        self.release_effective = True
        self.release_timeout = False
        self.stream_timeout = False
        self.generation_calls = 0
        self.leave_generation_at_eof = False
        self.on_final_idle: Callable[[], None] | None = None
        self.external: Allocation | None = None
        self.active_generation: str | None = None
        self.cancel_effective = True
        self.lose_cancel_reply = False
        self.headroom: bool | None = True

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        return self.headroom is True and self.resident is None

    def can_generate(self, profile: Profile, handle: str, deadline: float) -> bool:
        return self.headroom is True

    def attach(self, profile: Profile, deadline: float) -> Allocation:
        if self.external is None or self.external.profile_pin != profile.pin:
            raise LookupError
        return self.external

    def start(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        if profile.ownership != "managed-provider":
            raise PermissionError
        return self._load(profile, operation_id, cancelled)

    def load_model(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        if self.external is None or self.external.profile_pin == profile.pin:
            raise PermissionError
        return self._load(profile, operation_id, cancelled)

    def _load(
        self, profile: Profile, operation_id: str, cancelled: Callable[[], bool]
    ) -> Allocation:
        self.last_started = Allocation(profile.pin, operation_id)
        self.entered.set()
        if not self.finish.wait(5):
            raise TimeoutError
        if cancelled():
            self.verified_absence = True
            raise InterruptedError
        self.resident = self.last_started
        if self.lose_start_reply:
            raise TimeoutError
        return self.resident

    def release(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        if profile.ownership != "managed-provider":
            raise PermissionError
        self._release_owned(profile, operation_id)

    def unload_model(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        self._release_owned(profile, operation_id)

    def _release_owned(self, profile: Profile, operation_id: str) -> None:
        if self.release_timeout:
            raise TimeoutError
        if (
            self.resident == Allocation(profile.pin, operation_id)
            and self.release_effective
        ):
            self.resident = None
            self.verified_absence = True

    def rendered_tokens(
        self, profile: Profile, request: GenerationRequest, deadline: float
    ) -> int:
        return len(request.payload)

    def generate(
        self,
        profile: Profile,
        handle: str,
        generation_id: str,
        request: GenerationRequest,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Generator[bytes, None, None]:
        self.generation_calls += 1
        return self._frames(generation_id, request.max_output_tokens)

    def _frames(
        self, generation_id: str, max_output_tokens: int
    ) -> Generator[bytes, None, None]:
        self.active_generation = generation_id
        for output in (b"one", b"two")[:max_output_tokens]:
            yield output
            if self.stream_timeout:
                raise TimeoutError
        if not self.leave_generation_at_eof:
            self.active_generation = None

    def confirm_idle(
        self,
        profile: Profile,
        operation_id: str,
        handle: str,
        generation_id: str | None,
        deadline: float,
    ) -> bool:
        if generation_id is not None and self.on_final_idle is not None:
            callback, self.on_final_idle = self.on_final_idle, None
            callback()
        return self.active_generation is None and Allocation(profile.pin, handle) in (
            self.resident,
            self.external,
        )

    def cancel_generation(
        self, profile: Profile, handle: str, generation_id: str, deadline: float
    ) -> None:
        if self.cancel_effective and self.active_generation == generation_id:
            self.active_generation = None
            if self.lose_cancel_reply:
                raise InterruptedError

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return (
            self.verified_absence
            and self.resident is None
            and self.last_started == Allocation(profile.pin, operation_id)
            and handle in (None, operation_id)
        )


class CrashFixture(ControlledProvider):
    """The marker stands in for provider inventory that outlives the controller."""

    def __init__(self, marker: Path, *, crash: bool = False) -> None:
        super().__init__()
        self.marker = marker
        self.crash = crash

    def start(
        self,
        profile: Profile,
        operation_id: str,
        cancelled: Callable[[], bool],
        deadline: float,
    ) -> Allocation:
        if self.crash:
            self.marker.write_text(operation_id, encoding="ascii")
            os._exit(73)  # Only the test-owned controller child.
        return super().start(profile, operation_id, cancelled, deadline)

    def release(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> None:
        if (
            self.marker.exists()
            and self.marker.read_text(encoding="ascii") == operation_id
        ):
            self.marker.unlink()

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        return not self.marker.exists()


def crash_during_load(state: Path, marker: Path) -> None:
    catalog, pin, _ = certified_catalog()
    adapter = CrashFixture(marker, crash=True)
    RuntimeGuard(
        state, catalog, {("fixture-provider", "fixture-resource"): adapter}
    ).start(pin)


def certified_catalog(
    ownership: str = "managed-provider",
    *,
    cross_provider: bool = False,
    path: Path | None = None,
    extra_features: tuple[str, ...] = (),
    native_mtp: bool = False,
) -> tuple[Catalog, str, str]:
    data = catalog_fixture()
    provider = data["providers"][0]
    binding = provider["bindings"][0]
    binding["ownership"] = ownership
    if ownership != "managed-provider":
        binding["launcher_instance_id"] = None
    first = data["profiles"][0]
    first["qualification"] = {"tier": "certified", "evidence_ref": "fixture-evidence"}
    if native_mtp:
        binding["modes"].append("native-mtp")
        first["mode"] = {
            "kind": "native-mtp",
            "evidence_ref": "fixture-mode",
            "draft": None,
            "parameters": {"depth": 1},
        }
    first["limits"]["startup_ms"] = 10_000
    first["limits"]["release_ms"] = 10_000
    first["limits"]["request_ms"] = 10_000
    for feature in ("text_chat", "streaming", "cancellation", *extra_features):
        first["capabilities"][feature] = {
            "state": "supported",
            "condition_ref": None,
            "evidence_ref": "fixture-evidence",
        }
    second = deepcopy(first) | {"id": "fixture-alternative"}
    alternative = provider
    if cross_provider:
        alternative = deepcopy(provider) | {"id": "other-provider", "kind": "mlx-lm"}
        alternative["bindings"][0]["launcher_instance_id"] = None
        second["execution"]["provider_id"] = "other-provider"
        data["providers"].append(alternative)
    first_pin = seal(first, provider)
    second_pin = seal(second, alternative)
    data["profiles"].append(second)
    data["aliases"] = {}
    if path is not None:
        path.write_text(json.dumps(data), encoding="utf-8")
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
            with self.assertRaises(OwnerError) as invalid_preload:
                reopened.startup("removed-alias")
            self.assertEqual(invalid_preload.exception.code, "unknown_profile")
            provider.lose_start_reply = False
            self.assertEqual(reopened.start(second_pin).profile_pin, second_pin)

    def test_switch_does_not_trust_a_successful_unload_reply(self):
        catalog, first_pin, second_pin = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            original = guard.start(first_pin)
            provider.release_effective = False
            self.assertEqual(guard.switch(first_pin), original)
            with self.assertRaises(OwnerError) as incomplete:
                guard.switch(second_pin)
            self.assertEqual(incomplete.exception.code, "resource_conflict")
            self.assertEqual(provider.resident, original)
            with self.assertRaises(OwnerError) as blocked:
                guard.start(second_pin)
            self.assertEqual(blocked.exception.code, "resource_conflict")

            provider.release_effective = True
            self.assertEqual(guard.switch(second_pin).profile_pin, second_pin)

    def test_release_timeout_never_admits_replacement(self):
        catalog, pin, replacement = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        provider.release_timeout = True
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            original = guard.start(pin)
            with self.assertRaises(OwnerError) as timeout:
                guard.switch(replacement)
            self.assertEqual(timeout.exception.code, "deadline_exceeded")
            self.assertEqual(provider.resident, original)
            with self.assertRaises(OwnerError) as blocked:
                guard.startup(replacement)
            self.assertEqual(blocked.exception.code, "resource_conflict")

    def test_attached_start_and_stop_do_not_manage_the_external_allocation(self):
        catalog, pin, _ = certified_catalog("attached-provider")
        provider = ControlledProvider()
        original = provider.external = Allocation(pin, "external")
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            self.assertEqual(guard.start(pin), original)
            guard.stop(pin)
            self.assertEqual(provider.external, original)
            self.assertIsNone(provider.resident)
            self.assertEqual(guard.start(pin), original)

    def test_delegated_model_stop_preserves_attached_provider_resources(self):
        catalog, delegated, external = certified_catalog("managed-model")
        provider = ControlledProvider()
        original = provider.external = Allocation(external, "external")
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            self.assertEqual(guard.start(delegated).profile_pin, delegated)
            with self.assertRaises(OwnerError) as forbidden:
                guard.stop(external)
            self.assertEqual(forbidden.exception.code, "resource_conflict")
            guard.stop(delegated)
            self.assertIsNone(provider.resident)
            self.assertEqual(provider.external, original)

    def test_active_stream_denies_another_generation_for_the_same_model(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            request = GenerationRequest(b"fixture", max_output_tokens=2)
            active = guard.generate(pin, request)
            try:
                self.assertEqual(next(active), b"one")
                with self.assertRaises(OwnerError) as denied:
                    list(guard.generate(pin, request))
                self.assertEqual(denied.exception.code, "resource_conflict")
                self.assertEqual(list(active), [b"two"])
            finally:
                active.close()
            self.assertEqual(list(guard.generate(pin, request)), [b"one", b"two"])

    def test_disconnect_does_not_clear_an_unconfirmed_cancellation(self):
        catalog, pin, replacement = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        provider.cancel_effective = False
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            stream = guard.generate(pin, GenerationRequest(b"fixture", 2))
            try:
                self.assertEqual(next(stream), b"one")
                with self.assertRaises(OwnerError) as busy:
                    guard.switch(replacement)
                self.assertEqual(busy.exception.code, "resource_conflict")
            finally:
                stream.close()

            reopened = RuntimeGuard(Path(directory), catalog, adapters)
            with self.assertRaises(OwnerError) as blocked:
                reopened.switch(replacement)
            self.assertEqual(blocked.exception.code, "resource_conflict")
            with self.assertRaises(OwnerError) as uncertain:
                reopened.reconcile()
            self.assertEqual(uncertain.exception.code, "resource_conflict")
            provider.active_generation = None  # Verified by the fixture on inspection.
            reopened.reconcile()
            self.assertEqual(reopened.switch(replacement).profile_pin, replacement)

    def test_cancel_signal_stops_output_and_releases_the_generation_slot(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        cancelled = threading.Event()
        request = GenerationRequest(b"fixture", 2)
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            stream = guard.generate(pin, request, cancelled=cancelled.is_set)
            try:
                self.assertEqual(next(stream), b"one")
                cancelled.set()
                with self.assertRaises(OwnerError) as stopped:
                    next(stream)
                self.assertEqual(stopped.exception.code, "cancelled")
            finally:
                stream.close()
            self.assertEqual(list(guard.generate(pin, request)), [b"one", b"two"])

    def test_lost_cancel_reply_does_not_block_verified_idle_allocation(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        provider.lose_cancel_reply = True
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            request = GenerationRequest(b"fixture", 2)
            stream = guard.generate(pin, request)
            try:
                self.assertEqual(next(stream), b"one")
            finally:
                stream.close()
            self.assertIsNone(provider.active_generation)
            self.assertEqual(list(guard.generate(pin, request)), [b"one", b"two"])

    def test_cancel_during_final_idle_verification_stops_recorded_generation(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        cancelled = threading.Event()
        provider.leave_generation_at_eof = True
        provider.on_final_idle = cancelled.set
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            request = GenerationRequest(b"fixture", 2)
            stream = guard.generate(pin, request, cancelled=cancelled.is_set)
            try:
                self.assertEqual(next(stream), b"one")
                self.assertEqual(next(stream), b"two")
                with self.assertRaises(OwnerError) as stopped:
                    next(stream)
                self.assertEqual(stopped.exception.code, "cancelled")
            finally:
                stream.close()
            self.assertIsNone(provider.active_generation)
            provider.leave_generation_at_eof = False
            self.assertEqual(list(guard.generate(pin, request)), [b"one", b"two"])

    def test_partial_stream_timeout_is_not_replayed(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        provider.stream_timeout = True
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            request = GenerationRequest(b"fixture", 2)
            stream = guard.generate(pin, request)
            try:
                self.assertEqual(next(stream), b"one")
                with self.assertRaises(OwnerError) as timeout:
                    next(stream)
                self.assertEqual(timeout.exception.code, "deadline_exceeded")
                self.assertEqual(provider.generation_calls, 1)
                self.assertIsNone(provider.active_generation)
            finally:
                stream.close()

    def test_rendered_context_and_explicit_output_caps_reject_before_generation(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            for request in (
                GenerationRequest(b"x" * 127, 2),
                GenerationRequest(b"x", 17),
            ):
                with self.subTest(max_output=request.max_output_tokens):
                    with self.assertRaises(OwnerError) as denied:
                        list(guard.generate(pin, request))
                    self.assertEqual(denied.exception.code, "invalid_request")
            self.assertEqual(
                list(guard.generate(pin, GenerationRequest(b"x" * 126, 2))),
                [b"one", b"two"],
            )

    def test_manual_cli_start_requires_a_provisioned_guard(self):
        provider = ControlledProvider()
        provider.finish.set()
        with TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / "catalog.json"
            catalog, pin, _ = certified_catalog(path=path)
            args = ["--catalog", str(path), "start", pin]
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(args), 1)
            self.assertEqual(
                json.loads(output.getvalue())["error"]["code"], "admission_denied"
            )
            self.assertIsNone(provider.resident)
            guard = RuntimeGuard(
                state, catalog, {("fixture-provider", "fixture-resource"): provider}
            )
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(args, runtime=guard), 0)
            self.assertEqual(
                json.loads(output.getvalue())["result"],
                {"profile_pin": pin, "state": "ready"},
            )

    def test_owner_start_and_inference_cold_start_share_cross_provider_admission(self):
        catalog, owner_pin, inference_pin = certified_catalog(cross_provider=True)
        owned = ControlledProvider()
        inference = ControlledProvider()
        inference.finish.set()
        adapters = {
            ("fixture-provider", "fixture-resource"): owned,
            ("other-provider", "fixture-resource"): inference,
        }
        with TemporaryDirectory() as directory, ThreadPoolExecutor() as pool:
            admin = RuntimeGuard(Path(directory), catalog, adapters)
            api = RuntimeGuard(
                Path(directory), catalog, adapters, autoload_inference=True
            )
            request = GenerationRequest(b"fixture", 2)
            pending = pool.submit(dispatch, catalog, "start", owner_pin, runtime=admin)
            try:
                self.assertTrue(owned.entered.wait(5))
                with self.assertRaises(OwnerError) as denied:
                    list(api.generate(inference_pin, request))
                self.assertEqual(denied.exception.code, "resource_conflict")
                self.assertIsNone(inference.resident)
            finally:
                owned.finish.set()
            self.assertTrue(pending.result(timeout=5)["ok"])
            self.assertTrue(dispatch(catalog, "stop", owner_pin, runtime=admin)["ok"])
            self.assertEqual(
                list(api.generate(inference_pin, request)), [b"one", b"two"]
            )
            denied = dispatch(catalog, "start", owner_pin, runtime=admin)
            self.assertFalse(denied["ok"])

    def test_stop_after_interrupted_generation_cancels_only_its_recorded_work(self):
        catalog, pin, other = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        provider.cancel_effective = False
        external = provider.external = Allocation(other, "external")
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            guard.start(pin)
            stream = guard.generate(pin, GenerationRequest(b"fixture", 2))
            try:
                self.assertEqual(next(stream), b"one")
            finally:
                stream.close()
            reopened = RuntimeGuard(Path(directory), catalog, adapters)
            with self.assertRaises(OwnerError) as denied:
                reopened.stop(pin)
            self.assertEqual(denied.exception.code, "resource_conflict")
            provider.cancel_effective = True
            reopened.stop(pin)
            self.assertIsNone(provider.active_generation)
            self.assertIsNone(provider.resident)
            self.assertEqual(provider.external, external)

    def test_unknown_host_pressure_blocks_start_and_generation_without_cleanup(self):
        catalog, pin, other = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        external = provider.external = Allocation(other, "external")
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            provider.headroom = None
            with self.assertRaises(OwnerError) as denied_start:
                guard.start(pin)
            self.assertEqual(denied_start.exception.code, "admission_denied")
            provider.headroom = True
            original = guard.start(pin)
            provider.headroom = None
            with self.assertRaises(OwnerError) as denied_generation:
                list(guard.generate(pin, GenerationRequest(b"fixture", 2)))
            self.assertEqual(denied_generation.exception.code, "admission_denied")
            self.assertEqual(provider.resident, original)
            self.assertEqual(provider.external, external)

    def test_deadline_before_dispatch_does_not_leave_an_unstarted_reservation(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        clock = 0.0
        sync = os.fsync

        def sync_after_deadline(fd: int) -> None:
            nonlocal clock
            sync(fd)
            clock = 100.0

        with TemporaryDirectory() as directory:
            guard = RuntimeGuard(Path(directory), catalog, adapters)
            with (
                patch("owner.runtime.monotonic", new=lambda: clock),
                patch("owner.runtime.os.fsync", new=sync_after_deadline),
            ):
                with self.assertRaises(OwnerError) as timeout:
                    guard.start(pin)
            self.assertEqual(timeout.exception.code, "deadline_exceeded")
            self.assertFalse(provider.entered.is_set())
            self.assertEqual(guard.start(pin).profile_pin, pin)

    def test_inference_cold_start_propagates_cancellation_during_load(self):
        catalog, pin, _ = certified_catalog()
        provider = ControlledProvider()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        cancelled = threading.Event()
        with TemporaryDirectory() as directory, ThreadPoolExecutor() as pool:
            guard = RuntimeGuard(
                Path(directory), catalog, adapters, autoload_inference=True
            )
            request = GenerationRequest(b"fixture", 2)
            stream = guard.generate(pin, request, cancelled=cancelled.is_set)
            pending = pool.submit(list, stream)
            try:
                self.assertTrue(provider.entered.wait(5))
                cancelled.set()
            finally:
                provider.finish.set()
            with self.assertRaises(OwnerError) as stopped:
                pending.result(timeout=5)
            self.assertEqual(stopped.exception.code, "cancelled")
            self.assertIsNone(provider.resident)
            self.assertEqual(list(guard.generate(pin, request)), [b"one", b"two"])

    def test_preload_and_restart_never_replace_a_different_reservation(self):
        catalog, pin, other = certified_catalog()
        provider = ControlledProvider()
        provider.finish.set()
        adapters = {("fixture-provider", "fixture-resource"): provider}
        with TemporaryDirectory() as directory:
            admin = RuntimeGuard(Path(directory), catalog, adapters)
            with self.assertRaises(OwnerError) as empty:
                admin.restart(pin)
            self.assertEqual(empty.exception.code, "not_ready")
            self.assertIsNone(provider.resident)
            original = admin.startup(pin)
            reopened = RuntimeGuard(Path(directory), catalog, adapters)
            self.assertEqual(reopened.startup(pin), original)
            for call in (reopened.startup, reopened.restart):
                with self.assertRaises(OwnerError) as denied:
                    call(other)
                self.assertEqual(denied.exception.code, "resource_conflict")
                self.assertEqual(provider.resident, original)
            restarted = reopened.restart(pin)
            self.assertEqual(restarted.profile_pin, pin)
            self.assertNotEqual(restarted, original)

    def test_process_crash_keeps_orphan_reserved_and_rejects_stale_identity(self):
        catalog, pin, replacement = certified_catalog()
        with TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            state.mkdir(mode=0o700)
            marker = Path(directory) / "provider-inventory"
            child = multiprocessing.get_context("spawn").Process(
                target=crash_during_load, args=(state, marker)
            )
            child.start()
            try:
                child.join(10)
                self.assertEqual(child.exitcode, 73)
            finally:
                if child.is_alive():
                    child.terminate()
                    child.join(5)
                child.close()

            owned = marker.read_text(encoding="ascii")
            provider = CrashFixture(marker)
            provider.finish.set()
            reopened = RuntimeGuard(
                state, catalog, {("fixture-provider", "fixture-resource"): provider}
            )
            with self.assertRaises(OwnerError) as blocked:
                reopened.startup(replacement)
            self.assertEqual(blocked.exception.code, "resource_conflict")
            marker.write_text("unrelated-incarnation", encoding="ascii")
            with self.assertRaises(OwnerError) as stale:
                reopened.stop(pin)
            self.assertEqual(stale.exception.code, "resource_conflict")
            self.assertEqual(
                marker.read_text(encoding="ascii"), "unrelated-incarnation"
            )
            marker.write_text(owned, encoding="ascii")
            reopened.stop(pin)
            self.assertFalse(marker.exists())
            started = reopened.startup(replacement)
            self.assertEqual(
                started.profile_pin if started is not None else None, replacement
            )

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
