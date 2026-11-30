"""Offline acceptance checks at the real mise/uv command boundaries."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DeveloperWorkflowTests(unittest.TestCase):
    def setUp(self):
        mise = shutil.which("mise")
        uv = shutil.which("uv")
        if mise is None or uv is None:
            raise RuntimeError(
                "Nix-provided mise and uv are required; tests do not install them"
            )
        self.mise_command = str(Path(mise).resolve())
        self.uv_command = str(Path(uv).resolve())
        self.directory = tempfile.TemporaryDirectory(prefix="nixos-dev-workflow-")
        self.addCleanup(self.directory.cleanup)
        home = Path(self.directory.name)
        self.env = {
            key: os.environ[key]
            for key in ("PATH", "NIX_SSL_CERT_FILE", "SSL_CERT_FILE")
            if key in os.environ
        }
        self.env.update(
            {
                "HOME": str(home),
                "MISE_CONFIG_DIR": str(home / "config"),
                "MISE_GLOBAL_CONFIG_FILE": str(home / "global.toml"),
                "MISE_CEILING_PATHS": str(ROOT.parent),
                "MISE_DATA_DIR": str(home / "data"),
                "MISE_STATE_DIR": str(home / "state"),
                "MISE_CACHE_DIR": str(home / "cache"),
                "MISE_TRUSTED_CONFIG_PATHS": str(ROOT),
                "MISE_AUTO_INSTALL": "false",
                "MISE_TASK_RUN_AUTO_INSTALL": "false",
                "UV_PYTHON": str(Path(sys.executable).resolve()),
                "UV_PYTHON_DOWNLOADS": "never",
                "UV_NO_MANAGED_PYTHON": "true",
                "UV_NO_BUILD": "true",
                "UV_OFFLINE": "true",
                "UV_PROJECT_ENVIRONMENT": str(home / ".venv"),
                "UV_CACHE_DIR": os.environ.get(
                    "UV_CACHE_DIR",
                    str(
                        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
                        / "uv"
                    ),
                ),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONNOUSERSITE": "1",
            }
        )

    def mise(self, task, project=ROOT, cwd=None, extra_args=()):
        env = dict(
            self.env,
            MISE_CEILING_PATHS=str(project.parent),
            MISE_TRUSTED_CONFIG_PATHS=os.pathsep.join([str(ROOT), self.directory.name]),
        )
        return subprocess.run(
            [
                self.mise_command,
                "run",
                task,
                *(["--", *extra_args] if extra_args else []),
            ],
            cwd=cwd or project,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def fixture_project(self):
        project = Path(self.directory.name) / "project"
        project.mkdir()
        for name in ["mise.toml", "pyproject.toml", "uv.lock"]:
            shutil.copy2(ROOT / name, project / name)
        for directory, marker in [
            ("libvirt/tests", "VM_SUITE_RAN"),
            ("local-llm/tests", "LLM_SUITE_RAN"),
            ("tests", "WORKFLOW_SUITE_RAN"),
        ]:
            target = project / directory
            target.mkdir(parents=True)
            (target / "test_example.py").write_text(
                "import unittest\nprint(" + repr(marker) + ")\n"
                "class Example(unittest.TestCase):\n"
                "    def test_example(self):\n"
                "        self.assertTrue(True)\n"
            )
        return project

    def test_validate_runs_checks_tests_and_read_only_nix_evaluation(self):
        project = self.fixture_project()
        (project / "fix.py").write_text('"""Workflow fixture."""\n')
        (project / "flake.nix").write_text("{ outputs = { self }: {}; }\n")
        setup = self.mise("deps:sync", project)
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        formatted = subprocess.run(
            [
                self.uv_command,
                "--no-config",
                "run",
                "--offline",
                "--no-sync",
                "--no-managed-python",
                "--no-python-downloads",
                "ruff",
                "format",
                "fix.py",
                "libvirt",
                "local-llm/tests",
                "tests",
            ],
            cwd=project,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(formatted.returncode, 0, formatted.stdout + formatted.stderr)
        result = self.mise("validate", project)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("WORKFLOW_SUITE_RAN", result.stdout + result.stderr)
        (project / "flake.nix").write_text(
            '{ outputs = { self }: throw "NIX_EVALUATION_TRACER"; }\n'
        )
        failed = self.mise("validate", project)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("NIX_EVALUATION_TRACER", failed.stdout + failed.stderr)
        self.assertFalse((project / "flake.lock").exists())

    def test_workflow_tests_run_through_mise_without_losing_the_offline_cache(self):
        setup = self.mise("deps:sync")
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("test:workflow", extra_args=("-k", "explicit_setup"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("\nOK", result.stdout + result.stderr)

    def test_shell_check_detects_syntax_without_executing_the_script(self):
        project = self.fixture_project()
        (project / "invalid.sh").write_text(
            "#!/usr/bin/env bash\nprintf 'SHELL_SCRIPT_EXECUTED'\nif\n"
        )
        result = self.mise("check:shell", project)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid.sh", result.stdout + result.stderr)
        self.assertNotIn("SHELL_SCRIPT_EXECUTED", result.stdout)

    def test_dependency_auditor_is_available_without_querying_a_service(self):
        setup = self.mise("deps:sync")
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("deps:audit", extra_args=("--help",))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("pip-audit", result.stdout)

    def test_security_check_reports_a_known_unsafe_operation(self):
        project = self.fixture_project()
        (project / "fix.py").write_text("import pickle\npickle.loads(b'unsafe')\n")
        setup = self.mise("deps:sync", project)
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("check:security", project)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(result.stdout, result.stderr)
        findings = json.loads(result.stdout)["results"]
        self.assertIn("B301", [finding["test_id"] for finding in findings])

    def test_typecheck_reports_an_actual_type_error(self):
        project = self.fixture_project()
        (project / "fix.py").write_text("problem: int = 'not-an-integer'\n")
        setup = self.mise("deps:sync", project)
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("check:types", project)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            '"severity": "error"', result.stdout, result.stdout + result.stderr
        )
        self.assertIn("fix.py", result.stdout)

    def test_format_check_reports_bad_formatting_without_rewriting_source(self):
        project = self.fixture_project()
        source = project / "fix.py"
        original = "value= 1\n"
        source.write_text(original)
        setup = self.mise("deps:sync", project)
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("check:python", project)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Would reformat", result.stdout + result.stderr)
        self.assertEqual(source.read_text(), original)

    def test_developer_checks_first_party_python_without_mutating_it(self):
        setup = self.mise("deps:sync")
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("check:python")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_stale_manifest_is_rejected_without_rewriting_the_lock(self):
        project = self.fixture_project()
        setup = self.mise("deps:sync", project)
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        lock = (project / "uv.lock").read_bytes()
        manifest = project / "pyproject.toml"
        manifest.write_text(
            manifest.read_text().replace(">=3.13,<3.14", ">=3.13,<3.15")
        )
        result = self.mise("test:libvirt", project)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((project / "uv.lock").read_bytes(), lock)

    def test_failed_suite_is_not_reported_as_a_successful_test_run(self):
        project = self.fixture_project()
        setup = self.mise("deps:sync", project)
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        (project / "libvirt/tests/test_example.py").write_text(
            "import unittest\nclass Example(unittest.TestCase):\n"
            "    def test_expected_failure(self):\n"
            "        self.fail('WORKFLOW_FAILURE_TRACER')\n"
        )
        result = self.mise("test", project)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("WORKFLOW_FAILURE_TRACER", result.stdout + result.stderr)
        self.assertNotIn("LLM_SUITE_RAN", result.stdout + result.stderr)

    def test_tests_work_when_invoked_from_a_project_subdirectory(self):
        setup = self.mise("deps:sync")
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("test:libvirt", cwd=ROOT / "libvirt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_one_test_command_runs_all_first_party_suites(self):
        project = self.fixture_project()
        setup = self.mise("deps:sync", project)
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("test", project)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for marker in ["VM_SUITE_RAN", "LLM_SUITE_RAN", "WORKFLOW_SUITE_RAN"]:
            self.assertIn(marker, result.stdout + result.stderr)

    def test_explicit_setup_provisions_the_locked_development_tools(self):
        result = self.mise("deps:sync")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = subprocess.run(
            [
                self.uv_command,
                "run",
                "--offline",
                "--no-sync",
                "--no-managed-python",
                "--no-python-downloads",
                "python",
                "-c",
                "from importlib.metadata import version; print(','.join(version(p) for p in ['ruff','bandit','pyright','pip-audit']))",
            ],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(result.stdout.strip().split(",")), 4)

    def test_developer_runs_local_llm_contract_tests_without_a_provider(self):
        setup = self.mise("deps:sync")
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("test:local-llm")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("\nOK", result.stdout + result.stderr)

    def test_ordinary_tests_refuse_missing_setup_instead_of_installing(self):
        result = self.mise("test:libvirt")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("mise run deps:sync", result.stdout + result.stderr)

    def test_developer_runs_the_vm_unit_suite_without_a_vm(self):
        setup = self.mise("deps:sync")
        self.assertEqual(setup.returncode, 0, setup.stdout + setup.stderr)
        result = self.mise("test:libvirt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("\nOK", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
