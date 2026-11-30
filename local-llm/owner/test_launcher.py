"""Deterministic launcher boundary tests; mock transport, no sockets."""

import json
import unittest
from unittest.mock import patch

from .launcher import LlamactlObserver
from .profiles import MAX_JSON_BYTES, OwnerError


ENVIRONMENT = {
    "LOCAL_LLM_LLAMACTL_PORT": "18000",
    "LOCAL_LLM_LLAMACTL_MANAGEMENT_KEY": "fixture-key",
}
VERSION = b"Version: v0.23.1\nCommit: unknown\n"


class LauncherTests(unittest.TestCase):
    def test_only_reads_trusted_loopback_and_does_not_expose_raw_inventory(self):
        data = json.dumps(
            [
                {"id": "different-instance", "status": "running"},
                {
                    "id": "fixture-instance",
                    "status": "running",
                    "credentials": "fixture-data",
                },
            ]
        ).encode()
        with patch("owner.launcher.http.client.HTTPConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.side_effect = [VERSION, data]
            self.assertEqual(
                LlamactlObserver(ENVIRONMENT).state("fixture-instance"), "running"
            )
        self.assertEqual(connect.call_count, 2)
        connect.assert_called_with("127.0.0.1", 18000, timeout=2)
        self.assertEqual(
            [call.args for call in connection.request.call_args_list],
            [
                ("GET", "/api/v1/version"),
                ("GET", "/api/v1/instances"),
            ],
        )
        for call in connection.request.call_args_list:
            self.assertEqual(
                call.kwargs["headers"], {"Authorization": "Bearer fixture-key"}
            )
        self.assertEqual(connection.close.call_count, 2)

    def test_auth_redirect_timeout_and_response_size_use_safe_errors(self):
        for status, body, code in (
            (401, b"fixture-private", "forbidden"),
            (403, b"fixture-private", "forbidden"),
            (302, b"fixture-private", "provider_unavailable"),
            (200, b"x" * (MAX_JSON_BYTES + 1), "backend_failure"),
        ):
            with (
                self.subTest(status=status, code=code),
                patch("owner.launcher.http.client.HTTPConnection") as connect,
            ):
                connection = connect.return_value
                response = connection.getresponse.return_value.__enter__.return_value
                response.status = status
                response.read.return_value = body
                with self.assertRaises(OwnerError) as caught:
                    LlamactlObserver(ENVIRONMENT).state("fixture-instance")
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("fixture-private", str(caught.exception))
                connection.request.assert_called_once()
                connection.close.assert_called_once()
        with patch("owner.launcher.http.client.HTTPConnection") as connect:
            connect.return_value.getresponse.side_effect = TimeoutError(
                "fixture-private"
            )
            with self.assertRaises(OwnerError) as caught:
                LlamactlObserver(ENVIRONMENT).state("fixture-instance")
            self.assertEqual(caught.exception.code, "deadline_exceeded")
            self.assertTrue(caught.exception.retryable)

    def test_not_ready_for_unknown_or_missing_instance(self):
        for reply, state in (
            (b"[]", "absent"),
            (b'[{"id":"fixture-instance","status":"fixture-private"}]', "unknown"),
        ):
            with (
                self.subTest(state=state),
                patch.object(LlamactlObserver, "_get", side_effect=[VERSION, reply]),
            ):
                self.assertEqual(
                    LlamactlObserver(ENVIRONMENT).state("fixture-instance"), state
                )

    def test_wrong_version_duplicate_ids_and_malformed_inventory(self):
        for responses, code in (
            ([b"Version: v0.0.1\n"], "provider_unavailable"),
            (
                [VERSION, b'[{"id":"fixture-instance"},{"id":"fixture-instance"}]'],
                "resource_conflict",
            ),
            ([VERSION, b"[1]"], "backend_failure"),
            ([VERSION, b"invalid-json"], "backend_failure"),
        ):
            with (
                self.subTest(code=code),
                patch.object(LlamactlObserver, "_get", side_effect=responses) as get,
            ):
                with self.assertRaises(OwnerError) as caught:
                    LlamactlObserver(ENVIRONMENT).state("fixture-instance")
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(get.call_count, len(responses))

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
                patch("owner.launcher.http.client.HTTPConnection") as connect,
            ):
                with self.assertRaises(OwnerError) as caught:
                    LlamactlObserver(ENVIRONMENT | override).state("fixture-instance")
                self.assertEqual(caught.exception.code, code)
                connect.assert_not_called()
