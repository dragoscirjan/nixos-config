"""Exercise the shared Synergy installer without installing software."""

import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "install-synergy.sh"
TOOLS = REPO / "tests/fixtures/synergy_tool.py"
BASH = shutil.which("bash") or ""
NIX = shutil.which("nix") or ""
TEST_VERSION = "3.12.4"


def nix_eval(expression, *extra):
    return subprocess.run(
        [NIX, "eval", "--offline", "--no-write-lock-file", "--raw", *extra, expression],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    ).stdout


@unittest.skipUnless(BASH, "Bash is required to exercise the shell installer")
class SynergyInstallerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.apps = self.root / "Applications"
        self.apps.mkdir()
        self.release = self.root / "os-release"
        self.installer = self.root / "installer.sh"
        # Sandbox the two fixed system paths without adding production overrides.
        text = INSTALLER.read_text(encoding="utf-8")
        text = text.replace("/etc/os-release", str(self.release))
        self.installer.write_text(
            text.replace("/Applications", str(self.apps)), encoding="utf-8"
        )
        tools = self.root / "bin"
        tools.mkdir()
        # NixOS does not provide coreutils in Python's default /bin:/usr/bin.
        for name in ("mktemp", "mkdir", "mv", "rm"):
            binary = shutil.which(name)
            if binary is None:
                self.skipTest(f"{name} is required")
            (tools / name).symlink_to(binary)
        for name in (
            "ostree",
            "uname",
            "curl",
            "hdiutil",
            "cp",
            "sudo",
            "apt-get",
            "rpm",
            "flatpak",
        ):
            stub = tools / name
            command = shlex.join((sys.executable, str(TOOLS), name))
            stub.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
            stub.chmod(0o755)
        self.env = {
            "PATH": f"{tools}{os.pathsep}{os.defpath}",
            "FIXTURE": str(self.root),
            "TMPDIR": str(self.root),
        }

    def install(self, platform, filename, *options, system="Linux", fail_copy=False):
        env = self.env | {
            "SYSTEM": system,
            "ARCH": "arm64" if system == "Darwin" else "x86_64",
            "VENDOR_PLATFORM": platform,
            "FILENAME": filename,
        }
        if fail_copy:
            env["FAIL_COPY"] = "1"
        return subprocess.run(
            [BASH, str(self.installer), TEST_VERSION, *options],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def assert_installed(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("eyJmaXh0dXJlIjowfQ", result.stdout + result.stderr)

    def test_linux_reconciles_the_requested_release_on_every_run(self):
        apt = ["apt-get", "install", "-y", "--reinstall", "--allow-downgrades"]
        rpm = ["rpm", "-U", "--replacepkgs", "--oldpackage"]
        flatpak = [
            "flatpak",
            "install",
            "--system",
            "--noninteractive",
            "--bundle",
        ]
        cases = [
            ("ubuntu", "26.04", "ubuntu-26.04", "noble.deb", apt, ()),
            ("ubuntu", "24.04", "ubuntu-24.04", "noble.deb", apt, ()),
            ("ubuntu", "22.04", "ubuntu-22.04", "jammy.deb", apt, ()),
            ("debian", "13", "debian-13", "noble.deb", apt, ()),
            ("debian", "12", "debian-12", "jammy.deb", apt, ()),
            ("fedora", "42", "fedora-42", "noble.rpm", rpm, ()),
            ("fedora", "43", "fedora-43", "noble.rpm", rpm, ()),
            ("fedora", "44", "fedora-44", "noble.rpm", rpm, ()),
            ("arch", "rolling", "flatpak", "noble.flatpak", flatpak, ()),
            ("nixos", "current", "flatpak", "noble.flatpak", flatpak, ()),
            ("ubuntu", "24.04", "flatpak", "noble.flatpak", flatpak, ("--flatpak",)),
        ]
        journal = self.root / "transactions"
        for distro, release, platform, artifact, command, options in cases:
            with self.subTest(distro=distro, release=release, platform=platform):
                journal.unlink(missing_ok=True)
                (self.root / "installed").unlink(missing_ok=True)
                self.release.write_text(
                    f"ID={distro}\nVERSION_ID={release}\n", encoding="utf-8"
                )
                build, ext = artifact.split(".")
                filename = f"synergy-{TEST_VERSION}-linux-{build}-x86_64.{ext}"
                for _ in range(2):
                    self.assert_installed(self.install(platform, filename, *options))
                events = journal.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    [json.loads(line) for line in events],
                    [command] if platform == "flatpak" else [command, command],
                )

    def test_flatpak_updates_a_different_commit_then_skips_the_same_bundle(self):
        installed = self.root / "installed"
        installed.write_text("b" * 64)
        filename = f"synergy-{TEST_VERSION}-linux-noble-x86_64.flatpak"
        for _ in range(2):
            self.assert_installed(self.install("flatpak", filename, "--flatpak"))
        self.assertEqual(installed.read_text(), "a" * 64)
        self.assertEqual(len((self.root / "transactions").read_text().splitlines()), 1)

    def test_flatpak_does_not_hide_install_or_verification_failures(self):
        filename = f"synergy-{TEST_VERSION}-linux-noble-x86_64.flatpak"
        for failure in ("import", "install", "wrong-commit"):
            with self.subTest(failure=failure):
                installed = self.root / "installed"
                installed.write_text("b" * 64)
                self.env["FLATPAK_FAILURE"] = failure
                result = self.install("flatpak", filename, "--flatpak")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(f"Synergy {TEST_VERSION} installed.", result.stdout)
                self.assertEqual(installed.read_text(), "b" * 64)

    def test_macos_replaces_an_existing_app_without_reading_bundle_metadata(self):
        old_app = self.apps / "Synergy.app"
        old_app.mkdir()
        (old_app / "old").touch()
        vendor_app = self.root / "vendor-app"
        vendor_app.mkdir()
        (vendor_app / "new").touch()

        self.assert_installed(
            self.install(
                "macos", f"synergy-{TEST_VERSION}-macos-arm64.dmg", system="Darwin"
            )
        )
        self.assertTrue((old_app / "new").is_file())
        self.assertFalse((old_app / "old").exists())

    def test_macos_keeps_the_existing_app_on_copy_failure(self):
        old_app = self.apps / "Synergy.app"
        old_app.mkdir()
        (old_app / "old").touch()
        (self.root / "vendor-app").mkdir()

        result = self.install(
            "macos",
            f"synergy-{TEST_VERSION}-macos-arm64.dmg",
            system="Darwin",
            fail_copy=True,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("Could not copy the new Synergy app", result.stderr)
        self.assertTrue((old_app / "old").is_file())


@unittest.skipUnless(NIX and BASH, "Nix and Bash are required for activation tests")
class SynergyActivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = nix_eval(".#lib.synergyVersion")

    def test_macos_activation_always_invokes_the_installer_with_the_flake_version(self):
        for host in ("mac-m1", "mac-m5"):
            with (
                self.subTest(host=host),
                tempfile.TemporaryDirectory(dir="/tmp") as tmp,
            ):
                apps = Path(tmp) / "Applications"
                plist = apps / "Synergy.app/Contents/Info.plist"
                hook = nix_eval(
                    f".#darwinConfigurations.{host}.config.home-manager.users.dragosc"
                    ".home.activation.installSynergy.data"
                ).replace("/Applications", str(apps))
                # Record the activation command without invoking the real installer.
                script = 'run() { printf "%s\\n" "$@"; }\n' + hook
                for installed in (None, self.version, "0.0.0"):
                    with self.subTest(installed=installed):
                        if installed is not None:
                            plist.parent.mkdir(parents=True, exist_ok=True)
                            plist.write_bytes(
                                plistlib.dumps(
                                    {"CFBundleShortVersionString": installed}
                                )
                            )
                        result = subprocess.run(
                            [BASH, "-e", "-c", script],
                            capture_output=True,
                            text=True,
                            check=True,
                            timeout=30,
                        )
                        args = result.stdout.splitlines()
                        self.assertGreaterEqual(len(args), 2)
                        self.assertTrue(args[-2].endswith("-install-synergy.sh"), args)
                        self.assertEqual(args[-1], self.version)

    def test_nixos_activation_restarts_the_service_with_the_flake_version(self):
        for host in ("tw-nixos", "vm-nixos"):
            with self.subTest(host=host):
                prefix = f".#nixosConfigurations.{host}.config.systemd"
                launcher = nix_eval(
                    f"{prefix}.services.synergy-install.serviceConfig.ExecStart",
                    "--apply",
                    "script: script.text",
                )
                args = shlex.split(launcher)
                self.assertGreaterEqual(len(args), 3)
                self.assertTrue(args[-3].endswith("-install-synergy.sh"))
                self.assertEqual(args[-2:], [self.version, "--flatpak"])
                unit = nix_eval(f'{prefix}.units."synergy-install.service".text')
                self.assertIn("PartOf=sysinit-reactivation.target", unit)
                self.assertRegex(unit, r"WantedBy=.*sysinit-reactivation\.target")
