from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class LibreChatGeneratorTests(unittest.TestCase):
    def test_renders_valid_librechat_yaml_with_selected_model_first_and_single_slot_guards(
        self,
    ) -> None:
        import librechat
        import yaml_io

        rendered = librechat.render_librechat_yaml(
            ["ripple-fast", "glm-5.3-flash-gguf", "gemma-3-1b"],
            base_url="http://host.docker.internal:8080/v1",
            selected_model="gemma-3-1b",
        )
        parsed = yaml_io.loads(rendered)
        custom = parsed["endpoints"]["custom"]
        self.assertEqual(len(custom), 1)
        endpoint = custom[0]
        self.assertEqual(endpoint["name"], "Local LLM")
        self.assertEqual(endpoint["baseURL"], "http://host.docker.internal:8080/v1")
        self.assertEqual(endpoint["apiKey"], "${LOCAL_LLM_API_KEY}")
        # Selected model comes first so LibreChat defaults straight to it.
        self.assertEqual(
            endpoint["models"]["default"],
            ["gemma-3-1b", "ripple-fast", "glm-5.3-flash-gguf"],
        )
        self.assertIs(endpoint["models"]["fetch"], True)
        # Single-slot local server protection: disable background title/summary calls.
        self.assertIs(endpoint["titleConvo"], False)
        self.assertIs(endpoint["summarize"], False)

    def test_renders_loopback_bound_compose_yaml_without_hardcoded_secrets(
        self,
    ) -> None:
        import librechat
        import yaml_io

        rendered = librechat.render_compose_yaml(
            librechat_port=3080,
            librechat_yaml_path=Path("/tmp/state/librechat.yaml"),
            env_file_path=Path("/tmp/state/.env"),
        )
        parsed = yaml_io.loads(rendered)
        api = parsed["services"]["librechat"]
        self.assertEqual(api["ports"], ["127.0.0.1:3080:3080"])
        self.assertIn("host.containers.internal:host-gateway", api["extra_hosts"])
        self.assertIn("host.docker.internal:host-gateway", api["extra_hosts"])
        self.assertIn("mongodb", parsed["services"])
        self.assertNotIn("JWT_SECRET", rendered)
        self.assertNotIn("CREDS_KEY", rendered)

    def test_prepare_state_dir_writes_private_env_and_preserves_existing_secrets(
        self,
    ) -> None:
        import librechat

        state_dir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "librechat"
        first = librechat.prepare_runtime_files(
            state_dir=state_dir,
            models=["ripple-fast"],
            api_port=8080,
            librechat_port=3080,
            selected_model="ripple-fast",
        )
        self.assertTrue(first.librechat_yaml.is_file())
        self.assertTrue(first.compose_yaml.is_file())
        self.assertTrue(first.env_file.is_file())
        mode = stat.S_IMODE(os.stat(first.env_file).st_mode)
        self.assertEqual(mode & 0o077, 0)
        first_env = first.env_file.read_text(encoding="utf-8")
        self.assertIn("ENDPOINTS=custom", first_env)
        self.assertIn("CREDS_KEY=", first_env)
        self.assertIn("CREDS_IV=", first_env)
        self.assertIn("JWT_SECRET=", first_env)
        self.assertIn("JWT_REFRESH_SECRET=", first_env)

        # Re-running updates YAML/compose while keeping persisted encryption/JWT secrets intact.
        second = librechat.prepare_runtime_files(
            state_dir=state_dir,
            models=["ripple-fast", "gemma-3-1b"],
            api_port=8081,
            librechat_port=3081,
            selected_model="gemma-3-1b",
        )
        self.assertEqual(second.env_file.read_text(encoding="utf-8"), first_env)
        self.assertIn("8081", second.librechat_yaml.read_text(encoding="utf-8"))
        self.assertIn(
            "127.0.0.1:3081:3080", second.compose_yaml.read_text(encoding="utf-8")
        )

    def test_detect_compose_command_prefers_podman_over_docker(self) -> None:
        import librechat

        self.assertEqual(
            librechat.detect_compose_command(
                which=lambda name: (
                    f"/usr/bin/{name}" if name in {"docker", "podman"} else None
                ),
                probe=lambda cmd: cmd[-1] == "version",
            ),
            ["/usr/bin/podman", "compose"],
        )
        self.assertEqual(
            librechat.detect_compose_command(
                which=lambda name: (
                    f"/usr/bin/{name}" if name in {"docker", "podman-compose"} else None
                ),
                probe=lambda cmd: cmd[-1] in {"version", "--version"},
            ),
            ["/usr/bin/podman-compose"],
        )
        self.assertEqual(
            librechat.detect_compose_command(
                which=lambda name: "/usr/bin/docker" if name == "docker" else None,
                probe=lambda cmd: cmd == ["/usr/bin/docker", "compose", "version"],
            ),
            ["/usr/bin/docker", "compose"],
        )
        self.assertEqual(
            librechat.default_bridge_host(["/usr/bin/podman", "compose"]),
            "host.containers.internal",
        )
        self.assertEqual(
            librechat.default_bridge_host(["/usr/bin/podman-compose"]),
            "host.containers.internal",
        )
        self.assertEqual(
            librechat.default_bridge_host(["/usr/bin/docker", "compose"]),
            "host.docker.internal",
        )
        self.assertIsNone(
            librechat.detect_compose_command(
                which=lambda _: None, probe=lambda _: False
            )
        )

    def test_check_compose_ready_reports_stopped_podman_machine_clearly(self) -> None:
        import librechat

        ok, msg = librechat.check_compose_ready(
            ["/usr/bin/podman-compose"],
            which=lambda name: "/usr/bin/podman" if name == "podman" else None,
            probe=lambda _: False,
        )
        self.assertFalse(ok)
        self.assertIn("podman machine start", msg)

        ok_ready, msg_ready = librechat.check_compose_ready(
            ["/usr/bin/podman", "compose"],
            which=lambda name: "/usr/bin/podman" if name == "podman" else None,
            probe=lambda cmd: cmd == ["/usr/bin/podman", "info"],
        )
        self.assertTrue(ok_ready)
        self.assertEqual(msg_ready, "")

    def test_linux_host_network_mode_keeps_api_and_librechat_loopback_only(
        self,
    ) -> None:
        import librechat
        import yaml_io

        self.assertTrue(librechat.use_host_network("linux"))
        self.assertFalse(librechat.use_host_network("darwin"))

        state_dir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "lc-linux"
        files = librechat.prepare_runtime_files(
            state_dir=state_dir,
            models=["local-llm"],
            api_port=8080,
            librechat_port=3080,
            selected_model="local-llm",
            host_network=True,
        )
        lc = yaml_io.loads(files.librechat_yaml.read_text(encoding="utf-8"))
        self.assertEqual(
            lc["endpoints"]["custom"][0]["baseURL"], "http://127.0.0.1:8080/v1"
        )
        compose = yaml_io.loads(files.compose_yaml.read_text(encoding="utf-8"))
        svc = compose["services"]["librechat"]
        self.assertEqual(svc["network_mode"], "host")
        self.assertNotIn("ports", svc)
        self.assertEqual(svc["environment"]["HOST"], "127.0.0.1")
        self.assertEqual(svc["environment"]["PORT"], "3080")
        self.assertEqual(
            svc["environment"]["MONGO_URI"], "mongodb://127.0.0.1:27018/LibreChat"
        )
        self.assertEqual(
            compose["services"]["mongodb"]["ports"], ["127.0.0.1:27018:27017"]
        )

    def test_resolve_network_handles_linux_darwin_docker_and_custom_bridge_host(
        self,
    ) -> None:
        import librechat

        linux_default = librechat.resolve_network(platform="linux")
        self.assertTrue(linux_default.host_network)
        self.assertEqual(linux_default.bridge_host, "127.0.0.1")
        self.assertEqual(linux_default.allowed_hosts, librechat.CONTAINER_BRIDGE_HOSTS)

        darwin_podman = librechat.resolve_network(
            compose_cmd=["/usr/bin/podman", "compose"], platform="darwin"
        )
        self.assertFalse(darwin_podman.host_network)
        self.assertEqual(darwin_podman.bridge_host, "host.containers.internal")
        self.assertEqual(darwin_podman.allowed_hosts, librechat.CONTAINER_BRIDGE_HOSTS)

        darwin_docker = librechat.resolve_network(
            compose_cmd=["/usr/bin/docker", "compose"], platform="darwin"
        )
        self.assertFalse(darwin_docker.host_network)
        self.assertEqual(darwin_docker.bridge_host, "host.docker.internal")

        explicit_loopback = librechat.resolve_network("127.0.0.1", platform="darwin")
        self.assertTrue(explicit_loopback.host_network)
        self.assertEqual(explicit_loopback.bridge_host, "127.0.0.1")

        custom = librechat.resolve_network("custom.internal", platform="darwin")
        self.assertFalse(custom.host_network)
        self.assertEqual(custom.bridge_host, "custom.internal")
        self.assertIn("custom.internal", custom.allowed_hosts)
        self.assertTrue(
            set(librechat.CONTAINER_BRIDGE_HOSTS).issubset(custom.allowed_hosts)
        )

    def test_prepare_runtime_files_syncs_api_key_and_optional_tls_cert(self) -> None:
        import librechat
        import yaml_io

        state_dir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "lc-auth"
        cert_path = state_dir.parent / "cert.pem"
        cert_path.write_text("DUMMY CERT", encoding="utf-8")

        first = librechat.prepare_runtime_files(
            state_dir=state_dir,
            models=["local-llm"],
            api_port=8080,
            librechat_port=3080,
            selected_model="local-llm",
            api_key="sk-local-first-key",
        )
        first_env = first.env_file.read_text(encoding="utf-8")
        self.assertIn("LOCAL_LLM_API_KEY=sk-local-first-key\n", first_env)
        jwt_line = next(
            line for line in first_env.splitlines() if line.startswith("JWT_SECRET=")
        )

        # Rotating the shared API key updates LOCAL_LLM_API_KEY while preserving JWT_SECRET.
        second = librechat.prepare_runtime_files(
            state_dir=state_dir,
            models=["local-llm"],
            api_port=8080,
            librechat_port=3080,
            selected_model="local-llm",
            api_key="sk-local-rotated-key",
            tls_cert_path=cert_path,
        )
        second_env = second.env_file.read_text(encoding="utf-8")
        self.assertIn("LOCAL_LLM_API_KEY=sk-local-rotated-key\n", second_env)
        self.assertNotIn("sk-local-first-key", second_env)
        self.assertIn(jwt_line, second_env)

        lc_yaml = yaml_io.loads(second.librechat_yaml.read_text(encoding="utf-8"))
        self.assertTrue(
            lc_yaml["endpoints"]["custom"][0]["baseURL"].startswith("https://")
        )
        compose = yaml_io.loads(second.compose_yaml.read_text(encoding="utf-8"))
        svc = compose["services"]["librechat"]
        self.assertIn(f"{cert_path.resolve()}:/app/local-llm-ca.pem:ro", svc["volumes"])
        self.assertEqual(
            svc["environment"]["NODE_EXTRA_CA_CERTS"], "/app/local-llm-ca.pem"
        )


if __name__ == "__main__":
    unittest.main()
