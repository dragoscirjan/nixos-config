"""Opt-in Darwin process evidence check with only test-owned servers."""

import json
import os
import subprocess
import sys
import unittest
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from test_runtime_guard import certified_catalog

from owner.managed import ManagedForegroundAdapter, OwnedServer
from owner.process_probe import (
    ProcessIdentity,
    group_and_listener_absent,
    group_has_no_members,
    owns_loopback_listener,
    process_identity,
)
from owner.profiles import OwnerError, Profile
from owner.runtime import RuntimeGuard


_FIXTURE = Path(__file__).with_name("host_process_fixture.py").resolve()


def wait_for[T](check: Callable[[], T], deadline: float) -> T:
    while monotonic() < deadline:
        result = check()
        if result:
            return result
        sleep(0.01)
    raise TimeoutError("Test-owned process observation did not converge.")


@dataclass(frozen=True, slots=True)
class Record:
    identity: ProcessIdentity
    listener: int
    port: int


class TestGroup:
    def __init__(self, path: Path, cleanup: ExitStack, deadline: float) -> None:
        self.leader = subprocess.Popen(
            [sys.executable, "-I", "-B", str(_FIXTURE), "leader", str(path)],
            env={},
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cleanup.callback(self.close)
        wait_for(path.is_file, deadline)
        data = json.loads(path.read_text(encoding="utf-8"))
        identity = process_identity(self.leader.pid)
        if (
            identity is None
            or identity.pgid != self.leader.pid
            or identity.executable != os.path.realpath(sys.executable)
        ):
            raise AssertionError(
                "Could not verify the identity of the test-owned leader."
            )
        self.record = Record(identity, data["pid"], data["port"])

    def lose_leader(self) -> None:
        # The Popen belongs only to this fixture, not a PID from a journal.
        self.leader.terminate()
        self.leader.wait(timeout=5)

    def close(self) -> None:
        if self.leader.stdin is not None:
            self.leader.stdin.close()
        try:
            self.leader.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.lose_leader()
        wait_for(lambda: group_has_no_members(self.leader.pid), monotonic() + 5)


class FixtureLauncher:
    """Use actual process facts but keep all termination under fixture ownership."""

    def __init__(self, root: Path, cleanup: ExitStack) -> None:
        self.root = root
        self.cleanup = cleanup
        self.groups: dict[str, TestGroup] = {}

    def _record_path(self, operation_id: str) -> Path:
        return self.root / (operation_id + ".json")

    def record(self, operation_id: str) -> Record | None:
        try:
            row = json.loads(
                self._record_path(operation_id).read_text(encoding="utf-8")
            )
        except FileNotFoundError:
            return None
        return Record(ProcessIdentity(**row["identity"]), row["listener"], row["port"])

    def save(self, operation_id: str, record: Record) -> None:
        self._record_path(operation_id).write_text(
            json.dumps(asdict(record)), encoding="utf-8"
        )

    def can_admit(self, profile: Profile, deadline: float) -> bool:
        # RuntimeGuard owns the test reservation; no memory claim is made here.
        return True

    def launch(self, profile: Profile, operation_id: str, deadline: float) -> None:
        group = TestGroup(self.root / (operation_id + ".ready"), self.cleanup, deadline)
        self.groups[operation_id] = group
        self.save(operation_id, group.record)

    def observe(
        self, profile: Profile, operation_id: str, deadline: float
    ) -> OwnedServer | None:
        record = self.record(operation_id)
        if record and owns_loopback_listener(
            record.identity, record.listener, record.port, deadline
        ):
            return OwnedServer(profile.pin, operation_id, operation_id, record.port)
        return None

    def stop(self, profile: Profile, server: OwnedServer, deadline: float) -> None:
        group = self.groups.get(server.operation_id)
        if group is None or group.record != self.record(server.operation_id):
            raise PermissionError(
                "Only the original test-owned process handle can stop the group."
            )
        group.close()

    def confirm_absent(
        self, profile: Profile, operation_id: str, handle: str | None, deadline: float
    ) -> bool:
        record = self.record(operation_id)
        return (
            record is not None
            and handle in (None, operation_id)
            and group_and_listener_absent(record.identity.pgid, record.port, deadline)
        )


@unittest.skipUnless(sys.platform == "darwin", "requires the macOS process APIs")
class HostProcessEvidenceTests(unittest.TestCase):
    def test_orphan_listener_blocks_replacement_after_controller_reopen(self):
        catalog, pin, replacement = certified_catalog()
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            sentinel = TestGroup(root / "sentinel.ready", cleanup, monotonic() + 5)
            launcher = FixtureLauncher(root, cleanup)
            models = {pin: "fixture-target", replacement: "fixture-target"}
            key = ("fixture-provider", "fixture-resource")
            guard = RuntimeGuard(
                root, catalog, {key: ManagedForegroundAdapter(launcher, models)}
            )

            original = guard.start(pin)
            old = launcher.groups[original.handle]
            old.lose_leader()
            self.assertIsNone(process_identity(old.record.identity.pid))
            self.assertIsNotNone(process_identity(old.record.listener))

            reopened_launcher = FixtureLauncher(root, cleanup)
            reopened = RuntimeGuard(
                root,
                catalog,
                {key: ManagedForegroundAdapter(reopened_launcher, models)},
            )
            with self.assertRaises(OwnerError) as blocked:
                reopened.switch(replacement)
            self.assertEqual(blocked.exception.code, "resource_conflict")
            self.assertEqual(reopened_launcher.groups, {})
            self.assertTrue(
                owns_loopback_listener(
                    sentinel.record.identity,
                    sentinel.record.listener,
                    sentinel.record.port,
                    monotonic() + 5,
                )
            )

            old.close()
            self.assertEqual(reopened.switch(replacement).profile_pin, replacement)
            self.assertTrue(
                owns_loopback_listener(
                    sentinel.record.identity,
                    sentinel.record.listener,
                    sentinel.record.port,
                    monotonic() + 5,
                )
            )
            reopened.stop(replacement)
            self.assertIsNone(reopened.startup())

    def test_stale_birth_record_cannot_authorize_stop_of_unrelated_listener(self):
        catalog, pin, _ = certified_catalog()
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            sentinel = TestGroup(root / "sentinel.ready", cleanup, monotonic() + 5)
            launcher = FixtureLauncher(root, cleanup)
            key = ("fixture-provider", "fixture-resource")
            adapter = ManagedForegroundAdapter(launcher, {pin: "fixture-target"})
            guard = RuntimeGuard(root, catalog, {key: adapter})
            original = guard.start(pin)
            own_group = launcher.groups[original.handle]

            # Simulate the recorded PID now belonging to the unrelated fixture.
            wrong_birth = replace(sentinel.record.identity, birth_us=1)
            launcher.save(
                original.handle, replace(sentinel.record, identity=wrong_birth)
            )
            with self.assertRaises(OwnerError) as blocked:
                guard.stop(pin)
            self.assertEqual(blocked.exception.code, "resource_conflict")
            for group in (sentinel, own_group):
                record = group.record
                self.assertTrue(
                    owns_loopback_listener(
                        record.identity, record.listener, record.port, monotonic() + 5
                    )
                )
