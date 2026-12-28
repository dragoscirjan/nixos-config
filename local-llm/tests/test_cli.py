from __future__ import annotations

import http.client
import json
import os
import select
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
CLI = ROOT / "cli.py"
WRAPPER = REPO_ROOT / "local-llm.sh"
FIXTURES = Path(__file__).with_name("fixtures")


class CliTests(unittest.TestCase):
    def run_cli(
        self, *args: str, env: dict[str, str] | None = None, timeout: int = 10
    ) -> subprocess.CompletedProcess[str]:
        merged = dict(os.environ)
        if env is not None:
            merged.update(env)
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=merged,
            timeout=timeout,
            check=False,
        )

    def write_fixture_catalog(self, directory: Path, *, create_artifact: bool) -> Path:
        executable = directory / "llama-server"
        executable.write_text(
            f"#!{sys.executable}\n{(FIXTURES / 'llama_server.py').read_text(encoding='utf-8')}",
            encoding="utf-8",
        )
        executable.chmod(0o700)
        artifact = directory / "Ripple-65B-Preview-Q4_K_M.gguf"
        if create_artifact:
            artifact.write_text("fixture weights", encoding="utf-8")
        catalog_file = directory / "models.yaml"
        catalog_file.write_text(
            f"""
port: 0
librechatPort: 3080
models:
  ripple-fast:
    backend: llama.cpp
    size_gb: "38.80 GB"
    executable: "{executable}"
    artifact: "{artifact}"
    contextSize: 2048
    opt_in_only: false
    description: "Ripple 65B fixture baseline."
    how_it_works: "Runs an owned single-slot llama-server process on loopback."
    prepare: |-
      Download the fixture file:
      hf download AtomicChat/Ripple-65B-Preview-GGUF Ripple-65B-Preview-Q4_K_M.gguf --local-dir "{directory}"
""",
            encoding="utf-8",
        )
        return catalog_file

    def test_list_shows_configured_models_and_how_they_work(self) -> None:
        result = self.run_cli("list", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        names = {item["name"] for item in payload["models"]}
        self.assertIn("ripple-fast", names)
        self.assertIn("glm-5.3-flash-gguf", names)
        self.assertIn("qwen3-coder-next", names)
        self.assertIn("gemma-3-1b", names)

        text_result = self.run_cli("list")
        self.assertEqual(text_result.returncode, 0, text_result.stderr)
        self.assertIn("ripple-fast", text_result.stdout)
        self.assertIn("llama.cpp", text_result.stdout)
        self.assertIn("How it works:", text_result.stdout)

    def test_info_prints_preparation_instructions_for_a_model(self) -> None:
        result = self.run_cli("info", "ripple-fast")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ripple-fast", result.stdout)
        self.assertIn("AtomicChat/Ripple-65B-Preview-GGUF", result.stdout)
        self.assertIn("How to download and prepare", result.stdout)

    def test_start_prints_prepare_instructions_when_artifact_is_missing(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        catalog_file = self.write_fixture_catalog(directory, create_artifact=False)
        result = self.run_cli("start", "ripple-fast", "--config", str(catalog_file))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not ready to start", result.stderr)
        self.assertIn("hf download AtomicChat/Ripple-65B-Preview-GGUF", result.stderr)
        self.assertFalse((directory / "Ripple-65B-Preview-Q4_K_M.events").exists())

    def test_start_rejects_unknown_model_without_fallback(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        catalog_file = self.write_fixture_catalog(directory, create_artifact=True)
        result = self.run_cli("start", "does-not-exist", "--config", str(catalog_file))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unknown model", result.stderr)

    def test_start_launches_preloads_serves_and_stops_cleanly(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        catalog_file = self.write_fixture_catalog(directory, create_artifact=True)
        proc = self.enterContext(
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    str(CLI),
                    "start",
                    "ripple-fast",
                    "--config",
                    str(catalog_file),
                ],
                env=os.environ | {"LOCAL_LLM_STATE_DIR": str(directory / "state")},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        try:
            assert proc.stdout is not None
            self.assertTrue(
                select.select([proc.stdout], [], [], 8)[0],
                "CLI did not announce ready endpoints",
            )
            line = proc.stdout.readline()
            if not line:
                self.fail(f"CLI exited early: {proc.communicate(timeout=5)[1]}")
            info = json.loads(line)
            self.assertEqual(info["model"], "local-llm")
            self.assertEqual(info["profile"], "ripple-fast")
            self.assertIsNone(info["librechat"])
            parsed = urlsplit(info["api"])

            conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
            try:
                conn.request("GET", "/v1/models")
                with conn.getresponse() as models_resp:
                    self.assertEqual(models_resp.status, 200)
                    model_ids = [m["id"] for m in json.load(models_resp)["data"]]
                self.assertEqual(model_ids, ["local-llm"])

                conn.request(
                    "POST",
                    "/v1/chat/completions",
                    json.dumps(
                        {
                            "model": "local-llm",
                            "messages": [{"role": "user", "content": "Hello"}],
                        }
                    ),
                    {"Content-Type": "application/json"},
                )
                with conn.getresponse() as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.load(resp)
                self.assertEqual(body["model"], "local-llm")
                self.assertEqual(
                    body["choices"][0]["message"]["content"],
                    "Ripple-65B-Preview-Q4_K_M.gguf:2048",
                )

                # Internal catalog profile name is hidden from clients.
                conn.request(
                    "POST",
                    "/v1/chat/completions",
                    json.dumps(
                        {
                            "model": "ripple-fast",
                            "messages": [{"role": "user", "content": "Hello"}],
                        }
                    ),
                    {"Content-Type": "application/json"},
                )
                with conn.getresponse() as hidden_resp:
                    self.assertEqual(hidden_resp.status, 404)
                    hidden_resp.read()
            finally:
                conn.close()
        finally:
            if proc.poll() is None:
                proc.terminate()
            _, stderr = proc.communicate(timeout=8)
            self.assertEqual(proc.returncode, 0, stderr)

    def test_librechat_render_writes_runtime_bundle(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        out_dir = directory / "librechat-out"
        result = self.run_cli(
            "librechat",
            "render",
            "--out-dir",
            str(out_dir),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(Path(payload["librechatYaml"]).is_file())
        self.assertTrue(Path(payload["composeYaml"]).is_file())
        self.assertTrue(Path(payload["envFile"]).is_file())
        lc_yaml = Path(payload["librechatYaml"]).read_text(encoding="utf-8")
        self.assertIn("local-llm", lc_yaml)
        self.assertNotIn("ripple-fast", lc_yaml)

    def test_bash_wrapper_executes_directly_and_through_symlink(self) -> None:
        self.assertTrue(WRAPPER.is_file(), f"Expected wrapper script at {WRAPPER}")
        self.assertTrue(os.access(WRAPPER, os.X_OK), "local-llm.sh must be executable")
        direct = subprocess.run(
            [str(WRAPPER), "list", "--json"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(direct.returncode, 0, direct.stderr)
        names = {item["name"] for item in json.loads(direct.stdout)["models"]}
        self.assertIn("ripple-fast", names)

        # Also works when symlinked into a directory like ~/.local/bin/local-llm.
        link_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        symlink = link_dir / "local-llm"
        symlink.symlink_to(WRAPPER)
        via_link = subprocess.run(
            [str(symlink), "info", "ripple-fast"],
            cwd=link_dir,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(via_link.returncode, 0, via_link.stderr)
        self.assertIn("AtomicChat/Ripple-65B-Preview-GGUF", via_link.stdout)

    def test_bash_wrapper_bootstraps_podman_machine_on_darwin_with_librechat(
        self,
    ) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        log_file = tmp / "podman.log"
        state_file = tmp / "podman.state"
        fake_podman = bin_dir / "podman"
        fake_podman.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "$*" >> "{log_file}"\n'
            f'state="$(cat "{state_file}" 2>/dev/null || true)"\n'
            'case "$1" in\n'
            '  info) [[ "$state" == "running" ]] ;;\n'
            "  machine)\n"
            '    case "$2" in\n'
            "      list)\n"
            '        if [[ "$state" == "stopped" || "$state" == "running" ]]; then\n'
            '          echo "podman-machine-default*"\n'
            '        elif [[ "$state" == "custom-stopped" ]]; then\n'
            '          echo "my-custom-vm"\n'
            "        fi\n"
            "        ;;\n"
            '      init) echo "init-msg"; printf "stopped" > "'
            + str(state_file)
            + '" ;;\n'
            '      start) echo "start-msg"; printf "running" > "'
            + str(state_file)
            + '" ;;\n'
            "    esac\n"
            "    ;;\n"
            "esac\n",
            encoding="utf-8",
        )
        fake_podman.chmod(0o755)

        env = os.environ | {
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
            "LOCAL_LLM_PLATFORM": "Darwin",
            "LOCAL_LLM_PYTHON": sys.executable,
        }

        # 1. API-only start must NOT invoke podman.
        subprocess.run(
            [str(WRAPPER), "start", "no-such-model"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertFalse(log_file.exists())

        # 2. First-time --with-librechat runs init then start, keeping stdout clean.
        first = subprocess.run(
            [str(WRAPPER), "start", "--with-librechat", "no-such-model"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(first.stdout, "")
        self.assertIn("init-msg", first.stderr)
        self.assertIn("start-msg", first.stderr)
        calls = log_file.read_text(encoding="utf-8").splitlines()
        self.assertIn("machine init", calls)
        self.assertIn("machine start", calls)

        # 3. Existing stopped default machine skips init and starts explicitly by name.
        log_file.unlink()
        state_file.write_text("stopped", encoding="utf-8")
        subprocess.run(
            [str(WRAPPER), "start", "no-such-model", "--with-librechat"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        calls = log_file.read_text(encoding="utf-8").splitlines()
        self.assertNotIn("machine init", calls)
        self.assertIn("machine start podman-machine-default", calls)

        # 3b. Existing stopped custom-named machine starts that exact machine.
        log_file.unlink()
        state_file.write_text("custom-stopped", encoding="utf-8")
        subprocess.run(
            [str(WRAPPER), "start", "no-such-model", "--with-librechat"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        calls = log_file.read_text(encoding="utf-8").splitlines()
        self.assertNotIn("machine init", calls)
        self.assertIn("machine start my-custom-vm", calls)

        # 4. Already running machine skips both init and start.
        log_file.unlink()
        state_file.write_text("running", encoding="utf-8")
        subprocess.run(
            [str(WRAPPER), "start", "no-such-model", "--with-librechat"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        calls = log_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls, ["info"])

    def test_list_supports_colors_and_filters(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg = self.write_fixture_catalog(directory, create_artifact=True)
        # Add a second missing model and a speculative model to test filtering + colors.
        cfg.write_text(
            cfg.read_text(encoding="utf-8")
            + f"""
  second-missing:
    backend: llama.cpp
    size_gb: "12 GB"
    vram_gb: 15.0
    executable: "{directory / "llama-server"}"
    artifact: "{directory / "missing.gguf"}"
    contextSize: 4096
    description: "Unprepared secondary model."
    how_it_works: "llama.cpp"
    prepare: "Download it"
  spec-model:
    backend: llama.cpp
    size_gb: "20 GB"
    vram_gb: 60.0
    executable: "{directory / "llama-server"}"
    artifact: "{directory / "Ripple-65B-Preview-Q4_K_M.gguf"}"
    contextSize: 4096
    speculative:
      specType: ngram-mod
      draftVramGb: 0
      secondaryModel: "Prompt n-gram"
    description: "Speculative coding model."
    how_it_works: "llama.cpp ngram"
    prepare: "Download it"
""",
            encoding="utf-8",
        )

        # --color always emits ANSI codes; --color never omits them.
        colored = self.run_cli("list", "--config", str(cfg), "--color", "always")
        self.assertEqual(colored.returncode, 0, colored.stderr)
        self.assertIn("\x1b[", colored.stdout)
        self.assertIn("READY", colored.stdout)
        self.assertIn("NOT DOWNLOADED", colored.stdout)

        plain = self.run_cli("list", "--config", str(cfg), "--color", "never")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertNotIn("\x1b[", plain.stdout)

        # Filter by status=missing
        only_missing = self.run_cli(
            "list", "--config", str(cfg), "--status", "missing", "--json"
        )
        self.assertEqual(only_missing.returncode, 0, only_missing.stderr)
        self.assertEqual(
            [m["name"] for m in json.loads(only_missing.stdout)["models"]],
            ["second-missing"],
        )

        # Filter by --filter text and --speculative and --max-vram
        spec_only = self.run_cli(
            "list", "--config", str(cfg), "--speculative", "--json"
        )
        self.assertEqual(
            [m["name"] for m in json.loads(spec_only.stdout)["models"]],
            ["spec-model"],
        )

        by_text = self.run_cli(
            "list", "--config", str(cfg), "--filter", "secondary", "--json"
        )
        self.assertEqual(
            [m["name"] for m in json.loads(by_text.stdout)["models"]],
            ["second-missing"],
        )

        by_vram = self.run_cli(
            "list", "--config", str(cfg), "--max-vram", "20", "--json"
        )
        names = {m["name"] for m in json.loads(by_vram.stdout)["models"]}
        self.assertIn("second-missing", names)
        self.assertNotIn("spec-model", names)

    def test_start_without_model_prompts_installed_models_and_remembers_last_choice(
        self,
    ) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state_dir = directory / "state"
        cfg = self.write_fixture_catalog(directory, create_artifact=True)
        second = directory / "Second.gguf"
        second.write_text("second fixture", encoding="utf-8")
        cfg.write_text(
            cfg.read_text(encoding="utf-8")
            + f"""
  second-ready:
    backend: llama.cpp
    size_gb: "10 GB"
    vram_gb: 12.0
    executable: "{directory / "llama-server"}"
    artifact: "{second}"
    contextSize: 2048
    description: "Second installed model."
    how_it_works: "llama.cpp"
    prepare: "Download it"
  not-installed:
    backend: llama.cpp
    size_gb: "10 GB"
    vram_gb: 12.0
    executable: "{directory / "llama-server"}"
    artifact: "{directory / "absent.gguf"}"
    contextSize: 2048
    description: "Missing model."
    how_it_works: "llama.cpp"
    prepare: "Download it"
""",
            encoding="utf-8",
        )
        env = os.environ | {"LOCAL_LLM_STATE_DIR": str(state_dir)}

        def start_with_input(user_input: str) -> tuple[dict[str, object], str]:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    str(CLI),
                    "start",
                    "--config",
                    str(cfg),
                    "--no-preload",
                ],
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(user_input)
                proc.stdin.flush()
                self.assertTrue(
                    select.select([proc.stdout], [], [], 8)[0],
                    "CLI did not announce ready endpoints",
                )
                line = proc.stdout.readline()
                if not line:
                    self.fail(f"CLI exited early: {proc.communicate(timeout=5)[1]}")
                return json.loads(line), ""
            finally:
                if proc.poll() is None:
                    proc.terminate()
                _, stderr = proc.communicate(timeout=8)
                self.assertEqual(proc.returncode, 0, stderr)
                last_stderr.append(stderr)

        last_stderr: list[str] = []
        # 1. Pick #2 (second-ready) from the installed list; missing model must not appear.
        info1, _ = start_with_input("2\n")
        self.assertEqual(info1["profile"], "second-ready")
        self.assertEqual(info1["model"], "local-llm")
        self.assertIn("ripple-fast", last_stderr[-1])
        self.assertIn("second-ready", last_stderr[-1])
        self.assertNotIn("not-installed", last_stderr[-1])
        self.assertEqual(
            (state_dir / "last-model").read_text(encoding="utf-8").strip(),
            "second-ready",
        )

        # 2. Next run: pressing Enter picks remembered default (second-ready).
        info2, _ = start_with_input("\n")
        self.assertEqual(info2["profile"], "second-ready")
        self.assertIn("Enter for second-ready", last_stderr[-1])

        # 3. Catalog with zero installed models fails cleanly with guidance.
        empty_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        empty_cfg = self.write_fixture_catalog(empty_dir, create_artifact=False)
        res = self.run_cli(
            "start",
            "--config",
            str(empty_cfg),
            env={"LOCAL_LLM_STATE_DIR": str(state_dir)},
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("No models are installed locally", res.stderr)

    def test_download_command_dry_run_and_executes_hf_download(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg = self.write_fixture_catalog(directory, create_artifact=False)
        bin_dir = directory / "bin"
        bin_dir.mkdir()
        log_file = directory / "hf.log"
        fake_hf = bin_dir / "hf"
        fake_hf.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "$*" >> "{log_file}"\n'
            f'printf "downloaded" > "{directory / "Ripple-65B-Preview-Q4_K_M.gguf"}"\n',
            encoding="utf-8",
        )
        fake_hf.chmod(0o755)
        env = {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}

        # Dry run prints command without executing hf
        dry = self.run_cli(
            "download", "ripple-fast", "--config", str(cfg), "--dry-run", env=env
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("AtomicChat/Ripple-65B-Preview-GGUF", dry.stdout)
        self.assertFalse(log_file.exists())

        # Real download with --yes runs hf and creates the artifact
        real = self.run_cli(
            "download", "ripple-fast", "--config", str(cfg), "--yes", env=env
        )
        self.assertEqual(real.returncode, 0, real.stderr)
        self.assertTrue(log_file.exists())
        self.assertIn(
            "download AtomicChat/Ripple-65B-Preview-GGUF",
            log_file.read_text(encoding="utf-8"),
        )
        self.assertTrue((directory / "Ripple-65B-Preview-Q4_K_M.gguf").is_file())

    def test_start_downloads_missing_model_and_launches_with_yes(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state_dir = directory / "state"
        cfg = self.write_fixture_catalog(directory, create_artifact=False)
        bin_dir = directory / "bin"
        bin_dir.mkdir()
        log_file = directory / "hf.log"
        fake_hf = bin_dir / "hf"
        fake_hf.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "%s\\n" "$*" >> "{log_file}"\n'
            f'printf "downloaded" > "{directory / "Ripple-65B-Preview-Q4_K_M.gguf"}"\n',
            encoding="utf-8",
        )
        fake_hf.chmod(0o755)
        env = os.environ | {
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
            "LOCAL_LLM_STATE_DIR": str(state_dir),
        }

        # --no-download refuses to download even with --yes absent.
        refused = self.run_cli(
            "start",
            "ripple-fast",
            "--config",
            str(cfg),
            "--no-download",
            env=env,
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("not ready to start", refused.stderr)
        self.assertFalse(log_file.exists())

        # --yes downloads automatically and launches the server.
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                str(CLI),
                "start",
                "ripple-fast",
                "--config",
                str(cfg),
                "--yes",
                "--no-preload",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert proc.stdout is not None
            self.assertTrue(
                select.select([proc.stdout], [], [], 8)[0],
                "CLI did not announce ready endpoints after auto-download",
            )
            line = proc.stdout.readline()
            if not line:
                self.fail(f"CLI exited early: {proc.communicate(timeout=5)[1]}")
            info = json.loads(line)
            self.assertEqual(info["model"], "local-llm")
            self.assertEqual(info["profile"], "ripple-fast")
            self.assertTrue(log_file.exists())
        finally:
            if proc.poll() is None:
                proc.terminate()
            _, stderr = proc.communicate(timeout=8)
            self.assertEqual(proc.returncode, 0, stderr)

    def test_preload_model_cancels_promptly_when_stopped_is_set(self) -> None:
        import socket
        import threading

        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import backend_process
        import cli

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sock_path = directory / "ctl"
        server_sock = self.enterContext(
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        )
        server_sock.bind(str(sock_path))
        server_sock.listen(1)

        accepted = threading.Event()
        release = threading.Event()

        def hold_connection() -> None:
            conn, _ = server_sock.accept()
            with conn:
                accepted.set()
                release.wait(5)

        thread = threading.Thread(target=hold_connection, daemon=True)
        thread.start()
        stopped = threading.Event()

        def trigger_stop() -> None:
            accepted.wait(2)
            stopped.set()

        stopper = threading.Thread(target=trigger_stop, daemon=True)
        stopper.start()
        try:
            with self.assertRaises(backend_process.Cancelled):
                cli._preload_model(str(sock_path), "local-llm", stopped)
        finally:
            release.set()
            thread.join(timeout=2)
            stopper.join(timeout=2)

    def test_start_with_custom_bridge_host_allows_that_host_header(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        catalog_file = self.write_fixture_catalog(directory, create_artifact=True)
        bin_dir = directory / "bin"
        bin_dir.mkdir()
        fake_podman = bin_dir / "podman"
        fake_podman.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        fake_podman.chmod(0o755)
        env = os.environ | {
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
            "LOCAL_LLM_STATE_DIR": str(directory / "state"),
        }
        proc = self.enterContext(
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    str(CLI),
                    "start",
                    "ripple-fast",
                    "--config",
                    str(catalog_file),
                    "--with-librechat",
                    "--bridge-host",
                    "custom.internal",
                    "--state-dir",
                    str(directory / "lc"),
                    "--no-preload",
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        try:
            assert proc.stdout is not None
            self.assertTrue(
                select.select([proc.stdout], [], [], 8)[0],
                "CLI did not announce ready endpoints",
            )
            line = proc.stdout.readline()
            if not line:
                self.fail(f"CLI exited early: {proc.communicate(timeout=5)[1]}")
            info = json.loads(line)
            parsed = urlsplit(info["api"])
            conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
            try:
                conn.request(
                    "GET",
                    "/v1/models",
                    headers={"Host": f"custom.internal:{parsed.port}"},
                )
                with conn.getresponse() as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(
                        [m["id"] for m in json.load(resp)["data"]], ["local-llm"]
                    )
            finally:
                conn.close()
        finally:
            if proc.poll() is None:
                proc.terminate()
            _, stderr = proc.communicate(timeout=8)
            self.assertEqual(proc.returncode, 0, stderr)

    def test_download_picker_confirmation_cancel_and_unknown_model_exit_codes(
        self,
    ) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg = self.write_fixture_catalog(directory, create_artifact=False)
        bin_dir = directory / "bin"
        bin_dir.mkdir()
        fake_hf = bin_dir / "hf"
        fake_hf.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        fake_hf.chmod(0o755)
        env = os.environ | {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}

        # Unknown or explicitly empty model returns exit code 2 without opening a picker.
        for argv in (
            ("info", "no-such-model", "--config", str(cfg)),
            ("download", "no-such-model", "--config", str(cfg)),
            ("download", "", "--config", str(cfg)),
            ("start", "no-such-model", "--config", str(cfg)),
            ("start", "", "--config", str(cfg)),
            (
                "librechat",
                "render",
                "--config",
                str(cfg),
                "--all-models",
                "--model",
                "no-such-model",
                "--out-dir",
                str(directory / "lc"),
            ),
        ):
            res = self.run_cli(*argv)
            self.assertEqual(
                res.returncode, 2, f"Expected exit 2 for {argv}: {res.stderr}"
            )
            self.assertIn("Unknown model", res.stderr)

        # Interactive download picker selects #1 then cancels on "n".
        proc = subprocess.run(
            [sys.executable, "-B", str(CLI), "download", "--config", str(cfg)],
            input="1\nn\n",
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Available models to download:", proc.stderr)
        self.assertIn("Download cancelled.", proc.stderr)

    def test_key_command_creates_persists_and_rotates_private_api_key(self) -> None:
        import stat

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state_dir = directory / "state"
        env = {"LOCAL_LLM_STATE_DIR": str(state_dir)}

        first = self.run_cli("key", env=env)
        self.assertEqual(first.returncode, 0, first.stderr)
        key1 = first.stdout.strip()
        self.assertTrue(key1.startswith("sk-local-"))
        key_file = state_dir / "api-key"
        self.assertTrue(key_file.is_file())
        self.assertEqual(stat.S_IMODE(os.stat(key_file).st_mode) & 0o077, 0)

        second = self.run_cli("key", env=env)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout.strip(), key1)

        rotated = self.run_cli("key", "--rotate", env=env)
        self.assertEqual(rotated.returncode, 0, rotated.stderr)
        key2 = rotated.stdout.strip()
        self.assertTrue(key2.startswith("sk-local-"))
        self.assertNotEqual(key2, key1)
        self.assertEqual(key_file.read_text(encoding="utf-8").strip(), key2)

    def test_start_public_with_tls_serves_authenticated_https_and_prints_key_on_stderr(
        self,
    ) -> None:
        import ssl

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        state_dir = directory / "state"
        cfg = self.write_fixture_catalog(directory, create_artifact=True)
        env = os.environ | {"LOCAL_LLM_STATE_DIR": str(state_dir)}
        proc = self.enterContext(
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    str(CLI),
                    "start",
                    "ripple-fast",
                    "--config",
                    str(cfg),
                    "--public",
                    "--tls",
                    "--tls-host",
                    "100.64.0.5",
                    "--no-preload",
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
        try:
            assert proc.stdout is not None
            self.assertTrue(
                select.select([proc.stdout], [], [], 8)[0],
                "CLI did not announce ready endpoints",
            )
            line = proc.stdout.readline()
            if not line:
                self.fail(f"CLI exited early: {proc.communicate(timeout=5)[1]}")
            info = json.loads(line)
            self.assertTrue(info["authRequired"])
            self.assertTrue(info["tls"])
            api_key_file = Path(info["apiKeyFile"])
            tls_cert = Path(info["tlsCert"])
            self.assertTrue(api_key_file.is_file())
            self.assertTrue(tls_cert.is_file())
            api_key = api_key_file.read_text(encoding="utf-8").strip()
            # Keep raw API key out of stdout JSON.
            self.assertNotIn(api_key, line)

            parsed = urlsplit(info["api"])
            self.assertEqual(parsed.scheme, "https")
            ctx = ssl.create_default_context(cafile=str(tls_cert))

            conn = http.client.HTTPSConnection(
                "127.0.0.1", parsed.port, context=ctx, timeout=5
            )
            try:
                conn.request("GET", "/v1/models")
                with conn.getresponse() as unauth:
                    self.assertEqual(unauth.status, 401)
                    unauth.read()
            finally:
                conn.close()

            conn = http.client.HTTPSConnection(
                "127.0.0.1", parsed.port, context=ctx, timeout=5
            )
            try:
                conn.request(
                    "GET",
                    "/v1/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                with conn.getresponse() as auth_resp:
                    self.assertEqual(auth_resp.status, 200)
                    self.assertEqual(
                        [m["id"] for m in json.load(auth_resp)["data"]], ["local-llm"]
                    )
            finally:
                conn.close()
        finally:
            if proc.poll() is None:
                proc.terminate()
            _, stderr = proc.communicate(timeout=8)
            self.assertEqual(proc.returncode, 0, stderr)
        self.assertIn(api_key, stderr)
        self.assertIn("NODE_EXTRA_CA_CERTS=", stderr)


if __name__ == "__main__":
    unittest.main()
