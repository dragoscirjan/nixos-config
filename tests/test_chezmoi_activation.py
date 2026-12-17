"""Exercise the chezmoi activation launcher with a stripped environment."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")
NIX = shutil.which("nix")
ACTIVATION = """
let
  fixture = builtins.getEnv "CHEZMOI_TEST_FIXTURE";
  config = import ./modules/templates/app/shells.nix {
    isHomeManager = true;
    lib.hm.dag.entryAfter = _: text: text;
    pkgs = {
      git = "${fixture}/git";
      openssh = "${fixture}/openssh";
      chezmoi = "${fixture}/chezmoi";
      writeShellScript = builtins.toFile;
    };
  };
in config.home.activation.chezmoiInit
"""


@unittest.skipUnless(NIX and BASH, "Nix and Bash are required for the launcher test")
class ChezmoiActivationTests(unittest.TestCase):
    def test_chezmoi_finds_ssh_without_the_interactive_path(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home = root / "home"
        (home / ".local/share/chezmoi/.git").mkdir(parents=True)
        empty = root / "empty"
        empty.mkdir()
        ssh = root / "openssh/bin/ssh"
        chezmoi = root / "chezmoi/bin/chezmoi"
        for path, body in (
            (ssh, "exit 1"),
            (chezmoi, '[ "$*" = "apply --no-tty" ] && command -v ssh'),
        ):
            path.parent.mkdir(parents=True)
            path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
            path.chmod(0o755)

        activation = subprocess.run(
            [NIX, "eval", "--offline", "--impure", "--raw", "--expr", ACTIVATION],
            cwd=REPO,
            env=os.environ | {"CHEZMOI_TEST_FIXTURE": str(root)},
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout
        result = subprocess.run(
            [BASH, "-e", "-c", 'run() { "$0" "$1"; }\n' + activation, BASH],
            env={"HOME": str(home), "PATH": str(empty)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(ssh))
