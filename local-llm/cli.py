#!/usr/bin/env python3
"""Unified Local LLM CLI: list models, show prep guides, start serving, and wire LibreChat."""

from __future__ import annotations

import argparse
import json
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import catalog
import librechat
import server
from backend_process import MAX_JSON, UnixClient

ROOT = Path(__file__).resolve().parent
SERVER_ENTRY = ROOT / "server.py"


def _default_state_dir() -> Path:
    return Path.home() / ".local" / "state" / "local-llm" / "librechat"


def _read_ready_line(
    process: subprocess.Popen[str], stopped: threading.Event, timeout: float = 15.0
) -> dict[str, Any]:
    if process.stdout is None:
        raise RuntimeError("Local LLM server stdout pipe is unavailable.")
    deadline = time.monotonic() + timeout
    while not stopped.is_set() and time.monotonic() < deadline:
        if select.select([process.stdout], [], [], 0.1)[0]:
            line = process.stdout.readline()
            if not line:
                break
            return json.loads(line)
        if process.poll() is not None:
            break
    stderr = ""
    if process.stderr is not None and process.poll() is not None:
        stderr = process.stderr.read().strip()
    detail = f": {stderr}" if stderr else ""
    raise RuntimeError(f"Local LLM server exited before publishing its address{detail}")


def _preload_model(control_socket: str, model: str) -> int | None:
    connection = UnixClient(control_socket, timeout=190)
    try:
        connection.request(
            "POST",
            "/start",
            json.dumps({"model": model}),
            {"Content-Type": "application/json"},
        )
        with connection.getresponse() as response:
            data = json.loads(response.read(MAX_JSON))
            if response.status != 200:
                message = data.get("error", {}).get("message", "Model failed to start.")
                raise RuntimeError(str(message))
            pid = data.get("pid")
            return pid if isinstance(pid, int) else None
    finally:
        connection.close()


def _cmd_list(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    records: list[dict[str, Any]] = []
    for name, entry in cat.models.items():
        status = catalog.check_model_ready(entry, probe_lm_studio=args.probe_lm_studio)
        records.append(
            {
                "name": name,
                "backend": entry.backend,
                "size_gb": entry.size_gb,
                "vram_gb": entry.total_vram_gb if entry.vram_gb is not None else None,
                "maxVramGb": cat.max_vram_gb,
                "contextSize": entry.context_size,
                "opt_in_only": entry.opt_in_only,
                "speculative": (
                    {
                        "specType": entry.speculative.spec_type,
                        "secondaryModel": entry.speculative.secondary_model,
                        "draftVramGb": entry.speculative.draft_vram_gb,
                        "draftMaxTokens": entry.speculative.draft_max_tokens,
                    }
                    if entry.speculative
                    else None
                ),
                "ready": status.ready,
                "probed": status.probed,
                "missing": list(status.missing),
                "description": entry.description,
                "how_it_works": entry.how_it_works,
                "prepare": catalog.expand_template(entry.prepare),
            }
        )
    if args.json:
        print(
            json.dumps(
                {
                    "config": str(args.config),
                    "port": cat.port,
                    "librechatPort": cat.librechat_port,
                    "maxVramGb": cat.max_vram_gb,
                    "models": records,
                },
                indent=2,
            )
        )
        return 0

    print(
        f"Configured Local LLM models ({args.config}, VRAM budget: {cat.max_vram_gb:g} GB):\n"
    )
    for item in records:
        if not item["probed"]:
            state = "ATTACHED (unprobed)"
        elif item["ready"]:
            state = "READY"
        else:
            state = "MISSING"
        flags = " [opt-in]" if item["opt_in_only"] else ""
        if item["speculative"]:
            flags += f" [speculative:{item['speculative']['specType']}]"
        size = f"  size={item['size_gb']}" if item["size_gb"] else ""
        vram = (
            f"  vram~{item['vram_gb']:g}/{cat.max_vram_gb:g}GB"
            if item["vram_gb"] is not None
            else ""
        )
        ctx = f"  ctx={item['contextSize']}" if item["contextSize"] else ""
        print(
            f"- {item['name']} [{state}]{flags}  backend={item['backend']}{size}{vram}{ctx}"
        )
        print(f"  Description:  {item['description']}")
        if item["speculative"] and item["speculative"]["secondaryModel"]:
            print(f"  Draft model:  {item['speculative']['secondaryModel']}")
        print(f"  How it works: {item['how_it_works']}")
        if not item["ready"]:
            if args.prepare:
                print("  How to download and prepare:")
                for line in item["prepare"].splitlines():
                    print(f"    {line}" if line else "")
            else:
                print(
                    f"  Prepare:      run `local-llm info {item['name']}` for download & setup steps."
                )
        print()
    return 0


def _cmd_info(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    if args.model not in cat.models:
        available = ", ".join(cat.models)
        print(
            f"Unknown model '{args.model}'. Available models: {available}",
            file=sys.stderr,
        )
        return 2
    entry = cat.models[args.model]
    status = catalog.check_model_ready(entry, probe_lm_studio=True)
    expanded_prepare = catalog.expand_template(entry.prepare)
    if args.json:
        print(
            json.dumps(
                {
                    "name": entry.name,
                    "backend": entry.backend,
                    "size_gb": entry.size_gb,
                    "contextSize": entry.context_size,
                    "opt_in_only": entry.opt_in_only,
                    "ready": status.ready,
                    "resolvedExecutable": status.resolved_executable,
                    "resolvedPath": str(status.resolved_path)
                    if status.resolved_path
                    else None,
                    "missing": list(status.missing),
                    "description": entry.description,
                    "how_it_works": entry.how_it_works,
                    "prepare": expanded_prepare,
                },
                indent=2,
            )
        )
        return 0

    state = "READY" if status.ready else "MISSING"
    print(f"Model:        {entry.name} [{state}]")
    print(f"Backend:      {entry.backend}")
    if entry.size_gb:
        print(f"Size:         {entry.size_gb}")
    if entry.vram_gb is not None:
        print(
            f"Est. VRAM:    {entry.total_vram_gb:g} GB / {cat.max_vram_gb:g} GB budget"
        )
    if entry.speculative:
        print(f"Speculative:  {entry.speculative.spec_type}")
        if entry.speculative.secondary_model:
            print(f"Draft model:  {entry.speculative.secondary_model}")
        if entry.speculative.draft_artifact:
            print(
                f"Draft path:   {catalog.expand_template(entry.speculative.draft_artifact)}"
            )
        if entry.speculative.draft_max_tokens is not None:
            print(f"Draft tokens: {entry.speculative.draft_max_tokens}")
    if entry.context_size is not None:
        print(f"Context size: {entry.context_size}")
    if entry.opt_in_only:
        print("Policy:       Explicit opt-in only (never used as automatic fallback)")
    if status.resolved_executable:
        print(f"Executable:   {status.resolved_executable}")
    if status.resolved_path:
        print(f"Local path:   {status.resolved_path}")
    print(f"\nDescription:\n  {entry.description}")
    print(f"\nHow it works:\n  {entry.how_it_works}")
    if status.missing:
        print("\nMissing prerequisites:")
        for item in status.missing:
            print(f"  - {item}")
    print("\nHow to download and prepare:")
    for line in expanded_prepare.splitlines():
        print(f"  {line}" if line else "")
    return 0


def _cmd_librechat_render(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    selected: str | None = args.model
    if selected is not None and selected not in cat.models:
        available = ", ".join(cat.models)
        print(
            f"Unknown model '{selected}'. Available models: {available}",
            file=sys.stderr,
        )
        return 2
    api_port = cat.port if args.api_port is None else args.api_port
    if api_port == 0:
        api_port = 8080
    lc_port = cat.librechat_port if args.librechat_port is None else args.librechat_port
    files = librechat.prepare_runtime_files(
        state_dir=args.out_dir,
        models=list(cat.models),
        api_port=api_port,
        librechat_port=lc_port,
        selected_model=selected,
        bridge_host=args.bridge_host,
    )
    print(
        json.dumps(
            {
                "stateDir": str(files.state_dir),
                "librechatYaml": str(files.librechat_yaml),
                "composeYaml": str(files.compose_yaml),
                "envFile": str(files.env_file),
                "url": files.url,
            },
            indent=2,
        )
    )
    return 0


def _cmd_start(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    if args.model not in cat.models:
        available = ", ".join(cat.models)
        print(
            f"Unknown model '{args.model}'. Available models: {available}",
            file=sys.stderr,
        )
        return 2

    entry = cat.models[args.model]
    status = catalog.check_model_ready(entry, probe_lm_studio=True)
    if not status.ready:
        print(catalog.format_prepare_help(entry, status), file=sys.stderr, end="")
        return 1

    compose_cmd: list[str] | None = None
    if args.with_librechat:
        compose_cmd = librechat.detect_compose_command()
        if compose_cmd is None:
            print(
                "Docker Compose or Podman Compose is required for --with-librechat.",
                file=sys.stderr,
            )
            return 1

    if args.all_models:
        selected_names = [args.model]
        for other_name, other_entry in cat.models.items():
            if other_name == args.model:
                continue
            other_status = catalog.check_model_ready(other_entry, probe_lm_studio=False)
            if (
                other_entry.backend == "lm-studio"
                or other_status.resolved_executable is not None
            ):
                selected_names.append(other_name)
    else:
        selected_names = [args.model]

    server_config = catalog.to_server_config(
        cat,
        model_names=selected_names,
        port_override=args.port,
    )
    if args.with_librechat:
        server_config["allowedHosts"] = list(librechat.CONTAINER_BRIDGE_HOSTS)

    stopped = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())

    lc_files: librechat.LibreChatFiles | None = None
    lc_started = False

    with tempfile.TemporaryDirectory(prefix="local-llm-run-") as runtime_dir:
        runtime_config = Path(runtime_dir) / "models.json"
        runtime_config.write_text(json.dumps(server_config), encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "-B", str(SERVER_ENTRY), "serve", str(runtime_config)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            ready = _read_ready_line(proc, stopped)
            api_url = str(ready["url"])
            control_socket = str(ready["controlSocket"])
            backend_pid: int | None = None
            if not args.no_preload:
                backend_pid = _preload_model(control_socket, args.model)

            if args.with_librechat and compose_cmd is not None:
                parsed = urlsplit(api_url)
                actual_port = parsed.port or 8080
                lc_port = (
                    cat.librechat_port
                    if args.librechat_port is None
                    else args.librechat_port
                )
                bridge_host = (
                    args.bridge_host
                    if args.bridge_host is not None
                    else librechat.default_bridge_host(compose_cmd)
                )
                lc_files = librechat.prepare_runtime_files(
                    state_dir=args.state_dir,
                    models=selected_names,
                    api_port=actual_port,
                    librechat_port=lc_port,
                    selected_model=args.model,
                    bridge_host=bridge_host,
                )
                librechat.compose_up(compose_cmd, lc_files)
                lc_started = True

            print(
                json.dumps(
                    {
                        "model": args.model,
                        "pid": backend_pid,
                        "api": api_url,
                        "controlSocket": control_socket,
                        "librechat": lc_files.url if lc_files else None,
                        "librechatDir": str(lc_files.state_dir) if lc_files else None,
                    }
                ),
                flush=True,
            )

            while not stopped.wait(0.25):
                if proc.poll() is not None:
                    stderr = proc.stderr.read().strip() if proc.stderr else ""
                    raise RuntimeError(
                        f"Local LLM server stopped unexpectedly{': ' + stderr if stderr else ''}"
                    )
        finally:
            if lc_started and compose_cmd is not None and lc_files is not None:
                librechat.compose_down(compose_cmd, lc_files)
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=5)
    return 0


def _cmd_stop(args: argparse.Namespace) -> int:
    server.control("stop", args.control_socket, None)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="local-llm",
        description="List, inspect, prepare, and launch Local LLM models with optional LibreChat UI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    list_cmd = sub.add_parser(
        "list", help="List configured models, how they work, and local readiness."
    )
    list_cmd.add_argument(
        "--config",
        type=Path,
        default=catalog.DEFAULT_CATALOG,
        help="Path to models.yaml",
    )
    list_cmd.add_argument(
        "--prepare",
        action="store_true",
        help="Show full download/preparation steps inline",
    )
    list_cmd.add_argument(
        "--probe-lm-studio",
        action="store_true",
        help="Actively probe LM Studio loopback API while listing",
    )
    list_cmd.add_argument("--json", action="store_true", help="Output JSON")

    info_cmd = sub.add_parser(
        "info",
        help="Show detailed config, status, and download/prep steps for one model.",
    )
    info_cmd.add_argument("model", help="Configured model alias from models.yaml")
    info_cmd.add_argument(
        "--config",
        type=Path,
        default=catalog.DEFAULT_CATALOG,
        help="Path to models.yaml",
    )
    info_cmd.add_argument("--json", action="store_true", help="Output JSON")

    start_cmd = sub.add_parser(
        "start",
        help="Verify local model files (or show prep steps) and launch the Local LLM server.",
    )
    start_cmd.add_argument("model", help="Configured model alias to load and serve")
    start_cmd.add_argument(
        "--config",
        type=Path,
        default=catalog.DEFAULT_CATALOG,
        help="Path to models.yaml",
    )
    start_cmd.add_argument(
        "--port", type=int, default=None, help="Override OpenAI API loopback port"
    )
    start_cmd.add_argument(
        "--with-librechat",
        action="store_true",
        help="Also generate librechat.yaml and start LibreChat via Docker/Podman Compose",
    )
    start_cmd.add_argument(
        "--librechat-port",
        type=int,
        default=None,
        help="Override LibreChat loopback port",
    )
    start_cmd.add_argument(
        "--state-dir",
        type=Path,
        default=_default_state_dir(),
        help="Directory for generated librechat.yaml, compose.yaml, and private .env",
    )
    start_cmd.add_argument(
        "--bridge-host",
        default=None,
        help="Container-to-host hostname for LibreChat (auto: host.containers.internal for Podman, host.docker.internal for Docker)",
    )
    start_cmd.add_argument(
        "--all-models",
        action="store_true",
        help="Expose all resolvable models from models.yaml on /v1/models (not only the selected one)",
    )
    start_cmd.add_argument(
        "--no-preload",
        action="store_true",
        help="Start the API server without preloading the model until the first chat request",
    )

    stop_cmd = sub.add_parser(
        "stop", help="Stop/unload the active backend via its control socket."
    )
    stop_cmd.add_argument(
        "control_socket", help="Path to the running server's controlSocket"
    )

    lc_cmd = sub.add_parser("librechat", help="Manage LibreChat configuration files.")
    lc_sub = lc_cmd.add_subparsers(dest="librechat_command", required=True)
    render_cmd = lc_sub.add_parser(
        "render",
        help="Generate librechat.yaml, compose.yaml, and private .env without launching.",
    )
    render_cmd.add_argument(
        "--config",
        type=Path,
        default=catalog.DEFAULT_CATALOG,
        help="Path to models.yaml",
    )
    render_cmd.add_argument(
        "--model", default=None, help="Default model to list first in LibreChat"
    )
    render_cmd.add_argument(
        "--api-port", type=int, default=None, help="Local LLM API port"
    )
    render_cmd.add_argument(
        "--librechat-port", type=int, default=None, help="LibreChat UI port"
    )
    render_cmd.add_argument(
        "--bridge-host",
        default="host.containers.internal",
        help="Container-to-host hostname (default: host.containers.internal for Podman)",
    )
    render_cmd.add_argument(
        "--out-dir",
        type=Path,
        default=_default_state_dir(),
        help="Output directory for LibreChat files",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            return _cmd_list(args)
        if args.command == "info":
            return _cmd_info(args)
        if args.command == "start":
            return _cmd_start(args)
        if args.command == "stop":
            return _cmd_stop(args)
        if args.command == "librechat" and args.librechat_command == "render":
            return _cmd_librechat_render(args)
    except (ValueError, OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
