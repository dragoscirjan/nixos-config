"""Exercise the rebuild wrapper without building or activating a host."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parents[1] / "rebuild-nixos.sh"
BASH = shutil.which("bash") or ""


@unittest.skipUnless(BASH, "Bash is required for the rebuild wrapper")
class RebuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        marker = self.root / "NIXOS"
        marker.touch()
        self.wrapper = self.root / "rebuild.sh"
        self.wrapper.write_text(WRAPPER.read_text().replace("/etc/NIXOS", str(marker)))
        # Only these commands exist on PATH. No sudo or activation tool is available.
        for name, body in {
            "uname": "echo Linux",
            "hostname": "echo tw-nixos.lan",
            "nix": 'printf "%s\\n" "$@"; exit "$BUILD_STATUS"',
        }.items():
            tool = self.root / name
            tool.write_text(f"#!/bin/sh\n{body}\n")
            tool.chmod(0o755)

    def test_build_only_targets_the_host_and_preserves_build_failures(self):
        for status in (0, 17):
            with self.subTest(status=status):
                result = subprocess.run(
                    [BASH, str(self.wrapper), "build"],
                    cwd=self.root,
                    env={"PATH": str(self.root), "BUILD_STATUS": str(status)},
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                lines = result.stdout.splitlines()
                self.assertIn("build", lines)
                self.assertIn(
                    ".#nixosConfigurations.tw-nixos.config.system.build.toplevel", lines
                )
                self.assertIn("--no-link", lines)
                self.assertIn("--no-write-lock-file", lines)
                self.assertNotIn("--install-bootloader", lines)
                self.assertNotIn("--sudo", lines)
