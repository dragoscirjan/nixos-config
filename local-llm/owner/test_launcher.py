"""Exercise the observer against a fake loopback peer, never a real launcher."""

import socketserver
import threading
import unittest
from contextlib import contextmanager, suppress
from typing import cast

from .launcher import LlamactlObserver
from .profiles import MAX_JSON_BYTES, OwnerError


VERSION = b"Version: v0.23.1\nCommit: unknown\n"
INVENTORY = "/api/v1/instances"
VERSION_PATH = "/api/v1/version"
FIXTURE_KEY = "fixture-key"
type ResponseScript = tuple[tuple[float, bytes], ...]


def response(body: bytes, headers: bytes | None = None, status: int = 200) -> bytes:
    if headers is None:
        headers = f"Content-Length: {len(body)}\r\n".encode("ascii")
    return (
        f"HTTP/1.1 {status} Fixture\r\nConnection: close\r\n".encode("ascii")
        + headers
        + b"\r\n"
        + body
    )


class FixtureServer(socketserver.ThreadingTCPServer):
    def __init__(self, scripts: dict[str, ResponseScript]):
        super().__init__(("127.0.0.1", 0), FixtureHandler)
        self.scripts = scripts
        self.calls: list[tuple[str, str, str | None]] = []
        self.finished = threading.Event()


class FixtureHandler(socketserver.StreamRequestHandler):
    timeout = 2

    def handle(self):
        server = cast(FixtureServer, self.server)
        with suppress(OSError):
            method, target, _ = self.rfile.readline(512).decode("ascii").split()
            authorization = None
            for _ in range(32):
                line = self.rfile.readline(1024).decode("ascii")
                if line in ("", "\r\n"):
                    break
                if line.lower().startswith("authorization:"):
                    authorization = line.split(":", 1)[1].strip()
            server.calls.append((method, target, authorization))
            for delay, chunk in server.scripts.get(
                target, ((0, response(b"", status=404)),)
            ):
                if server.finished.wait(delay):
                    break
                self.wfile.write(chunk)


@contextmanager
def launcher(
    inventory: bytes,
    *,
    version: bytes | None = None,
    scripts: dict[str, ResponseScript] | None = None,
):
    with FixtureServer(
        {
            VERSION_PATH: ((0, version if version is not None else response(VERSION)),),
            INVENTORY: ((0, inventory),),
        }
        | (scripts or {})
    ) as server:
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        worker.start()
        try:
            yield (
                server,
                {
                    "LOCAL_LLM_LLAMACTL_PORT": str(server.server_address[1]),
                    "LOCAL_LLM_LLAMACTL_MANAGEMENT_KEY": FIXTURE_KEY,
                },
            )
        finally:
            server.finished.set()
            server.shutdown()
            worker.join()


class LauncherTests(unittest.TestCase):
    def test_numeric_id_is_matched_using_only_fixed_management_gets(self):
        data = b'[{"id":9,"name":"17","status":"stopped"},{"id":17,"status":"running","credentials":"fixture-private"}]'
        with launcher(response(data)) as (server, environment):
            self.assertEqual(LlamactlObserver(environment).state("17"), "running")
        self.assertEqual(
            server.calls,
            [
                ("GET", path, "Bearer " + FIXTURE_KEY)
                for path in (VERSION_PATH, INVENTORY)
            ],
        )

    def test_absence_and_unsanitized_status_are_distinct(self):
        for data, state in (
            (b"[]", "absent"),
            (b'[{"id":9,"name":"17","status":"running"}]', "absent"),
            (b'[{"id":17,"status":"fixture-private"}]', "unknown"),
        ):
            with (
                self.subTest(state=state),
                launcher(response(data)) as (_, environment),
            ):
                self.assertEqual(LlamactlObserver(environment).state("17"), state)

    def test_rejects_malformed_inventory_even_if_a_valid_row_matches(self):
        for data in (
            b"[{}]",
            b"[1]",
            b"invalid-json",
            b'[{"id":0}]',
            b'[{"id":-1}]',
            b'[{"id":"17"}]',
            b'[{"id":true}]',
            b'[{"id":17.0}]',
            b'[{"id":9223372036854775808}]',
            b'[{"id":17,"status":"running"},{}]',
        ):
            with self.subTest(data=data), launcher(response(data)) as (_, environment):
                with self.assertRaises(OwnerError) as caught:
                    LlamactlObserver(environment).state("17")
                self.assertEqual(caught.exception.code, "backend_failure")

    def test_duplicate_requested_id_is_ambiguous(self):
        with launcher(response(b'[{"id":17,"status":"running"},{"id":17}]')) as (
            _,
            environment,
        ):
            with self.assertRaises(OwnerError) as caught:
                LlamactlObserver(environment).state("17")
            self.assertEqual(caught.exception.code, "resource_conflict")

    def test_denial_redirect_wrong_version_and_size_do_not_fetch_inventory(self):
        for wire, code in (
            (response(b"fixture-private", status=401), "forbidden"),
            (response(b"fixture-private", status=403), "forbidden"),
            (
                response(
                    b"fixture-private",
                    b"Location: https://fixture.invalid/\r\n",
                    status=302,
                ),
                "provider_unavailable",
            ),
            (response(b"Version: v0.0.1\n"), "provider_unavailable"),
            (response(b"x" * (MAX_JSON_BYTES + 1)), "backend_failure"),
            (response(b"x" * (MAX_JSON_BYTES + 1), b""), "backend_failure"),
        ):
            with (
                self.subTest(code=code),
                launcher(response(b"[]"), version=wire) as (server, environment),
            ):
                with self.assertRaises(OwnerError) as caught:
                    LlamactlObserver(environment).state("17")
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("fixture-private", str(caught.exception))
                self.assertEqual([path for _, path, _ in server.calls], [VERSION_PATH])

    def test_complete_fixed_close_delimited_and_chunked_bodies(self):
        for wire in (
            response(b"[]"),
            response(b"[]", b""),
            response(b"2\r\n[]\r\n0\r\n\r\n", b"Transfer-Encoding: chunked\r\n"),
        ):
            with self.subTest(wire=wire), launcher(wire) as (_, environment):
                self.assertEqual(LlamactlObserver(environment).state("17"), "absent")

    def test_rejects_truncated_fixed_length_body_even_if_its_json_is_valid(self):
        with launcher(response(b"[]", b"Content-Length: 64\r\n")) as (_, environment):
            with self.assertRaises(OwnerError) as caught:
                LlamactlObserver(environment).state("17")
            self.assertEqual(caught.exception.code, "backend_failure")

    def test_observation_deadline_is_shared_by_both_gets(self):
        scripts = {
            VERSION_PATH: (
                (0, response(b"", f"Content-Length: {len(VERSION)}\r\n".encode())),
                (1.2, VERSION),
            ),
            INVENTORY: ((0, response(b"", b"Content-Length: 2\r\n")), (1.2, b"[]")),
        }
        with launcher(response(b"[]"), scripts=scripts) as (server, environment):
            with self.assertRaises(OwnerError) as caught:
                LlamactlObserver(environment).state("17")
            self.assertEqual(caught.exception.code, "deadline_exceeded")
            self.assertTrue(caught.exception.retryable)
            self.assertEqual(
                [path for _, path, _ in server.calls], [VERSION_PATH, INVENTORY]
            )

    def test_slow_header_progress_does_not_reset_deadline(self):
        script = (
            (0, b"HTTP/1.1 200 OK\r\n"),
            (0.6, b"X-One: fixture\r\n"),
            (0.6, b"X-Two: fixture\r\n"),
            (0.6, b"X-Three: fixture\r\n"),
            (0.6, b"\r\n" + VERSION),
        )
        with launcher(response(b"[]"), scripts={VERSION_PATH: script}) as (
            server,
            environment,
        ):
            with self.assertRaises(OwnerError) as caught:
                LlamactlObserver(environment).state("17")
            self.assertEqual(caught.exception.code, "deadline_exceeded")
            self.assertTrue(caught.exception.retryable)
            self.assertEqual([path for _, path, _ in server.calls], [VERSION_PATH])

    def test_no_connection_for_invalid_environment(self):
        for override, code in (
            (
                {"LOCAL_LLM_LLAMACTL_MANAGEMENT_KEY": "key\r\nX-Header: value"},
                "unauthenticated",
            ),
            ({"LOCAL_LLM_LLAMACTL_PORT": "http://fixture-host"}, "invalid_request"),
        ):
            with (
                self.subTest(code=code),
                launcher(response(b"[]")) as (server, environment),
            ):
                with self.assertRaises(OwnerError) as caught:
                    LlamactlObserver(environment | override).state("17")
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(server.calls, [])
