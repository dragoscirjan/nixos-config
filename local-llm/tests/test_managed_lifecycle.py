"""Exercise managed foreground lifecycle through the host guard."""

import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from lifecycle_fixture import make_server
from test_runtime_guard import certified_catalog

from owner.managed import ManagedForegroundAdapter, OwnedServer
from owner.profiles import OwnerError, Profile
from owner.runtime import RuntimeGuard


class ForegroundFixture:
    def __init__(self, root: Path, model_ids: dict[str, str]) -> None:
        self.root = root
        self.model_ids = model_ids
        self.stop_effective = True
        self.ready_after_first_observation = False
        self.hide_after_first_observation = False
        self.observed: set[str] = set()
        self.live: dict[str, tuple[OwnedServer, ExitStack]] = {}
        self.released: dict[str, OwnedServer] = {}

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        return not self.live

    def launch(self, profile: Profile, operation_id: str, deadline: float) -> None:
        with ExitStack() as cleanup:
            directory = self.root / operation_id
            directory.mkdir()
            model = self.model_ids[profile.pin]
            server = cleanup.enter_context(make_server(directory, model, 0))
            if not self.ready_after_first_observation:
                (directory / f"{model}.ready").touch()
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cleanup.callback(thread.join)
            cleanup.callback(server.shutdown)
            owned = OwnedServer(
                profile.pin, operation_id, operation_id, server.server_port
            )
            self.live[operation_id] = (owned, cleanup.pop_all())

    def observe(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        entry = self.live.get(operation_id)
        if entry is None:
            return None
        if operation_id in self.observed:
            if self.hide_after_first_observation:
                return None
            if self.ready_after_first_observation:
                model = self.model_ids[profile.pin]
                (self.root / operation_id / f"{model}.ready").touch()
        self.observed.add(operation_id)
        return entry[0]

    def stop(self, profile: Profile, server: OwnedServer, deadline: float) -> None:
        if self.stop_effective:
            owned, cleanup = self.live.pop(server.operation_id)
            cleanup.close()
            self.released[server.operation_id] = owned

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        old = self.released.get(operation_id)
        return (
            old is not None
            and old.profile_pin == profile.pin
            and handle in (None, old.handle)
        )

    def close(self) -> None:
        for _, cleanup in self.live.values():
            cleanup.close()
        self.live.clear()


class ManagedLifecycleTests(unittest.TestCase):
    def test_a_loading_server_is_admitted_when_the_expected_model_becomes_ready(self):
        catalog, pin, _ = certified_catalog()
        models = {pin: "fixture-primary"}
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = ForegroundFixture(root, models)
            launcher.ready_after_first_observation = True
            cleanup.callback(launcher.close)
            adapter = ManagedForegroundAdapter(launcher, models)
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            self.assertEqual(guard.start(pin).profile_pin, pin)
            guard.stop(pin)
            self.assertIsNone(guard.startup())

    def test_lost_ownership_during_the_probe_blocks_admission_and_recovery(self):
        catalog, pin, _ = certified_catalog()
        models = {pin: "fixture-primary"}
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = ForegroundFixture(root, models)
            launcher.hide_after_first_observation = True
            cleanup.callback(launcher.close)
            adapter = ManagedForegroundAdapter(launcher, models)
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            with self.assertRaises(OwnerError) as denied:
                guard.start(pin)
            self.assertEqual(denied.exception.code, "backend_failure")
            with self.assertRaises(OwnerError) as still_reserved:
                guard.startup()
            self.assertEqual(still_reserved.exception.code, "resource_conflict")

    def test_confirmed_release_is_required_before_a_replacement_can_start(self):
        catalog, first, second = certified_catalog()
        model_ids = {first: "fixture-primary", second: "fixture-secondary"}
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            launcher = ForegroundFixture(root, model_ids)
            cleanup.callback(launcher.close)
            adapter = ManagedForegroundAdapter(launcher, model_ids)
            guard = RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

            original = guard.start(first)
            self.assertEqual(original.profile_pin, first)
            launcher.stop_effective = False
            with self.assertRaises(OwnerError) as denied:
                guard.switch(second)
            self.assertEqual(denied.exception.code, "resource_conflict")
            with self.assertRaises(OwnerError) as still_reserved:
                guard.startup()
            self.assertEqual(still_reserved.exception.code, "resource_conflict")

            launcher.stop_effective = True
            replacement = guard.switch(second)
            self.assertEqual(replacement.profile_pin, second)
            self.assertNotEqual(replacement.handle, original.handle)
            guard.stop(second)
            self.assertIsNone(guard.startup())
