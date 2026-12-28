"""LibreChat configuration and Docker/Podman Compose runtime helpers."""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml_io

LIBRECHAT_SCHEMA_VERSION = "1.3.20"
DEFAULT_LIBRECHAT_IMAGE = "registry.librechat.ai/librechat-ai/librechat:latest"
DEFAULT_MONGO_IMAGE = "mongo:8"
CONTAINER_BRIDGE_HOSTS = ("host.docker.internal", "host.containers.internal")
COMPOSE_PROJECT = "local-llm-librechat"
DEFAULT_LINUX_MONGO_PORT = 27018


def use_host_network(platform: str | None = None) -> bool:
    """Use loopback-only host networking for LibreChat on native Linux containers."""
    return (sys.platform if platform is None else platform).startswith("linux")


@dataclass(frozen=True)
class LibreChatNetwork:
    host_network: bool
    bridge_host: str
    allowed_hosts: tuple[str, ...]


def resolve_network(
    bridge_host: str | None = None,
    *,
    compose_cmd: Sequence[str] | None = None,
    platform: str | None = None,
) -> LibreChatNetwork:
    """Resolve LibreChat host-networking mode, bridge host, and allowed API Host headers."""
    host_net = (
        bridge_host is None and use_host_network(platform)
    ) or bridge_host == "127.0.0.1"
    effective_host = (
        "127.0.0.1" if host_net else (bridge_host or default_bridge_host(compose_cmd))
    )
    allowed = list(CONTAINER_BRIDGE_HOSTS)
    if (
        effective_host not in ("127.0.0.1", "localhost")
        and effective_host not in allowed
    ):
        allowed.append(effective_host)
    return LibreChatNetwork(
        host_network=host_net,
        bridge_host=effective_host,
        allowed_hosts=tuple(allowed),
    )


@dataclass(frozen=True)
class LibreChatFiles:
    state_dir: Path
    librechat_yaml: Path
    compose_yaml: Path
    env_file: Path
    url: str


def render_librechat_yaml(
    models: Sequence[str],
    *,
    base_url: str,
    selected_model: str | None = None,
    api_key: str = "${LOCAL_LLM_API_KEY}",
) -> str:
    """Render librechat.yaml pointing exclusively at the Local LLM server."""
    if not models:
        raise ValueError("LibreChat requires at least one configured model.")
    ordered: list[str] = []
    if selected_model is not None and selected_model in models:
        ordered.append(selected_model)
    for name in models:
        if name not in ordered:
            ordered.append(name)

    config = {
        "version": LIBRECHAT_SCHEMA_VERSION,
        "cache": True,
        "endpoints": {
            "custom": [
                {
                    "name": "Local LLM",
                    "apiKey": api_key,
                    "baseURL": base_url,
                    "models": {
                        "default": ordered,
                        "fetch": True,
                    },
                    # Our Local LLM server runs one model operation at a time.
                    # Disable background title/summary calls so they do not
                    # collide with active replies (503 server_busy).
                    "titleConvo": False,
                    "summarize": False,
                    "modelDisplayLabel": "Local LLM",
                    "dropParams": ["user", "stream_options"],
                }
            ]
        },
    }
    return yaml_io.dumps(config)


def render_compose_yaml(
    *,
    librechat_port: int,
    librechat_yaml_path: Path,
    env_file_path: Path,
    image: str = DEFAULT_LIBRECHAT_IMAGE,
    mongo_image: str = DEFAULT_MONGO_IMAGE,
    host_network: bool = False,
    mongo_host_port: int = DEFAULT_LINUX_MONGO_PORT,
    tls_cert_path: Path | None = None,
) -> str:
    """Render a loopback-only Docker/Podman Compose stack for LibreChat + MongoDB."""
    if not 1 <= librechat_port <= 65535:
        raise ValueError("LibreChat port must be between 1 and 65535.")
    if not 1 <= mongo_host_port <= 65535:
        raise ValueError("MongoDB loopback port must be between 1 and 65535.")
    librechat_volumes = [
        f"{librechat_yaml_path}:/app/librechat.yaml:ro",
        "librechat-images:/app/client/public/images",
        "librechat-uploads:/app/uploads",
        "librechat-logs:/app/api/logs",
    ]
    librechat_env: dict[str, str] = {}
    if tls_cert_path is not None:
        librechat_volumes.append(f"{tls_cert_path.resolve()}:/app/local-llm-ca.pem:ro")
        librechat_env["NODE_EXTRA_CA_CERTS"] = "/app/local-llm-ca.pem"
    librechat_service: dict[str, Any] = {
        "image": image,
        "depends_on": ["mongodb"],
        "env_file": [str(env_file_path)],
        "volumes": librechat_volumes,
        "restart": "unless-stopped",
    }
    mongodb_service: dict[str, Any] = {
        "image": mongo_image,
        "command": ["mongod", "--noauth"],
        "volumes": ["librechat-mongodb:/data/db"],
        "restart": "unless-stopped",
    }
    if host_network:
        # On native Linux, containers on a bridge network cannot reach a host
        # server bound strictly to 127.0.0.1. Host networking keeps both the
        # Local LLM API and LibreChat strictly loopback-bound.
        librechat_service["network_mode"] = "host"
        librechat_env.update(
            {
                "HOST": "127.0.0.1",
                "PORT": str(librechat_port),
                "MONGO_URI": f"mongodb://127.0.0.1:{mongo_host_port}/LibreChat",
            }
        )
        mongodb_service["ports"] = [f"127.0.0.1:{mongo_host_port}:27017"]
    else:
        librechat_service["ports"] = [f"127.0.0.1:{librechat_port}:3080"]
        librechat_service["extra_hosts"] = [
            "host.containers.internal:host-gateway",
            "host.docker.internal:host-gateway",
        ]
    if librechat_env:
        librechat_service["environment"] = librechat_env

    compose = {
        "services": {
            "librechat": librechat_service,
            "mongodb": mongodb_service,
        },
        "volumes": {
            "librechat-images": {},
            "librechat-uploads": {},
            "librechat-logs": {},
            "librechat-mongodb": {},
        },
    }
    return yaml_io.dumps(compose)


def _create_private_env(path: Path) -> None:
    content = "\n".join(
        [
            "# Local LibreChat runtime configuration (private, outside Git).",
            "HOST=0.0.0.0",
            "PORT=3080",
            "MONGO_URI=mongodb://mongodb:27017/LibreChat",
            "CONFIG_PATH=/app/librechat.yaml",
            "ENDPOINTS=custom",
            "SEARCH=false",
            "ALLOW_EMAIL_LOGIN=true",
            "ALLOW_REGISTRATION=true",
            "ALLOW_SOCIAL_LOGIN=false",
            "LOCAL_LLM_API_KEY=local",
            f"CREDS_KEY={secrets.token_hex(32)}",
            f"CREDS_IV={secrets.token_hex(16)}",
            f"JWT_SECRET={secrets.token_hex(32)}",
            f"JWT_REFRESH_SECRET={secrets.token_hex(32)}",
            "",
        ]
    )
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _sync_env_api_key(path: Path, api_key: str) -> None:
    if "\n" in api_key or "\r" in api_key:
        raise ValueError("API key must be a single line.")
    lines = path.read_text(encoding="utf-8").splitlines()
    updated: list[str] = []
    replaced = False
    for line in lines:
        if line.startswith("LOCAL_LLM_API_KEY="):
            updated.append(f"LOCAL_LLM_API_KEY={api_key}")
            replaced = True
        else:
            updated.append(line)
    if not replaced:
        updated.append(f"LOCAL_LLM_API_KEY={api_key}")
    tmp_path = path.with_name(f".env.tmp.{secrets.token_hex(8)}")
    fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(updated) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def prepare_runtime_files(
    *,
    state_dir: Path,
    models: Sequence[str],
    api_port: int,
    librechat_port: int,
    selected_model: str | None = None,
    bridge_host: str = "host.containers.internal",
    host_network: bool = False,
    mongo_host_port: int = DEFAULT_LINUX_MONGO_PORT,
    api_key: str | None = None,
    tls_cert_path: Path | None = None,
) -> LibreChatFiles:
    """Write librechat.yaml, compose.yaml, and persistent private .env into state_dir."""
    state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir, 0o700)
    resolved_dir = state_dir.resolve()
    librechat_yaml = resolved_dir / "librechat.yaml"
    compose_yaml = resolved_dir / "compose.yaml"
    env_file = resolved_dir / ".env"

    if not env_file.exists():
        _create_private_env(env_file)
    if api_key is not None:
        _sync_env_api_key(env_file, api_key)

    effective_host = "127.0.0.1" if host_network else bridge_host
    scheme = "https" if tls_cert_path is not None else "http"
    librechat_yaml.write_text(
        render_librechat_yaml(
            models,
            base_url=f"{scheme}://{effective_host}:{api_port}/v1",
            selected_model=selected_model,
        ),
        encoding="utf-8",
    )
    compose_yaml.write_text(
        render_compose_yaml(
            librechat_port=librechat_port,
            librechat_yaml_path=librechat_yaml,
            env_file_path=env_file,
            host_network=host_network,
            mongo_host_port=mongo_host_port,
            tls_cert_path=tls_cert_path,
        ),
        encoding="utf-8",
    )
    return LibreChatFiles(
        state_dir=resolved_dir,
        librechat_yaml=librechat_yaml,
        compose_yaml=compose_yaml,
        env_file=env_file,
        url=f"http://127.0.0.1:{librechat_port}",
    )


def _probe_command(args: list[str]) -> bool:
    try:
        result = subprocess.run(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def default_bridge_host(compose_cmd: Sequence[str] | None) -> str:
    """Choose the default container-to-host hostname for Podman or Docker."""
    if not compose_cmd:
        return "host.containers.internal"
    binary = Path(compose_cmd[0]).name.lower()
    if binary.startswith("docker"):
        return "host.docker.internal"
    return "host.containers.internal"


_COMPOSE_CANDIDATES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("podman", ("compose",), ("compose", "version")),
    ("podman-compose", (), ("--version",)),
    ("docker", ("compose",), ("compose", "version")),
    ("docker-compose", (), ("version",)),
)


def detect_compose_command(
    *,
    which: Callable[[str], str | None] = shutil.which,
    probe: Callable[[list[str]], bool] = _probe_command,
) -> list[str] | None:
    """Detect an installed Compose CLI, preferring Podman over Docker."""
    for binary, subcommand, probe_args in _COMPOSE_CANDIDATES:
        resolved = which(binary)
        if resolved and probe([resolved, *probe_args]):
            return [resolved, *subcommand]
    return None


def check_compose_ready(
    compose_cmd: Sequence[str],
    *,
    which: Callable[[str], str | None] = shutil.which,
    probe: Callable[[list[str]], bool] = _probe_command,
) -> tuple[bool, str]:
    """Verify the underlying Podman machine or Docker daemon is reachable."""
    binary = Path(compose_cmd[0]).name.lower()
    if binary.startswith("podman"):
        podman_bin = compose_cmd[0] if binary == "podman" else which("podman")
        if podman_bin and probe([podman_bin, "info"]):
            return True, ""
        return (
            False,
            "Podman is installed, but its machine/socket is not running.\n"
            "On macOS, run:\n"
            "  podman machine init   # first time only (requires ./rebuild-darwin.sh for vfkit & gvproxy)\n"
            "  podman machine start",
        )
    docker_bin = compose_cmd[0] if binary == "docker" else which("docker")
    if docker_bin and probe([docker_bin, "info"]):
        return True, ""
    return (
        False,
        "Docker Compose is installed, but the Docker daemon is not running.",
    )


def compose_up(compose_cmd: Sequence[str], files: LibreChatFiles) -> None:
    subprocess.run(
        [
            *compose_cmd,
            "--project-name",
            COMPOSE_PROJECT,
            "-f",
            str(files.compose_yaml),
            "up",
            "-d",
        ],
        check=True,
    )


def compose_down(compose_cmd: Sequence[str], files: LibreChatFiles) -> None:
    subprocess.run(
        [
            *compose_cmd,
            "--project-name",
            COMPOSE_PROJECT,
            "-f",
            str(files.compose_yaml),
            "down",
        ],
        check=False,
    )
