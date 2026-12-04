"""Exercise durable launch fencing through the owner-approved RuntimeGuard seam."""

import os
import unittest
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

from test_llamactl_driver import LauncherDouble
from test_runtime_guard import certified_catalog

from owner.inference import LlamaCppChat
from owner.llamactl_driver import (
    LlamactlBinding,
    LlamactlForegroundDriver,
    options_digest,
)
from owner.managed import ManagedForegroundAdapter
from owner.process_evidence import (
    DarwinLocalProcessEvidence,
    PinnedDispatcher,
    PinnedLlamaServer,
    launch_once,
    provision_evidence,
)
from owner.process_probe import DarwinHost, ProcessIdentity
from owner.profiles import OwnerError
from owner.runtime import RuntimeGuard


class HostDouble:
    """OS/exec boundary only: no real process, executable or model is launched."""

    def __init__(self):
        self.process = None
        self.arguments = None
        self.group_live = False
        self.listening = False
        self.next_pid = 400
        self.dispatcher = ProcessIdentity(
            100, 100, os.geteuid(), 1000, "/fixture/llamactl"
        )
        self.dispatcher_live = True
        self.parent_matches = True
        self.retired_dispatchers = set()
        self.boot = "11111111-1111-1111-1111-111111111111"
        self.digest = "a" * 64
        self.exec_entered: Event | None = None
        self.exec_release: Event | None = None

    def boot_session(self):
        return self.boot

    def executable_digest(self, path, deadline):
        return self.digest

    def identity(self, pid):
        if pid == self.dispatcher.pid:
            return self.dispatcher if self.dispatcher_live else None
        return self.process if self.process and self.process.pid == pid else None

    def listener_identity(self, port, deadline):
        return self.dispatcher if self.dispatcher_live else None

    def argv(self, identity):
        if identity == self.dispatcher and self.dispatcher_live:
            return ("/fixture/llamactl",)
        return self.arguments if identity == self.process else None

    def owns_listener(self, identity, port, deadline):
        if identity == self.dispatcher:
            return self.dispatcher_live
        return identity == self.process and self.listening

    def pid_absent(self, pid):
        if pid in self.retired_dispatchers:
            return True
        if pid == self.dispatcher.pid:
            return not self.dispatcher_live
        return self.process is None or self.process.pid != pid

    def group_absent(self, pgid):
        if pgid in self.retired_dispatchers:
            return True
        if pgid == self.dispatcher.pgid:
            return not self.dispatcher_live
        return not self.group_live

    def port_free(self, port, deadline):
        return not self.listening

    def parent_identity(self):
        return self.dispatcher if self.parent_matches and self.dispatcher_live else None

    def begin_group(self):
        self.next_pid += 1
        self.process = ProcessIdentity(
            self.next_pid,
            self.next_pid,
            os.geteuid(),
            self.next_pid * 1000,
            "/fixture/python",
        )
        self.group_live = True
        return self.process

    def exec(self, argv):
        if self.exec_entered is not None:
            self.exec_entered.set()
            assert self.exec_release is not None
            if not self.exec_release.wait(3):
                raise TimeoutError
        before = self.process
        assert before is not None
        self.process = ProcessIdentity(
            before.pid, before.pgid, before.uid, before.birth_us, argv[0]
        )
        self.arguments = tuple(argv)
        self.listening = True

    def exit_group(self):
        self.process = None
        self.arguments = None
        self.group_live = False
        self.listening = False


class ProcessEvidenceTests(unittest.TestCase):
    def setup_guard(self, cleanup, root, *, backend_server=None, native_mtp=False):
        catalog, pin, _ = certified_catalog(native_mtp=native_mtp)
        launcher = LauncherDouble(cleanup, root)
        if backend_server is None:
            from test_managed_inference import ChatServer

            backend = ChatServer(cleanup)
            backend.key = "fixture-inference-key"
            backend_server = backend.server
        launcher.backend = backend_server
        launcher.serving = True
        launcher.options["backend_options"]["port"] = backend_server.server_port
        directory = root / "evidence"
        directory.mkdir(mode=0o700)
        environment = launcher.management_env()
        key_directory = root / "secrets"
        key_directory.mkdir(mode=0o700)
        key_file = (key_directory / "inference.key").resolve()
        key_file.touch(mode=0o600)
        key_file.write_text("fixture-inference-key\n")
        definition = PinnedLlamaServer(
            pin,
            "/fixture/llama-server",
            "a" * 64,
            "/fixture/approved.gguf",
            launcher.backend.server_port,
            2048,
            PinnedDispatcher(
                "/fixture/llamactl",
                "a" * 64,
                ("/fixture/llamactl",),
                int(environment["LOCAL_LLM_LLAMACTL_PORT"]),
            ),
            api_key_file=str(key_file),
        )
        host = HostDouble()
        provision_evidence(directory, definition, host=host)
        launcher.options["backend_options"]["args"] = [
            "--directory",
            str(directory),
            "--port",
            "{port}",
            "--operation",
            "unarmed",
        ]
        binding = LlamactlBinding(
            "managed-fixture", options_digest(launcher.options), operation_fenced=True
        )
        launcher.wire_start = lambda operation: launch_once(
            directory, operation, definition.port, host=host
        )
        launcher.wire_stop = host.exit_group

        def reopen(*, management_port=None, readiness="pinned"):
            evidence = DarwinLocalProcessEvidence(
                directory, definition, host_admission=lambda deadline: True, host=host
            )
            configured = (
                environment
                if management_port is None
                else {**environment, "LOCAL_LLM_LLAMACTL_PORT": management_port}
            )
            driver = LlamactlForegroundDriver(configured, {pin: binding}, evidence)
            adapter = ManagedForegroundAdapter(
                driver,
                {pin: "fixture-target"},
                inference={
                    pin: LlamaCppChat(
                        definition.port
                        if readiness != "wrong_port"
                        else definition.dispatcher.port,
                        "fixture-target",
                        bearer_token_file=str(key_file)
                        if readiness != "wrong_key"
                        else str(key_file.with_name("other.key")),
                    )
                }
                if readiness != "missing"
                else None,
                generation_admission=lambda profile, server, deadline: True,
            )
            return RuntimeGuard(
                root, catalog, {("fixture-provider", "fixture-resource"): adapter}
            )

        return reopen, launcher, host, pin, directory, definition

    def test_fenced_driver_owns_streams_across_controller_reopen_and_release(self):
        from test_managed_inference import ChatServer, FIRST, LAST, DONE, REQUEST

        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            backend = ChatServer(cleanup)
            backend.key = "fixture-inference-key"
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary), backend_server=backend.server
            )
            reopen().start(pin)
            self.assertEqual(list(reopen().generate(pin, REQUEST)), [FIRST, LAST, DONE])
            assert host.arguments is not None
            self.assertEqual(
                host.arguments[-2:],
                (
                    "--api-key-file",
                    str((Path(temporary) / "secrets" / "inference.key").resolve()),
                ),
            )
            self.assertNotIn("fixture-inference-key", host.arguments)
            reopen().stop(pin)
            self.assertIsNone(reopen().startup())
            self.assertFalse(host.group_live)
            self.assertEqual(launcher.actions, ["configure", "start", "stop"])

    def test_invalid_key_files_cannot_silently_disable_native_authentication(self):
        for fault in (
            "empty",
            "comments",
            "multiple",
            "public",
            "public-parent",
            "symlink",
            "hardlink",
            "fifo",
        ):
            with (
                self.subTest(fault=fault),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                root = Path(temporary)
                reopen, launcher, _, pin, _, _ = self.setup_guard(cleanup, root)
                key_file = root / "secrets" / "inference.key"
                if fault == "empty":
                    key_file.write_text("")
                elif fault == "comments":
                    key_file.write_text("# no configured key\n")
                elif fault == "multiple":
                    key_file.write_text("fixture-first-key\nfixture-second-key\n")
                elif fault == "public":
                    key_file.chmod(0o644)
                elif fault == "public-parent":
                    key_file.parent.chmod(0o755)
                elif fault == "symlink":
                    target = root / "another.key"
                    target.touch(mode=0o600)
                    target.write_text("fixture-inference-key")
                    key_file.unlink()
                    key_file.symlink_to(target)
                elif fault == "hardlink":
                    os.link(key_file, root / "another.key")
                elif fault == "fifo":
                    key_file.unlink()
                    os.mkfifo(key_file, mode=0o600)
                with self.assertRaises(OwnerError) as denied:
                    reopen().start(pin)
                self.assertEqual(denied.exception.code, "admission_denied")
                self.assertEqual(launcher.actions, [])

    def test_target_only_definition_cannot_silently_run_a_native_mtp_profile(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, _, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary), native_mtp=True
            )
            with self.assertRaises(OwnerError) as denied:
                reopen().start(pin)
            self.assertEqual(denied.exception.code, "unsupported_feature")
            self.assertEqual(launcher.actions, [])

    def test_fenced_start_requires_the_pinned_readiness_port_and_key_file(self):
        for readiness in ("missing", "wrong_port", "wrong_key"):
            with (
                self.subTest(readiness=readiness),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, launcher, _, pin, _, _ = self.setup_guard(
                    cleanup, Path(temporary)
                )
                with self.assertRaises(OwnerError) as denied:
                    reopen(readiness=readiness).start(pin)
                self.assertEqual(denied.exception.code, "admission_denied")
                self.assertEqual(launcher.received, [])

    def test_missing_private_inference_key_cannot_launch_an_unprotected_backend(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            reopen, launcher, _, pin, _, _ = self.setup_guard(cleanup, root)
            (root / "secrets" / "inference.key").unlink(missing_ok=True)
            with self.assertRaises(OwnerError) as denied:
                reopen().start(pin)
            self.assertEqual(denied.exception.code, "admission_denied")
            self.assertEqual(launcher.actions, [])

    def test_unpinned_management_port_receives_no_http_request(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, definition = self.setup_guard(
                cleanup, Path(temporary)
            )
            other_port = launcher.management_env()["LOCAL_LLM_LLAMACTL_PORT"]
            self.assertNotEqual(int(other_port), definition.dispatcher.port)
            with self.assertRaises(OwnerError) as denied:
                reopen(management_port=other_port).start(pin)
            self.assertEqual(denied.exception.code, "backend_failure")
            self.assertEqual(len(launcher.received), 0)
            self.assertFalse(host.group_live)

    def test_management_port_replacement_receives_no_credentials_or_http_request(self):
        from test_managed_inference import replaced_endpoint_at_connect

        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, definition = self.setup_guard(
                cleanup, Path(temporary)
            )
            with replaced_endpoint_at_connect(
                definition.dispatcher.port,
                lambda: setattr(host, "dispatcher_live", False),
            ) as replacement_observed:
                with self.assertRaises(OwnerError):
                    reopen().start(pin)
            self.assertTrue(replacement_observed.is_set())
            self.assertEqual(launcher.received, [])

    def test_other_user_dispatcher_cannot_receive_the_management_credential(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            host.dispatcher = replace(host.dispatcher, uid=os.geteuid() + 1)
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            self.assertEqual(launcher.received, [])

    def test_fenced_stop_sends_no_request_to_a_replaced_dispatcher(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            reopen().start(pin)
            wire_stop = ("POST", "/api/v1/instances/managed-fixture/stop")
            original_request = HTTPConnection.request
            replacement_observed = Event()

            def request(connection, method, url, *args, **kwargs):
                if (method, url) == wire_stop:
                    host.dispatcher = replace(
                        host.dispatcher, pid=101, pgid=101, birth_us=1001
                    )
                    replacement_observed.set()
                return original_request(connection, method, url, *args, **kwargs)

            with patch.object(HTTPConnection, "request", request):
                with self.assertRaises(OwnerError) as denied:
                    reopen().stop(pin)
            self.assertEqual(denied.exception.code, "backend_failure")
            self.assertTrue(replacement_observed.is_set())
            self.assertNotIn(wire_stop, launcher.received)
            self.assertEqual(launcher.actions, ["configure", "start"])
            self.assertTrue(host.group_live)
            with self.assertRaises(OwnerError) as blocked:
                reopen().startup()
            self.assertEqual(blocked.exception.code, "resource_conflict")

    def test_owned_launch_and_release_allow_a_new_reservation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            guard = reopen()
            allocation = guard.start(pin)
            guard.stop(pin)
            replacement = guard.start(pin)
            self.assertNotEqual(allocation.handle, replacement.handle)
            self.assertEqual(
                launcher.actions, ["configure", "start", "stop", "configure", "start"]
            )
            self.assertTrue(host.group_live)

    def test_lost_stop_reply_cannot_authorize_rearming_a_live_dispatcher(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            reopen().start(pin)
            launcher.drop_stop_reply = True
            with self.assertRaises(OwnerError):
                reopen().stop(pin)
            with self.assertRaises(OwnerError):
                reopen().startup(preload=pin)
            self.assertEqual(launcher.actions, ["configure", "start", "stop"])
            self.assertFalse(host.group_live)
            host.dispatcher_live = False
            self.assertIsNone(reopen().startup())

    def test_ready_allocation_survives_controller_reconstruction(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, _, pin, _, _ = self.setup_guard(cleanup, Path(temporary))
            allocation = reopen().start(pin)
            self.assertEqual(reopen().startup(preload=pin), allocation)
            reopen().stop(pin)
            self.assertIsNone(reopen().startup())
            self.assertEqual(launcher.actions, ["configure", "start", "stop"])

    def test_surviving_child_blocks_release_even_with_no_listener_or_leader(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            reopen().start(pin)
            host.process = None
            host.listening = False
            launcher.status = "stopped"
            with self.assertRaises(OwnerError):
                reopen().restart(pin)
            self.assertEqual(launcher.actions, ["configure", "start"])
            host.exit_group()
            self.assertIsNone(reopen().startup())

    def test_leader_moved_out_of_recorded_group_still_blocks_release(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            reopen().start(pin)
            assert host.process is not None
            host.process = replace(host.process, pgid=999)
            host.group_live = False
            host.listening = False
            launcher.status = "stopped"
            with self.assertRaises(OwnerError):
                reopen().restart(pin)
            self.assertEqual(launcher.actions, ["configure", "start"])

    def test_stale_identity_arguments_or_digest_never_authorize_stop(self):
        for fault in ("birth", "argv", "digest", "listener"):
            with (
                self.subTest(fault=fault),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, launcher, host, pin, _, _ = self.setup_guard(
                    cleanup, Path(temporary)
                )
                reopen().start(pin)
                assert host.process is not None
                assert host.arguments is not None
                if fault == "birth":
                    host.process = replace(host.process, birth_us=999999)
                elif fault == "argv":
                    host.arguments = (
                        *host.arguments,
                        "--model",
                        "/fixture/unrelated.gguf",
                    )
                elif fault == "digest":
                    host.digest = "b" * 64
                else:
                    host.listening = False
                with self.assertRaises(OwnerError):
                    reopen().stop(pin)
                self.assertEqual(launcher.actions, ["configure", "start"])
                self.assertTrue(host.group_live)

    def test_lost_reply_with_receipt_remains_blocked_until_group_absent(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            launcher.drop_start_reply = True
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            launcher.status = "stopped"
            with self.assertRaises(OwnerError):
                reopen().startup(preload=pin)
            self.assertEqual(launcher.actions, ["configure", "start"])
            host.exit_group()
            with self.assertRaises(OwnerError):
                reopen().startup()
            host.dispatcher_live = False
            self.assertIsNone(reopen().startup())

    def test_provisioning_cannot_reinitialize_lost_live_authority(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            root = Path(temporary)
            reopen, launcher, host, pin, directory, definition = self.setup_guard(
                cleanup, root
            )
            reopen().start(pin)
            host.process = None
            host.listening = False  # A surviving child need not own a listener.
            launcher.status = "stopped"
            (directory / "definition.json").unlink()
            (directory / "launches.json").unlink()
            (root / "reservation.json").unlink()
            try:
                provision_evidence(directory, definition, host=host)
            except OwnerError:
                pass
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            self.assertEqual(launcher.actions, ["configure", "start"])

    def test_missing_corrupt_or_other_boot_journal_does_not_authorize_mutation(self):
        for fault in ("missing", "corrupt", "boot", "permissions", "symlink"):
            with (
                self.subTest(fault=fault),
                TemporaryDirectory() as temporary,
                ExitStack() as cleanup,
            ):
                reopen, launcher, host, pin, directory, _ = self.setup_guard(
                    cleanup, Path(temporary)
                )
                reopen().start(pin)
                journal = directory / "launches.json"
                if fault == "missing":
                    journal.unlink()
                elif fault == "corrupt":
                    journal.write_text("{broken")
                elif fault == "boot":
                    host.boot = "22222222-2222-2222-2222-222222222222"
                elif fault == "permissions":
                    journal.chmod(0o644)
                else:
                    journal.rename(directory / "old.json")
                    journal.symlink_to(directory / "old.json")
                with self.assertRaises(OwnerError):
                    reopen().stop(pin)
                self.assertEqual(launcher.actions, ["configure", "start"])
                self.assertTrue(host.group_live)

    def test_start_survives_exec_gate_contention_after_dispatch_reply(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, directory, definition = self.setup_guard(
                cleanup, Path(temporary)
            )
            entered, release = Event(), Event()
            host.exec_entered, host.exec_release = entered, release
            errors = []
            worker = None
            contended = Event()
            finished = Event()

            def exec_worker(operation):
                try:
                    launch_once(directory, operation, definition.port, host=host)
                except Exception as error:
                    errors.append(error)
                finally:
                    finished.set()

            def dispatch(operation):
                nonlocal worker
                worker = Thread(target=exec_worker, args=(operation,))
                worker.start()
                if not entered.wait(2):
                    raise OSError("Fixture worker did not enter the gate.")

            def on_lock_wait(_seconds):
                # Called only after the actual nonblocking flock observed contention.
                contended.set()
                release.set()
                if not finished.wait(2):
                    raise TimeoutError

            launcher.wire_start = dispatch
            try:
                with patch("owner.process_evidence.sleep", on_lock_wait):
                    self.assertEqual(reopen().start(pin).profile_pin, pin)
                self.assertEqual(launcher.actions, ["configure", "start"])
            finally:
                release.set()
                if worker is not None:
                    worker.join(3)
            self.assertTrue(contended.is_set())
            self.assertEqual(errors, [])

    def test_pending_exec_holds_release_gate_across_controller_restart(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, directory, definition = self.setup_guard(
                cleanup, Path(temporary)
            )
            launcher.wire_start = lambda operation: None
            launcher.drop_start_reply = True
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            operation = launcher.options["backend_options"]["args"][-1]
            entered, release = Event(), Event()
            host.exec_entered, host.exec_release = entered, release
            errors = []

            def worker():
                try:
                    launch_once(directory, operation, definition.port, host=host)
                except Exception as error:
                    errors.append(error)

            thread = Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(OwnerError):
                    reopen().startup(preload=pin)
                self.assertEqual(launcher.actions, ["configure", "start"])
            finally:
                release.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with self.assertRaises(OwnerError):
                reopen().startup(preload=pin)
            host.exit_group()
            launcher.status = "stopped"
            with self.assertRaises(OwnerError):
                reopen().startup()
            host.dispatcher_live = False
            self.assertIsNone(reopen().startup())

    def test_closed_gate_refuses_a_late_start_from_the_original_dispatcher(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, directory, definition = self.setup_guard(
                cleanup, Path(temporary)
            )
            launcher.wire_start = lambda _operation: None
            launcher.drop_start_reply = True
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            operation = launcher.options["backend_options"]["args"][-1]
            with self.assertRaises(OwnerError) as pending:
                reopen().startup()
            self.assertEqual(pending.exception.code, "resource_conflict")
            self.assertTrue(host.dispatcher_live)
            with self.assertRaises(OwnerError):
                launch_once(directory, operation, definition.port, host=host)
            self.assertFalse(host.group_live)
            self.assertIsNone(host.arguments)

    def test_fenced_old_invocation_cannot_consume_a_new_operation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, directory, definition = self.setup_guard(
                cleanup, Path(temporary)
            )
            launcher.wire_start = lambda operation: None
            launcher.drop_start_reply = True
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            old = launcher.options["backend_options"]["args"][-1]
            launcher.status = "stopped"
            host.retired_dispatchers.add(host.dispatcher.pgid)
            host.dispatcher = replace(host.dispatcher, pid=101, pgid=101, birth_us=2000)
            self.assertIsNone(reopen().startup())
            launcher.drop_start_reply = False
            launcher.wire_start = lambda operation: launch_once(
                directory, operation, definition.port, host=host
            )
            allocation = reopen().start(pin)
            # External delayed-command delivery, not a call into provider internals.
            try:
                launcher.wire_start(old)
            except OwnerError:
                pass
            self.assertEqual(reopen().startup(preload=pin), allocation)
            self.assertEqual(
                launcher.actions, ["configure", "start", "configure", "start"]
            )

    def test_restarted_launcher_cannot_stop_a_different_allocation(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            reopen().start(pin)
            host.dispatcher = ProcessIdentity(
                101, 101, os.geteuid(), 2000, "/fixture/llamactl"
            )
            with self.assertRaises(OwnerError):
                reopen().stop(pin)
            self.assertEqual(launcher.actions, ["configure", "start"])
            self.assertTrue(host.group_live)

    def test_wrong_dispatcher_cannot_claim_launch_authority(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            host.parent_matches = False
            launcher.drop_start_reply = True
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            with self.assertRaises(OwnerError):
                reopen().stop(pin)
            self.assertEqual(launcher.actions, ["configure", "start"])

    def test_digest_ignores_access_time_but_rejects_identity_metadata_changes(self):
        content = b"fixture executable"
        with TemporaryDirectory() as temporary:
            path = Path(temporary).resolve() / "fixed-executable"
            path.write_bytes(content)
            original_fstat = os.fstat
            for atime_only in (True, False):
                with self.subTest(atime_only=atime_only):
                    probes = 0

                    def sampled(fd):
                        nonlocal probes
                        info = original_fstat(fd)
                        probes += 1
                        if probes == 1:
                            return info
                        values = list(info)
                        values[7] += 1
                        return os.stat_result(
                            values,
                            {
                                "st_atime_ns": info.st_atime_ns + 1_000_000_000,
                                "st_mtime_ns": info.st_mtime_ns + (not atime_only),
                                "st_ctime_ns": info.st_ctime_ns,
                            },
                        )

                    with patch.object(os, "fstat", sampled):
                        result = DarwinHost().executable_digest(
                            str(path), monotonic() + 2
                        )
                    self.assertEqual(
                        result, sha256(content).hexdigest() if atime_only else None
                    )

    def test_reconcile_failed_intent_write_only_when_backend_port_is_free(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, directory, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            replace_file = os.replace

            def interrupted_replace(source, target):
                if Path(target) == directory / "launches.json":
                    raise OSError("Fixture journal write interrupted.")
                return replace_file(source, target)

            with patch.object(os, "replace", interrupted_replace):
                with self.assertRaises(OwnerError):
                    reopen().start(pin)
            self.assertEqual(launcher.actions, [])
            host.listening = True
            with self.assertRaises(OwnerError) as blocked:
                reopen().startup()
            self.assertEqual(blocked.exception.code, "resource_conflict")
            host.listening = False
            self.assertIsNone(reopen().startup())
            self.assertEqual(reopen().start(pin).profile_pin, pin)
            self.assertEqual(launcher.actions, ["configure", "start"])

    def test_unclaimed_lost_dispatch_blocks_replacement_after_controller_restart(self):
        with TemporaryDirectory() as temporary, ExitStack() as cleanup:
            reopen, launcher, host, pin, _, _ = self.setup_guard(
                cleanup, Path(temporary)
            )
            launcher.wire_start = lambda operation: (
                None
            )  # Accepted work has not reached exec.
            launcher.drop_start_reply = True
            with self.assertRaises(OwnerError):
                reopen().start(pin)
            launcher.status = "stopped"  # Neither this nor a free port proves release.
            with self.assertRaises(OwnerError):
                reopen().startup(preload=pin)
            self.assertEqual(launcher.actions, ["configure", "start"])


if __name__ == "__main__":
    unittest.main()
