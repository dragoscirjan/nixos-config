"""Explicit opt-in CLI acceptance checks for the weightless native launcher probe."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import unittest

from lifecycle_probe import DEFAULT_OBSERVATION_SECONDS


# Allow separate time for the version check and owned-child cleanup.
HARD_TIMEOUT_SECONDS = DEFAULT_OBSERVATION_SECONDS + 100


class NativeAcceptance(unittest.TestCase):
    launcher = None

    @classmethod
    def setUpClass(cls):
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(Path(__file__).with_name("lifecycle_probe.py")),
                    "--llamactl",
                    str(cls.launcher),
                    "--timeout-seconds",
                    str(DEFAULT_OBSERVATION_SECONDS),
                ],
                capture_output=True,
                text=True,
                timeout=HARD_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as error:
            recovery = (error.stderr or b"").decode(errors="replace")
            raise AssertionError(
                "lifecycle probe hit its hard limit; cleanup is unconfirmed.\n"
                + recovery
            ) from None
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        cls.report = json.loads(result.stdout)

    def test_simultaneous_admin_starts_are_observed_not_mistaken_for_admission(self):
        observation = self.report["scenarios"]["simultaneous_admin_starts"]
        self.assertEqual(observation["configuredCapacity"], 1)
        self.assertEqual(observation["observedRunning"], 2)
        self.assertFalse(observation["policySatisfied"])

    def test_busy_switch_waits_while_prior_stream_is_held(self):
        observation = self.report["scenarios"]["busy_switch"]
        self.assertTrue(observation["waitedWhilePriorActive"])
        self.assertFalse(observation["replacementRunningBeforeClientClose"])
        self.assertTrue(observation["priorShutdownRecordedBeforeReplacementStarted"])
        self.assertTrue(observation["priorProcessAbsentAfterSwitch"])

    def test_controller_restart_is_observed_before_orphan_cleanup(self):
        observation = self.report["scenarios"]["orphan_restart"]
        self.assertTrue(observation["orphanReachableBeforeRestart"])
        self.assertTrue(observation["newControllerObserved"])
        self.assertIsInstance(observation["orphanReachableAfterRestart"], bool)
        self.assertTrue(observation["harnessRecoveryAfterRestartObservation"])

    def test_startup_autoload_is_observed_without_an_inference_request(self):
        observation = self.report["scenarios"]["startup_autoload"]
        self.assertTrue(observation["backendStarted"])
        self.assertEqual(observation["inferenceRequestsBeforeObservation"], 0)

    def test_backend_restart_api_replaces_only_the_owned_fixture(self):
        observation = self.report["scenarios"]["backend_restart"]
        self.assertTrue(observation["identityChanged"])
        self.assertTrue(observation["assignedPortPreserved"])
        self.assertTrue(observation["replyAfterRestart"])

    def test_simultaneous_inference_start_paths_are_investigated(self):
        observation = self.report["scenarios"]["simultaneous_on_demand_starts"]
        self.assertEqual(observation["requestsAttempted"], 2)
        self.assertEqual(len(observation["outcomes"]), 2)
        statuses = {"completed": 200, "capacity-refused": 503}
        self.assertTrue(
            any(item["outcome"] == "completed" for item in observation["outcomes"])
        )
        for item in observation["outcomes"]:
            self.assertIn(item["outcome"], statuses)
            self.assertEqual(item["httpStatus"], statuses[item["outcome"]])
        self.assertGreaterEqual(observation["sampledMaximumRunning"], 1)
        self.assertIsInstance(observation["capacitySatisfiedInSamples"], bool)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llamactl", type=Path, required=True)
    parser.add_argument("--case", default="simultaneous_admin_starts")
    args = parser.parse_args()
    NativeAcceptance.launcher = args.llamactl
    names = [
        name
        for name in unittest.defaultTestLoader.getTestCaseNames(NativeAcceptance)
        if args.case == "all" or args.case in name
    ]
    if not names:
        parser.error("no matching acceptance case")
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.TestSuite(NativeAcceptance(name) for name in names)
    )
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    raise SystemExit(main())
