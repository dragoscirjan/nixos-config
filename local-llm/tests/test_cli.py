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
CLI = ROOT / "cli.py"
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
            self.assertEqual(info["model"], "ripple-fast")
            self.assertIsNone(info["librechat"])
            parsed = urlsplit(info["api"])

            conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
            try:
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
                with conn.getresponse() as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.load(resp)
                self.assertEqual(body["model"], "ripple-fast")
                self.assertEqual(
                    body["choices"][0]["message"]["content"],
                    "Ripple-65B-Preview-Q4_K_M.gguf:2048",
                )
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
            "--model",
            "ripple-fast",
            "--out-dir",
            str(out_dir),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(Path(payload["librechatYaml"]).is_file())
        self.assertTrue(Path(payload["composeYaml"]).is_file())
        self.assertTrue(Path(payload["envFile"]).is_file())
        self.assertIn(
            "ripple-fast", Path(payload["librechatYaml"]).read_text(encoding="utf-8")
        )


if __name__ == "__main__":
    unittest.main()
