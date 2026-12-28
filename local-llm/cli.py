#!/usr/bin/env python3
"""Unified Local LLM CLI: list models, show prep guides, start serving, and wire LibreChat."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import secrets
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import catalog
import librechat
import server
from backend_process import MAX_JSON, Cancellation, Cancelled, backend_request

ROOT = Path(__file__).resolve().parent
SERVER_ENTRY = ROOT / "server.py"
DEFAULT_PUBLIC_MODEL = "local-llm"


class _CliError(RuntimeError):
    def __init__(self, message: str, *, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def _default_app_state_dir() -> Path:
    override = os.environ.get("LOCAL_LLM_STATE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "state" / "local-llm"


def _default_state_dir() -> Path:
    return _default_app_state_dir() / "librechat"


def _default_api_key_file() -> Path:
    return _default_app_state_dir() / "api-key"


def _default_tls_dir() -> Path:
    return _default_app_state_dir() / "tls"


def _write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp_path = path.with_name(f".{path.name}.tmp.{secrets.token_hex(8)}")
    fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _ensure_api_key(key_file: Path, *, rotate: bool = False) -> tuple[str, bool]:
    """Return (api_key, created_or_rotated) for a persistent 0600 key file."""
    resolved = key_file.expanduser()
    if not rotate and resolved.is_file():
        return server.read_ascii_token(str(resolved), label="API key file"), False
    token = f"sk-local-{secrets.token_urlsafe(32)}"
    _write_private_file(resolved, f"{token}\n")
    return token, True


def _format_san_entry(host: str) -> str:
    cleaned = host.strip()
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        if not server.HOSTNAME_RE.fullmatch(cleaned):
            raise _CliError(f"Invalid --tls-host value: {host!r}") from None
        return f"DNS:{cleaned}"
    return f"IP:{ip}"


def _ensure_self_signed_tls(
    tls_dir: Path, *, bind: str, extra_hosts: Sequence[str] = ()
) -> tuple[Path, Path]:
    """Ensure a persistent self-signed ECDSA P-256 cert/key pair with requested SANs."""
    tls_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(tls_dir, 0o700)
    cert_path = (tls_dir / "cert.pem").resolve()
    key_path = (tls_dir / "key.pem").resolve()
    sans_marker = tls_dir / "sans.txt"

    entries = {"DNS:localhost", "IP:127.0.0.1"}
    bind_ip = ipaddress.ip_address(bind)
    if not bind_ip.is_unspecified:
        entries.add(f"IP:{bind_ip}")
    for host in extra_hosts:
        entries.add(_format_san_entry(host))
    san_csv = ",".join(sorted(entries))

    if (
        cert_path.is_file()
        and key_path.is_file()
        and sans_marker.is_file()
        and sans_marker.read_text(encoding="utf-8").strip() == san_csv
    ):
        return cert_path, key_path

    openssl_bin = shutil.which("openssl")
    if openssl_bin is None:
        raise _CliError(
            "`openssl` is required on PATH to auto-generate self-signed TLS certificates "
            "(or pass --tls-cert and --tls-key)."
        )

    tmp_key = tls_dir / f".key.pem.tmp.{secrets.token_hex(8)}"
    tmp_cert = tls_dir / f".cert.pem.tmp.{secrets.token_hex(8)}"
    try:
        result = subprocess.run(
            [
                openssl_bin,
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-keyout",
                str(tmp_key),
                "-out",
                str(tmp_cert),
                "-days",
                "365",
                "-subj",
                "/CN=local-llm",
                "-addext",
                f"subjectAltName={san_csv}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise _CliError(f"Failed to generate self-signed TLS certificate: {detail}")
        os.chmod(tmp_key, 0o600)
        os.chmod(tmp_cert, 0o644)
        os.replace(tmp_key, key_path)
        os.replace(tmp_cert, cert_path)
        sans_marker.write_text(f"{san_csv}\n", encoding="utf-8")
    except Exception:
        tmp_key.unlink(missing_ok=True)
        tmp_cert.unlink(missing_ok=True)
        raise
    return cert_path, key_path


def _read_last_model() -> str | None:
    try:
        value = (_default_app_state_dir() / "last-model").read_text(encoding="utf-8")
        return value.strip() or None
    except OSError:
        return None


def _save_last_model(model: str) -> None:
    state_dir = _default_app_state_dir()
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(state_dir, 0o700)
        path = state_dir / "last-model"
        path.write_text(f"{model}\n", encoding="utf-8")
        os.chmod(path, 0o600)
    except OSError:
        pass


def _require_model(cat: catalog.Catalog, name: str) -> catalog.CatalogEntry:
    entry = cat.models.get(name)
    if entry is None:
        available = ", ".join(cat.models)
        raise _CliError(
            f"Unknown model '{name}'. Available models: {available}", exit_code=2
        )
    return entry


def _use_color(mode: str, *, stream: Any = None) -> bool:
    if mode == "always":
        return True
    if mode == "never":
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("CLICOLOR_FORCE", "0") != "0" or os.environ.get("FORCE_COLOR"):
        return True
    target = sys.stdout if stream is None else stream
    return bool(getattr(target, "isatty", lambda: False)())


class _Palette:
    _STATE_STYLES = {
        "ready": ("1;32", "[READY]"),
        "update": ("1;33", "[NEEDS UPDATE]"),
        "partial": ("1;33", "[PARTIAL]"),
        "missing": ("1;31", "[NOT DOWNLOADED]"),
        "attached": ("1;36", "[ATTACHED (unprobed)]"),
    }

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def wrap(self, code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled else text

    def state_badge(self, state: str) -> str:
        code, label = self._STATE_STYLES.get(state, ("1;31", f"[{state.upper()}]"))
        return self.wrap(code, label)

    def spec_badge(self, spec_type: str) -> str:
        return self.wrap("35", f"[speculative:{spec_type}]")


def _confirm(prompt: str, *, default: bool) -> bool | None:
    """Prompt on stderr for yes/no; returns None on KeyboardInterrupt, False on EOF."""
    print(prompt, end="", file=sys.stderr, flush=True)
    try:
        raw = sys.stdin.readline()
    except KeyboardInterrupt:
        print("", file=sys.stderr)
        return None
    if raw == "":
        print("", file=sys.stderr)
        return False
    answer = raw.strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def _prompt_model_choice(
    candidates: list[tuple[str, catalog.CatalogEntry, catalog.PreflightResult]],
    *,
    max_vram_gb: float,
    title: str,
    prompt_prefix: str,
    color_mode: str = "auto",
    default_name: str | None = None,
    show_size: bool = False,
) -> str | None:
    pal = _Palette(_use_color(color_mode, stream=sys.stderr))
    names = [name for name, _, _ in candidates]
    print(pal.wrap("1", title), file=sys.stderr)
    for idx, (name, entry, status) in enumerate(candidates, start=1):
        extras = ""
        if entry.speculative and entry.speculative.spec_type:
            extras += " " + pal.spec_badge(entry.speculative.spec_type)
        if default_name is not None and name == default_name:
            extras += " " + pal.wrap("1;36", "[default]")
        size = f", {entry.size_gb}" if show_size and entry.size_gb else ""
        vram = (
            f", ~{entry.total_vram_gb:g}/{max_vram_gb:g}GB"
            if entry.vram_gb is not None
            else ""
        )
        meta = pal.wrap("2", f"({entry.backend}{size}{vram})")
        print(
            f"  {idx}) {pal.wrap('1', name)} {pal.state_badge(status.state)}{extras} {meta}",
            file=sys.stderr,
        )

    suffix = f" (Enter for {default_name})" if default_name is not None else ""
    retry_hint = (
        f", or press Enter for {default_name}" if default_name is not None else ""
    )
    while True:
        print(
            f"{prompt_prefix} [1-{len(candidates)}]{suffix}: ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        try:
            raw = sys.stdin.readline()
        except KeyboardInterrupt:
            print("", file=sys.stderr)
            return None
        if raw == "":
            print("", file=sys.stderr)
            return None
        choice = raw.strip()
        if not choice and default_name is not None:
            return default_name
        if choice.isdecimal():
            num = int(choice)
            if 1 <= num <= len(candidates):
                return candidates[num - 1][0]
        if choice in names:
            return choice
        print(
            f"Invalid selection {choice!r}. Enter a number 1-{len(candidates)}, "
            f"a listed model name{retry_hint}.",
            file=sys.stderr,
        )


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


def _preload_model(
    control_socket: str, model: str, stopped: threading.Event | None = None
) -> int | None:
    cancel = Cancellation()
    done = threading.Event()
    watcher: threading.Thread | None = None
    if stopped is not None:
        if stopped.is_set():
            raise Cancelled

        def _watch_stop() -> None:
            while not done.is_set():
                if stopped.wait(0.05):
                    cancel.cancel()
                    return

        watcher = threading.Thread(target=_watch_stop, daemon=True)
        watcher.start()
    try:
        with backend_request(
            Path(control_socket),
            "/start",
            cancel,
            timeout=190,
            body=json.dumps({"model": model}).encode(),
        ) as response:
            data = json.loads(response.read(MAX_JSON))
            if response.status != 200:
                message = data.get("error", {}).get("message", "Model failed to start.")
                raise RuntimeError(str(message))
            pid = data.get("pid")
            return pid if isinstance(pid, int) else None
    except OSError:
        if stopped is not None and stopped.is_set():
            raise Cancelled from None
        raise
    finally:
        done.set()
        if watcher is not None:
            watcher.join(timeout=1)


def _build_list_record(
    name: str,
    entry: catalog.CatalogEntry,
    status: catalog.PreflightResult,
    max_vram_gb: float,
) -> dict[str, Any]:
    return {
        "name": name,
        "backend": entry.backend,
        "size_gb": entry.size_gb,
        "vram_gb": entry.total_vram_gb if entry.vram_gb is not None else None,
        "maxVramGb": max_vram_gb,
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
        "state": status.state,
        "localRevision": status.local_revision,
        "targetRevision": status.target_revision,
        "updateReason": status.update_reason,
        "missing": list(status.missing),
        "description": entry.description,
        "how_it_works": entry.how_it_works,
        "prepare": catalog.render_prepare_text(entry),
    }


def _matches_list_filters(item: dict[str, Any], args: argparse.Namespace) -> bool:
    if args.backend and item["backend"] != args.backend:
        return False
    if args.status and item["state"] != args.status:
        return False
    if args.speculative and not item["speculative"]:
        return False
    if args.max_vram is not None:
        vram = item["vram_gb"]
        if vram is None or vram > args.max_vram:
            return False
    if args.filter:
        needle = args.filter.lower()
        parts = [
            str(item["name"]),
            str(item["backend"]),
            str(item["description"]),
            str(item["state"]),
        ]
        if item["speculative"] and item["speculative"].get("secondaryModel"):
            parts.append(str(item["speculative"]["secondaryModel"]))
        if needle not in " ".join(parts).lower():
            return False
    return True


def _render_list_text(
    cat: catalog.Catalog,
    records: list[dict[str, Any]],
    total_count: int,
    args: argparse.Namespace,
) -> None:
    pal = _Palette(_use_color(args.color))
    counts = {
        key: sum(1 for item in records if item["state"] == key)
        for key in ("ready", "update", "partial", "missing", "attached")
    }
    print(
        pal.wrap(
            "1",
            f"Configured Local LLM models ({args.config}, VRAM budget: {cat.max_vram_gb:g} GB)",
        )
    )
    summary = " | ".join(
        [
            pal.wrap("32", f"{counts['ready']} ready"),
            pal.wrap("33", f"{counts['update']} needs update"),
            pal.wrap("33", f"{counts['partial']} partial"),
            pal.wrap("31", f"{counts['missing']} not downloaded"),
            pal.wrap("36", f"{counts['attached']} attached"),
        ]
    )
    print(f"Showing {len(records)}/{total_count}: {summary}\n")
    if not records:
        print(pal.wrap("33", "No models matched the given filters."))
        return

    for item in records:
        flags = ""
        if item["opt_in_only"]:
            flags += " " + pal.wrap("2;33", "[opt-in]")
        if item["speculative"]:
            flags += " " + pal.spec_badge(item["speculative"]["specType"])
        size = f"  size={item['size_gb']}" if item["size_gb"] else ""
        vram = (
            f"  vram~{item['vram_gb']:g}/{cat.max_vram_gb:g}GB"
            if item["vram_gb"] is not None
            else ""
        )
        ctx = f"  ctx={item['contextSize']}" if item["contextSize"] else ""
        meta = pal.wrap("2", f"backend={item['backend']}{size}{vram}{ctx}")
        print(
            f"- {pal.wrap('1', item['name'])} {pal.state_badge(item['state'])}{flags}  {meta}"
        )
        print(f"  Description:  {item['description']}")
        if item["speculative"] and item["speculative"]["secondaryModel"]:
            print(f"  Draft model:  {item['speculative']['secondaryModel']}")
        print(f"  How it works: {item['how_it_works']}")
        if item["updateReason"]:
            print(f"  Update:       {pal.wrap('33', item['updateReason'])}")
        if item["state"] == "partial" and item["missing"]:
            print(f"  Incomplete:   {pal.wrap('33', '; '.join(item['missing']))}")
        if item["state"] != "ready":
            if args.prepare:
                print("  How to download and prepare:")
                for line in item["prepare"].splitlines():
                    print(f"    {line}" if line else "")
            else:
                print(
                    f"  Prepare:      run `mise run llm:info -- {item['name']}` for download & setup steps."
                )
        print()


def _cmd_list(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    upstream_cache: dict[str, str | None] = {}

    def cached_upstream(repo_id: str) -> str | None:
        if repo_id not in upstream_cache:
            upstream_cache[repo_id] = catalog.fetch_upstream_revision(repo_id)
        return upstream_cache[repo_id]

    all_records = [
        _build_list_record(
            name,
            entry,
            catalog.check_model_ready(
                entry,
                probe_lm_studio=args.probe_lm_studio,
                check_updates=args.check_updates,
                upstream_lookup=cached_upstream if args.check_updates else None,
            ),
            cat.max_vram_gb,
        )
        for name, entry in cat.models.items()
    ]
    records = [item for item in all_records if _matches_list_filters(item, args)]

    if args.json:
        print(
            json.dumps(
                {
                    "config": str(args.config),
                    "port": cat.port,
                    "librechatPort": cat.librechat_port,
                    "maxVramGb": cat.max_vram_gb,
                    "totalModels": len(all_records),
                    "models": records,
                },
                indent=2,
            )
        )
        return 0

    _render_list_text(cat, records, len(all_records), args)
    return 0


def _cmd_info(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    entry = _require_model(cat, args.model)
    status = catalog.check_model_ready(
        entry, probe_lm_studio=True, check_updates=args.check_updates
    )
    expanded_prepare = catalog.render_prepare_text(entry)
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
                    "state": status.state,
                    "localRevision": status.local_revision,
                    "targetRevision": status.target_revision,
                    "updateReason": status.update_reason,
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

    pal = _Palette(_use_color(args.color))
    print(f"Model:        {pal.wrap('1', entry.name)} {pal.state_badge(status.state)}")
    print(f"Backend:      {entry.backend}")
    if status.update_reason:
        print(f"Update:       {pal.wrap('33', status.update_reason)}")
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
    api_port = (cat.port if args.api_port is None else args.api_port) or 8080
    lc_port = cat.librechat_port if args.librechat_port is None else args.librechat_port
    if args.all_models:
        if args.model is not None:
            _require_model(cat, args.model)
        selected: str | None = args.model
        exposed_models = list(cat.models)
    else:
        selected = args.public_model
        exposed_models = [args.public_model]

    network = librechat.resolve_network(args.bridge_host)
    files = librechat.prepare_runtime_files(
        state_dir=args.out_dir,
        models=exposed_models,
        api_port=api_port,
        librechat_port=lc_port,
        selected_model=selected,
        bridge_host=network.bridge_host,
        host_network=network.host_network,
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


def _select_installed_model(
    cat: catalog.Catalog, *, color_mode: str = "auto"
) -> str | None:
    installed = [
        (name, entry, status)
        for name, entry in cat.models.items()
        if (status := catalog.check_model_ready(entry, probe_lm_studio=False)).ready
    ]
    if not installed:
        print(
            "No models are installed locally yet. "
            "Run `mise run llm:list` or `mise run llm:info -- <model>` to download one.",
            file=sys.stderr,
        )
        return None
    last_model = _read_last_model()
    installed_names = [name for name, _, _ in installed]
    default_name = last_model if last_model in installed_names else installed_names[0]
    return _prompt_model_choice(
        installed,
        max_vram_gb=cat.max_vram_gb,
        title="Installed Local LLM models:",
        prompt_prefix="Select a model",
        color_mode=color_mode,
        default_name=default_name,
    )


def _select_downloadable_model(
    cat: catalog.Catalog, *, color_mode: str = "auto", include_ready: bool = False
) -> str | None:
    candidates: list[tuple[str, catalog.CatalogEntry, catalog.PreflightResult]] = []
    for name, entry in cat.models.items():
        if entry.backend == "lm-studio":
            continue
        status = catalog.check_model_ready(entry, probe_lm_studio=False)
        if include_ready or status.state in ("missing", "partial", "update"):
            candidates.append((name, entry, status))
    if not candidates:
        print(
            "All downloadable models are already installed and up to date "
            "(pass --all to re-download one).",
            file=sys.stderr,
        )
        return None
    return _prompt_model_choice(
        candidates,
        max_vram_gb=cat.max_vram_gb,
        title="Available models to download:",
        prompt_prefix="Select a model to download",
        color_mode=color_mode,
        show_size=True,
    )


def _run_download_steps(
    steps: list[catalog.DownloadStep], *, redirect_stdout_to_stderr: bool = False
) -> None:
    for step in steps:
        if step.mkdir is not None:
            step.mkdir.mkdir(parents=True, exist_ok=True)
        run_env = os.environ | step.env_overrides if step.env_overrides else None
        result = subprocess.run(
            list(step.argv),
            env=run_env,
            stdout=sys.stderr if redirect_stdout_to_stderr else None,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Download command failed with exit code {result.returncode}: {shlex.join(step.argv)}"
            )


def _maybe_download_for_start(
    entry: catalog.CatalogEntry,
    status: catalog.PreflightResult,
    *,
    auto_yes: bool,
    no_download: bool,
    color_mode: str,
) -> catalog.PreflightResult:
    if no_download or status.ready:
        return status
    try:
        steps = catalog.extract_download_steps(entry)
    except ValueError:
        return status
    if not steps or (not auto_yes and not sys.stdin.isatty()):
        return status

    pal = _Palette(_use_color(color_mode, stream=sys.stderr))
    size_note = f" ({entry.size_gb})" if entry.size_gb else ""
    print(
        pal.wrap("33", f"Model '{entry.name}'{size_note} is not downloaded yet."),
        file=sys.stderr,
    )
    for item in status.missing:
        print(f"  - {item}", file=sys.stderr)
    print("Planned download command(s):", file=sys.stderr)
    for step in steps:
        print(f"  $ {shlex.join(step.argv)}", file=sys.stderr)

    if (
        not auto_yes
        and _confirm(f"Download '{entry.name}' now? [Y/n]: ", default=True) is not True
    ):
        return status

    _run_download_steps(steps, redirect_stdout_to_stderr=True)
    return catalog.check_model_ready(entry, probe_lm_studio=True)


def _resolve_exposed_models(
    cat: catalog.Catalog,
    model_name: str,
    *,
    all_models: bool,
    public_model: str,
) -> tuple[list[str], str | None, str, list[str]]:
    if not all_models:
        return [model_name], public_model, public_model, [public_model]
    selected_names = [model_name]
    for other_name, other_entry in cat.models.items():
        if other_name == model_name:
            continue
        other_status = catalog.check_model_ready(other_entry, probe_lm_studio=False)
        if (
            other_entry.backend == "lm-studio"
            or other_status.resolved_executable is not None
        ):
            selected_names.append(other_name)
    return selected_names, None, model_name, selected_names


def _prepare_librechat_runtime(args: argparse.Namespace) -> list[str] | None:
    if not args.with_librechat:
        return None
    compose_cmd = librechat.detect_compose_command()
    if compose_cmd is None:
        raise _CliError(
            "Podman Compose or Docker Compose is required for --with-librechat."
        )
    compose_ok, compose_msg = librechat.check_compose_ready(compose_cmd)
    if not compose_ok:
        raise _CliError(compose_msg)
    return compose_cmd


def _run_server_loop(
    server_config: dict[str, Any],
    *,
    profile_name: str,
    active_public_model: str,
    exposed_models: list[str],
    no_preload: bool,
    compose_cmd: list[str] | None,
    lc_network: librechat.LibreChatNetwork | None,
    lc_port: int,
    state_dir: Path,
    api_key: str | None = None,
    api_key_file: Path | None = None,
    tls_cert_path: Path | None = None,
) -> int:
    stopped = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())

    lc_files: librechat.LibreChatFiles | None = None
    lc_started = False
    shutdown_exit = 0
    shutdown_stderr = ""
    had_error = False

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
            backend_pid = (
                None
                if no_preload
                else _preload_model(control_socket, active_public_model, stopped)
            )
            if stopped.is_set():
                return 0

            if compose_cmd is not None and lc_network is not None:
                actual_port = urlsplit(api_url).port or 8080
                lc_files = librechat.prepare_runtime_files(
                    state_dir=state_dir,
                    models=exposed_models,
                    api_port=actual_port,
                    librechat_port=lc_port,
                    selected_model=active_public_model,
                    bridge_host=lc_network.bridge_host,
                    host_network=lc_network.host_network,
                    api_key=api_key,
                    tls_cert_path=tls_cert_path,
                )
                if stopped.is_set():
                    return 0
                lc_started = True
                librechat.compose_up(compose_cmd, lc_files)

            if api_key is not None or tls_cert_path is not None:
                print(f"API endpoint: {api_url}", file=sys.stderr)
                if api_key is not None:
                    print(f"API key:      {api_key}", file=sys.stderr)
                if api_key_file is not None:
                    print(f"API key file: {api_key_file}", file=sys.stderr)
                if tls_cert_path is not None:
                    print(
                        f"TLS cert:     {tls_cert_path} "
                        f"(for Pi/Node clients: NODE_EXTRA_CA_CERTS={tls_cert_path})",
                        file=sys.stderr,
                    )
                sys.stderr.flush()

            print(
                json.dumps(
                    {
                        "model": active_public_model,
                        "profile": profile_name,
                        "pid": backend_pid,
                        "api": api_url,
                        "controlSocket": control_socket,
                        "authRequired": api_key is not None,
                        "apiKeyFile": str(api_key_file) if api_key_file else None,
                        "tls": tls_cert_path is not None,
                        "tlsCert": str(tls_cert_path) if tls_cert_path else None,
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
        except Cancelled:
            return 0
        except Exception:
            had_error = True
            raise
        finally:
            if lc_started and compose_cmd is not None and lc_files is not None:
                try:
                    librechat.compose_down(compose_cmd, lc_files)
                except (OSError, subprocess.SubprocessError) as exc:
                    print(
                        f"Warning: LibreChat compose down failed: {exc}",
                        file=sys.stderr,
                    )
            if proc.poll() is None:
                proc.terminate()
            try:
                _, stderr_out = proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                _, stderr_out = proc.communicate(timeout=5)
            if proc.returncode not in (0, None):
                shutdown_exit = proc.returncode
                shutdown_stderr = (stderr_out or "").strip()

    if not had_error and shutdown_exit != 0:
        if shutdown_stderr:
            print(shutdown_stderr, file=sys.stderr)
        return shutdown_exit
    return 0


def _resolve_start_security(
    args: argparse.Namespace,
    *,
    lc_network: librechat.LibreChatNetwork | None,
) -> tuple[str, str | None, Path | None, tuple[Path, Path] | None]:
    if args.public and args.bind is not None:
        raise _CliError("Use either --public or --bind, not both.")
    bind = "0.0.0.0" if args.public else (args.bind or "127.0.0.1")
    try:
        bind_ip = ipaddress.ip_address(bind)
    except ValueError as exc:
        raise _CliError(f"Invalid --bind IP address: {bind!r}") from exc

    needs_auth = (
        not bind_ip.is_loopback
        or args.require_auth
        or args.api_key_file is not None
        or args.rotate_key
    )
    api_key: str | None = None
    api_key_file: Path | None = None
    if needs_auth:
        key_path = (
            args.api_key_file.expanduser()
            if args.api_key_file is not None
            else _default_api_key_file()
        )
        api_key, _ = _ensure_api_key(key_path, rotate=args.rotate_key)
        api_key_file = key_path.resolve()

    if (args.tls_cert is None) != (args.tls_key is None):
        raise _CliError("Provide both --tls-cert and --tls-key together.")
    tls_pair: tuple[Path, Path] | None = None
    if args.tls_cert is not None and args.tls_key is not None:
        cert_path = args.tls_cert.expanduser().resolve()
        key_path = args.tls_key.expanduser().resolve()
        if not cert_path.is_file() or not key_path.is_file():
            raise _CliError("Configured --tls-cert and --tls-key files must exist.")
        tls_pair = (cert_path, key_path)
    elif args.tls:
        extra_hosts = list(args.tls_host or [])
        if lc_network is not None:
            extra_hosts.extend(lc_network.allowed_hosts)
        tls_pair = _ensure_self_signed_tls(
            _default_tls_dir(), bind=str(bind_ip), extra_hosts=extra_hosts
        )
    return str(bind_ip), api_key, api_key_file, tls_pair


def _cmd_start(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    model_name = (
        _select_installed_model(cat, color_mode=args.color)
        if args.model is None
        else args.model
    )
    if model_name is None:
        return 1
    entry = _require_model(cat, model_name)

    status = catalog.check_model_ready(entry, probe_lm_studio=True)
    if not status.ready:
        status = _maybe_download_for_start(
            entry,
            status,
            auto_yes=args.yes,
            no_download=args.no_download,
            color_mode=args.color,
        )
    if not status.ready:
        print(catalog.format_prepare_help(entry, status), file=sys.stderr, end="")
        return 1

    _save_last_model(model_name)
    compose_cmd = _prepare_librechat_runtime(args)

    selected_names, public_alias, active_public_model, exposed_models = (
        _resolve_exposed_models(
            cat,
            model_name,
            all_models=args.all_models,
            public_model=args.public_model,
        )
    )
    server_config = catalog.to_server_config(
        cat,
        model_names=selected_names,
        public_alias=public_alias,
        port_override=args.port,
    )
    lc_network: librechat.LibreChatNetwork | None = None
    if compose_cmd is not None:
        lc_network = librechat.resolve_network(
            args.bridge_host, compose_cmd=compose_cmd
        )
        server_config["allowedHosts"] = list(lc_network.allowed_hosts)

    bind, api_key, api_key_file, tls_pair = _resolve_start_security(
        args, lc_network=lc_network
    )
    if bind != "127.0.0.1":
        server_config["bind"] = bind
    if api_key_file is not None:
        server_config["apiKeyFile"] = str(api_key_file)
    if tls_pair is not None:
        server_config["tls"] = {
            "certFile": str(tls_pair[0]),
            "keyFile": str(tls_pair[1]),
        }

    lc_port = cat.librechat_port if args.librechat_port is None else args.librechat_port
    return _run_server_loop(
        server_config,
        profile_name=model_name,
        active_public_model=active_public_model,
        exposed_models=exposed_models,
        no_preload=args.no_preload,
        compose_cmd=compose_cmd,
        lc_network=lc_network,
        lc_port=lc_port,
        state_dir=args.state_dir,
        api_key=api_key,
        api_key_file=api_key_file,
        tls_cert_path=tls_pair[0] if tls_pair is not None else None,
    )


def _cmd_key(args: argparse.Namespace) -> int:
    key_path = (
        args.api_key_file.expanduser()
        if args.api_key_file is not None
        else _default_api_key_file()
    )
    token, changed = _ensure_api_key(key_path, rotate=args.rotate)
    if changed:
        verb = "Rotated" if args.rotate else "Created"
        print(f"{verb} API key at {key_path.resolve()}", file=sys.stderr)
    print(token)
    return 0


def _cmd_download(args: argparse.Namespace) -> int:
    cat = catalog.load_catalog(args.config)
    selected = (
        _select_downloadable_model(cat, color_mode=args.color, include_ready=args.all)
        if args.model is None
        else args.model
    )
    if selected is None:
        return 1
    entry = _require_model(cat, selected)
    steps = catalog.extract_download_steps(entry)
    if not steps:
        print(
            f"Model '{entry.name}' ({entry.backend}) requires manual preparation:\n",
            file=sys.stderr,
        )
        print(catalog.render_prepare_text(entry), file=sys.stderr)
        return 1

    formatted_cmds = [shlex.join(step.argv) for step in steps]
    if args.dry_run:
        for step, cmd in zip(steps, formatted_cmds, strict=True):
            if step.mkdir is not None:
                print(f"mkdir -p {shlex.quote(str(step.mkdir))}")
            prefix = " ".join(
                f"{key}={shlex.quote(val)}" for key, val in step.env_overrides.items()
            )
            print(f"{prefix} {cmd}".strip())
        return 0

    pal = _Palette(_use_color(args.color, stream=sys.stderr))
    size_note = f" ({entry.size_gb})" if entry.size_gb else ""
    print(
        pal.wrap("1", f"Downloading {entry.name}{size_note} via {entry.backend}:"),
        file=sys.stderr,
    )
    for cmd in formatted_cmds:
        print(f"  $ {cmd}", file=sys.stderr)

    if not args.yes:
        decision = _confirm("Proceed with download? [y/N]: ", default=False)
        if decision is None:
            return 130
        if not decision:
            print("Download cancelled.", file=sys.stderr)
            return 1

    _run_download_steps(steps, redirect_stdout_to_stderr=False)

    status = catalog.check_model_ready(entry, probe_lm_studio=False)
    print(
        f"\n{pal.wrap('1', entry.name)} {pal.state_badge(status.state)}",
        file=sys.stderr,
    )
    if status.ready:
        print(
            f"Ready to start with: mise run llm:start -- {entry.name} --with-librechat",
            file=sys.stderr,
        )
        return 0
    if status.missing:
        print("Remaining prerequisites:", file=sys.stderr)
        for item in status.missing:
            print(f"  - {item}", file=sys.stderr)
    return 0


def _cmd_stop(args: argparse.Namespace) -> int:
    server.control("stop", args.control_socket, None)
    return 0


def _add_config_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=catalog.DEFAULT_CATALOG,
        help="Path to models.yaml",
    )


def _add_color_arg(
    parser: argparse.ArgumentParser,
    help_text: str = "Colorize terminal output (default: auto)",
) -> None:
    parser.add_argument(
        "--color",
        choices=["auto", "always", "never"],
        default="auto",
        help=help_text,
    )


def _add_exposure_args(
    parser: argparse.ArgumentParser, *, public_help: str, all_help: str
) -> None:
    parser.add_argument(
        "--public-model", default=DEFAULT_PUBLIC_MODEL, help=public_help
    )
    parser.add_argument("--all-models", action="store_true", help=all_help)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="local-llm",
        description="List, inspect, prepare, and launch Local LLM models with optional LibreChat UI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    list_cmd = sub.add_parser(
        "list", help="List configured models, how they work, and local readiness."
    )
    _add_config_arg(list_cmd)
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
    list_cmd.add_argument(
        "-f",
        "--filter",
        default=None,
        help="Case-insensitive substring filter on model name, backend, description, or draft model",
    )
    list_cmd.add_argument(
        "--backend",
        choices=sorted(catalog.VALID_BACKENDS),
        default=None,
        help="Show only models for a specific backend",
    )
    list_cmd.add_argument(
        "--status",
        choices=["ready", "update", "partial", "missing", "attached"],
        default=None,
        help="Show only models in a specific status",
    )
    list_cmd.add_argument(
        "--speculative",
        action="store_true",
        help="Show only models with speculative decoding configured",
    )
    list_cmd.add_argument(
        "--max-vram",
        type=float,
        default=None,
        help="Show only models whose estimated VRAM is <= this value (GB)",
    )
    list_cmd.add_argument(
        "--check-updates",
        action="store_true",
        help="Check Hugging Face Hub for newer upstream revisions on downloaded models",
    )
    _add_color_arg(list_cmd)
    list_cmd.add_argument("--json", action="store_true", help="Output JSON")

    info_cmd = sub.add_parser(
        "info",
        help="Show detailed config, status, and download/prep steps for one model.",
    )
    info_cmd.add_argument("model", help="Configured model alias from models.yaml")
    _add_config_arg(info_cmd)
    info_cmd.add_argument(
        "--check-updates",
        action="store_true",
        help="Check Hugging Face Hub for newer upstream revisions",
    )
    _add_color_arg(info_cmd)
    info_cmd.add_argument("--json", action="store_true", help="Output JSON")

    start_cmd = sub.add_parser(
        "start",
        help="Verify local model files (or show prep steps) and launch the Local LLM server.",
    )
    start_cmd.add_argument(
        "model",
        nargs="?",
        default=None,
        help="Configured model alias to load and serve (omit to pick interactively from installed models)",
    )
    start_cmd.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Automatically download missing model weights without prompting before starting",
    )
    start_cmd.add_argument(
        "--no-download",
        action="store_true",
        help="Never offer to download missing models; print manual instructions and exit",
    )
    _add_color_arg(start_cmd, "Colorize interactive picker output (default: auto)")
    _add_config_arg(start_cmd)
    start_cmd.add_argument(
        "--port", type=int, default=None, help="Override OpenAI API port"
    )
    start_cmd.add_argument(
        "--bind",
        default=None,
        help="IP address to bind (default: 127.0.0.1; non-loopback enables mandatory Bearer API key auth)",
    )
    start_cmd.add_argument(
        "--public",
        action="store_true",
        help="Bind 0.0.0.0 for VPN/LAN access with mandatory Bearer API key auth",
    )
    start_cmd.add_argument(
        "--require-auth",
        action="store_true",
        help="Require Authorization: Bearer API key even on 127.0.0.1",
    )
    start_cmd.add_argument(
        "--api-key-file",
        type=Path,
        default=None,
        help="Path to the persistent 0600 shared API key file (default: $LOCAL_LLM_STATE_DIR/api-key)",
    )
    start_cmd.add_argument(
        "--rotate-key",
        action="store_true",
        help="Generate and save a new shared API key before starting",
    )
    start_cmd.add_argument(
        "--tls",
        action="store_true",
        help="Serve HTTPS using an auto-generated self-signed ECDSA certificate (or --tls-cert/--tls-key)",
    )
    start_cmd.add_argument(
        "--tls-cert",
        type=Path,
        default=None,
        help="Path to PEM TLS certificate file (requires --tls-key)",
    )
    start_cmd.add_argument(
        "--tls-key",
        type=Path,
        default=None,
        help="Path to PEM TLS private key file (requires --tls-cert)",
    )
    start_cmd.add_argument(
        "--tls-host",
        action="append",
        default=None,
        help="Additional IP or DNS SAN for auto-generated self-signed TLS certs (repeatable, e.g. VPN IP)",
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
    _add_exposure_args(
        start_cmd,
        public_help="Stable public model name exposed to LibreChat and API clients (default: local-llm)",
        all_help="Expose all resolvable catalog profile names on /v1/models instead of the single decoupled alias",
    )
    start_cmd.add_argument(
        "--no-preload",
        action="store_true",
        help="Start the API server without preloading the model until the first chat request",
    )

    download_cmd = sub.add_parser(
        "download",
        help="Explicitly download and prepare a configured model (and its draft model if speculative).",
    )
    download_cmd.add_argument(
        "model",
        nargs="?",
        default=None,
        help="Configured model alias to download (omit to pick interactively)",
    )
    _add_config_arg(download_cmd)
    download_cmd.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Skip confirmation prompt before downloading",
    )
    download_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the exact download commands without executing them",
    )
    download_cmd.add_argument(
        "--all",
        action="store_true",
        help="Include already-installed models in the interactive download picker",
    )
    _add_color_arg(download_cmd)

    stop_cmd = sub.add_parser(
        "stop", help="Stop/unload the active backend via its control socket."
    )
    stop_cmd.add_argument(
        "control_socket", help="Path to the running server's controlSocket"
    )

    key_cmd = sub.add_parser(
        "key",
        help="Print (creating if absent) or rotate the shared client Bearer API key.",
    )
    key_cmd.add_argument(
        "--rotate",
        action="store_true",
        help="Replace the saved API key with a freshly generated token",
    )
    key_cmd.add_argument(
        "--api-key-file",
        type=Path,
        default=None,
        help="Path to the 0600 API key file (default: $LOCAL_LLM_STATE_DIR/api-key)",
    )

    lc_cmd = sub.add_parser("librechat", help="Manage LibreChat configuration files.")
    lc_sub = lc_cmd.add_subparsers(dest="librechat_command", required=True)
    render_cmd = lc_sub.add_parser(
        "render",
        help="Generate librechat.yaml, compose.yaml, and private .env without launching.",
    )
    _add_config_arg(render_cmd)
    _add_exposure_args(
        render_cmd,
        public_help="Stable public model name exposed to LibreChat (default: local-llm)",
        all_help="Expose all catalog profile names instead of the single decoupled alias",
    )
    render_cmd.add_argument(
        "--model",
        default=None,
        help="Default catalog model to list first when --all-models is set",
    )
    render_cmd.add_argument(
        "--api-port", type=int, default=None, help="Local LLM API port"
    )
    render_cmd.add_argument(
        "--librechat-port", type=int, default=None, help="LibreChat UI port"
    )
    render_cmd.add_argument(
        "--bridge-host",
        default=None,
        help="Container-to-host hostname (default: 127.0.0.1 with host networking on Linux; host.containers.internal on macOS)",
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
    handlers: dict[tuple[str, str | None], Callable[[argparse.Namespace], int]] = {
        ("list", None): _cmd_list,
        ("info", None): _cmd_info,
        ("start", None): _cmd_start,
        ("download", None): _cmd_download,
        ("stop", None): _cmd_stop,
        ("key", None): _cmd_key,
        ("librechat", "render"): _cmd_librechat_render,
    }
    handler = handlers.get((args.command, getattr(args, "librechat_command", None)))
    if handler is None:
        return 1
    try:
        return handler(args)
    except _CliError as exc:
        print(exc, file=sys.stderr)
        return exc.exit_code
    except (ValueError, OSError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
