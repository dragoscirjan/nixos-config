"""Model catalog loading, environment resolution, and preflight readiness checks."""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend_process import Cancellation
from llama_backend import DRAFT_REQUIRED_SPEC_TYPES, SPEC_TYPES
from lm_studio_backend import (
    LMStudioError,
    LMStudioProfile,
    inventory as lm_studio_inventory,
)
from ollama_backend import ALIASES as OLLAMA_ALIASES
from ollama_backend import MODEL_IDS as OLLAMA_MODEL_IDS
from ollama_backend import (
    ModelUnavailable,
    OllamaProfile,
    local_files as ollama_local_files,
)
import yaml_io

DEFAULT_CATALOG = Path(__file__).with_name("models.yaml")
VALID_BACKENDS = frozenset({"llama.cpp", "ollama", "lm-studio", "mlx-lm"})
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
VAR_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


@dataclass(frozen=True)
class SpeculativeConfig:
    spec_type: str | None = None
    draft_artifact: str | None = None
    draft_vram_gb: float = 0.0
    draft_max_tokens: int | None = None
    secondary_model: str | None = None


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    backend: str
    description: str
    how_it_works: str
    prepare: str
    size_gb: str | None = None
    vram_gb: float | None = None
    opt_in_only: bool = False
    executable: str | None = None
    artifact: str | None = None
    model_store: str | None = None
    model: str | None = None
    context_size: int | None = None
    server_port: int | None = None
    token_file: str | None = None
    speculative: SpeculativeConfig | None = None

    @property
    def total_vram_gb(self) -> float:
        base = self.vram_gb or 0.0
        draft = self.speculative.draft_vram_gb if self.speculative else 0.0
        return round(base + draft, 2)


@dataclass(frozen=True)
class Catalog:
    port: int
    librechat_port: int
    models: dict[str, CatalogEntry]
    max_vram_gb: float = 110.0


@dataclass(frozen=True)
class PreflightResult:
    ready: bool
    resolved_executable: str | None
    resolved_path: Path | None
    missing: tuple[str, ...]
    probed: bool = True


def _effective_env(env: Mapping[str, str] | None) -> dict[str, str]:
    merged = dict(os.environ if env is None else env)
    home = merged.get("HOME") or str(Path.home())
    merged["HOME"] = home
    merged.setdefault("LLAMA_CACHE", str(Path(home) / "Models" / "gguf"))
    merged.setdefault("OLLAMA_MODELS", str(Path(home) / ".ollama" / "models"))
    merged.setdefault("LOCAL_LLM_MLX_DIR", str(Path(home) / "Models" / "mlx"))
    merged.setdefault(
        "LOCAL_LLM_MLX_PYTHON",
        str(
            Path(home) / ".local" / "share" / "local-llm" / "mlx-env" / "bin" / "python"
        ),
    )
    return merged


def expand_template(value: str, env: Mapping[str, str] | None = None) -> str:
    """Expand portable directory templates ($HOME, $LLAMA_CACHE, $OLLAMA_MODELS, ~)."""
    vars_map = _effective_env(env)
    text = value
    if text == "~":
        text = vars_map["HOME"]
    elif text.startswith("~/"):
        text = vars_map["HOME"] + text[1:]

    def replace(match: re.Match[str]) -> str:
        key = match.group(1) or match.group(2)
        return vars_map.get(key, match.group(0))

    return VAR_RE.sub(replace, text)


def _require_text(mapping: Mapping[str, Any], key: str, model_name: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Model '{model_name}' must define a non-empty '{key}'.")
    return value


def _optional_text(mapping: Mapping[str, Any], key: str, model_name: str) -> str | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"Model '{model_name}' field '{key}' must be a non-empty string."
        )
    return value


def _optional_int(
    mapping: Mapping[str, Any], key: str, model_name: str, *, minimum: int, maximum: int
) -> int | None:
    value = mapping.get(key)
    if value is None:
        return None
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(
            f"Model '{model_name}' field '{key}' must be an integer between {minimum} and {maximum}."
        )
    return value


def _optional_number(
    mapping: Mapping[str, Any],
    key: str,
    model_name: str,
    *,
    minimum: float = 0.0,
) -> float | None:
    value = mapping.get(key)
    if value is None:
        return None
    if type(value) not in (int, float) or float(value) < minimum:
        raise ValueError(
            f"Model '{model_name}' field '{key}' must be a number >= {minimum}."
        )
    return float(value)


def _parse_speculative(
    raw: Any, backend: str, model_name: str
) -> SpeculativeConfig | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"Model '{model_name}' field 'speculative' must be a mapping.")
    if backend not in ("llama.cpp", "mlx-lm"):
        raise ValueError(
            f"Model '{model_name}' configures speculative decoding on unsupported backend '{backend}'."
        )
    spec_type = _optional_text(raw, "specType", model_name)
    draft_artifact = _optional_text(raw, "draftArtifact", model_name)
    draft_vram_gb = _optional_number(raw, "draftVramGb", model_name, minimum=0.0) or 0.0
    draft_max_tokens = _optional_int(
        raw, "draftMaxTokens", model_name, minimum=1, maximum=64
    )
    secondary_model = _optional_text(raw, "secondaryModel", model_name)

    if backend == "llama.cpp":
        if spec_type is None and draft_artifact is not None:
            spec_type = "draft-simple"
        if spec_type is None or spec_type not in SPEC_TYPES:
            raise ValueError(
                f"llama.cpp model '{model_name}' has invalid speculative.specType '{spec_type}'."
            )
        if spec_type in DRAFT_REQUIRED_SPEC_TYPES and draft_artifact is None:
            raise ValueError(
                f"llama.cpp model '{model_name}' specType '{spec_type}' requires draftArtifact."
            )
        if spec_type.startswith("ngram-") and draft_artifact is not None:
            raise ValueError(
                f"llama.cpp model '{model_name}' specType '{spec_type}' does not accept draftArtifact."
            )
    elif backend == "mlx-lm":
        if draft_artifact is None:
            raise ValueError(
                f"MLX-LM model '{model_name}' speculative config requires draftArtifact."
            )
        if spec_type is None:
            spec_type = "draft-model"
        elif spec_type != "draft-model":
            raise ValueError(
                f"MLX-LM model '{model_name}' supports speculative.specType 'draft-model' only."
            )

    return SpeculativeConfig(
        spec_type=spec_type,
        draft_artifact=draft_artifact,
        draft_vram_gb=draft_vram_gb,
        draft_max_tokens=draft_max_tokens,
        secondary_model=secondary_model,
    )


def load_catalog(path: Path) -> Catalog:
    """Load and validate a YAML or JSON Local LLM model catalog."""
    raw_text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        raw_data = json.loads(raw_text)
    else:
        raw_data = yaml_io.loads(raw_text)
    if not isinstance(raw_data, dict):
        raise ValueError("Model catalog must be a mapping with 'models'.")

    port = raw_data.get("port", 8080)
    librechat_port = raw_data.get("librechatPort", 3080)
    max_vram_raw = raw_data.get("maxVramGb", 110.0)
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("Catalog 'port' must be an integer between 0 and 65535.")
    if type(librechat_port) is not int or not 0 <= librechat_port <= 65535:
        raise ValueError(
            "Catalog 'librechatPort' must be an integer between 0 and 65535."
        )
    if type(max_vram_raw) not in (int, float) or float(max_vram_raw) <= 0:
        raise ValueError("Catalog 'maxVramGb' must be a positive number.")
    max_vram_gb = float(max_vram_raw)

    raw_models = raw_data.get("models")
    if not isinstance(raw_models, dict) or not raw_models:
        raise ValueError("Catalog must define at least one entry under 'models'.")

    models: dict[str, CatalogEntry] = {}
    for name, item in raw_models.items():
        if (
            not isinstance(name, str)
            or not NAME_RE.fullmatch(name)
            or name in {".", ".."}
        ):
            raise ValueError(f"Invalid model alias: {name!r}")
        if not isinstance(item, dict):
            raise ValueError(f"Model '{name}' must be a mapping.")
        backend = _require_text(item, "backend", name)
        if backend not in VALID_BACKENDS:
            raise ValueError(f"Model '{name}' has unsupported backend '{backend}'.")
        description = _require_text(item, "description", name)
        how_it_works = _require_text(item, "how_it_works", name)
        prepare = _require_text(item, "prepare", name)
        size_gb = _optional_text(item, "size_gb", name)
        vram_gb = _optional_number(item, "vram_gb", name, minimum=0.0)
        opt_in_only = item.get("opt_in_only", False)
        if type(opt_in_only) is not bool:
            raise ValueError(f"Model '{name}' field 'opt_in_only' must be a boolean.")

        executable = _optional_text(item, "executable", name)
        artifact = _optional_text(item, "artifact", name)
        model_store = _optional_text(item, "modelStore", name)
        model_id = _optional_text(item, "model", name)
        context_size = _optional_int(
            item, "contextSize", name, minimum=1, maximum=2147483647
        )
        server_port = _optional_int(item, "serverPort", name, minimum=1, maximum=65535)
        token_file = _optional_text(item, "tokenFile", name)
        speculative = _parse_speculative(item.get("speculative"), backend, name)

        if backend == "llama.cpp":
            if not executable or not artifact or context_size is None:
                raise ValueError(
                    f"llama.cpp model '{name}' requires executable, artifact, and contextSize."
                )
        elif backend == "ollama":
            if not OLLAMA_ALIASES.fullmatch(name):
                raise ValueError(
                    f"Ollama model alias '{name}' must match lowercase [a-z0-9][a-z0-9_-]*."
                )
            if (
                not executable
                or not model_store
                or not model_id
                or not OLLAMA_MODEL_IDS.fullmatch(model_id)
                or context_size is None
            ):
                raise ValueError(
                    f"Ollama model '{name}' requires executable, modelStore, model (<name>:<tag>), and contextSize."
                )
        elif backend == "lm-studio":
            if server_port is None or not model_id or context_size is None:
                raise ValueError(
                    f"LM Studio model '{name}' requires serverPort, model, and contextSize."
                )
        elif backend == "mlx-lm":
            if not executable or not artifact:
                raise ValueError(
                    f"MLX-LM model '{name}' requires executable and artifact."
                )

        entry = CatalogEntry(
            name=name,
            backend=backend,
            description=description,
            how_it_works=how_it_works,
            prepare=prepare,
            size_gb=size_gb,
            vram_gb=vram_gb,
            opt_in_only=opt_in_only,
            executable=executable,
            artifact=artifact,
            model_store=model_store,
            model=model_id,
            context_size=context_size,
            server_port=server_port,
            token_file=token_file,
            speculative=speculative,
        )
        if entry.total_vram_gb > max_vram_gb:
            raise ValueError(
                f"Model '{name}' estimated VRAM ({entry.total_vram_gb} GB) exceeds "
                f"maxVramGb budget ({max_vram_gb} GB)."
            )
        models[name] = entry
    return Catalog(
        port=port,
        librechat_port=librechat_port,
        models=models,
        max_vram_gb=max_vram_gb,
    )


def resolve_executable(
    spec: str,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
) -> str | None:
    """Resolve an executable template (either a command name on PATH or a path)."""
    expanded = expand_template(spec, env)
    if "/" not in expanded:
        return path_lookup(expanded)
    candidate = Path(expanded)
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate.resolve())
    return None


def _read_optional_token(
    path_str: str | None, env: Mapping[str, str] | None
) -> str | None:
    if path_str is None:
        return None
    expanded = Path(expand_template(path_str, env))
    if not expanded.is_file():
        return None
    return expanded.read_text(encoding="ascii").strip() or None


def check_model_ready(
    entry: CatalogEntry,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
    probe_lm_studio: bool = True,
) -> PreflightResult:
    """Check whether the backend executable and local model files/service are ready."""
    missing: list[str] = []
    resolved_exec: str | None = None
    resolved_path: Path | None = None

    if entry.backend == "llama.cpp":
        if entry.executable is None or entry.artifact is None:
            raise ValueError(f"llama.cpp model '{entry.name}' is incomplete.")
        resolved_exec = resolve_executable(
            entry.executable, env=env, path_lookup=path_lookup
        )
        if resolved_exec is None:
            missing.append(
                f"Backend executable not found: {expand_template(entry.executable, env)}"
            )
        resolved_path = Path(expand_template(entry.artifact, env))
        if not resolved_path.is_file():
            missing.append(f"GGUF artifact not found: {resolved_path}")
        if entry.speculative and entry.speculative.draft_artifact:
            draft_path = Path(expand_template(entry.speculative.draft_artifact, env))
            if not draft_path.is_file():
                missing.append(f"Speculative draft GGUF not found: {draft_path}")

    elif entry.backend == "ollama":
        if (
            entry.executable is None
            or entry.model_store is None
            or entry.model is None
            or entry.context_size is None
        ):
            raise ValueError(f"Ollama model '{entry.name}' is incomplete.")
        resolved_exec = resolve_executable(
            entry.executable, env=env, path_lookup=path_lookup
        )
        if resolved_exec is None:
            missing.append(
                f"Backend executable not found: {expand_template(entry.executable, env)}"
            )
        resolved_path = Path(expand_template(entry.model_store, env))
        try:
            ollama_local_files(
                OllamaProfile(
                    executable=resolved_exec or entry.executable,
                    store=resolved_path,
                    model=entry.model,
                    context_size=entry.context_size,
                )
            )
        except ModelUnavailable:
            missing.append(
                f"Local Ollama model '{entry.model}' not found in store: {resolved_path}"
            )

    elif entry.backend == "mlx-lm":
        if entry.executable is None or entry.artifact is None:
            raise ValueError(f"MLX-LM model '{entry.name}' is incomplete.")
        resolved_exec = resolve_executable(
            entry.executable, env=env, path_lookup=path_lookup
        )
        if resolved_exec is None:
            missing.append(
                f"MLX-LM Python executable not found: {expand_template(entry.executable, env)}"
            )
        resolved_path = Path(expand_template(entry.artifact, env))
        if not resolved_path.is_dir() or not (resolved_path / "config.json").is_file():
            missing.append(
                f"Local MLX checkpoint directory (with config.json) not found: {resolved_path}"
            )
        if entry.speculative and entry.speculative.draft_artifact:
            draft_path = Path(expand_template(entry.speculative.draft_artifact, env))
            if not draft_path.is_dir() or not (draft_path / "config.json").is_file():
                missing.append(
                    f"Local MLX speculative draft directory (with config.json) not found: {draft_path}"
                )

    elif entry.backend == "lm-studio":
        if (
            entry.server_port is None
            or entry.model is None
            or entry.context_size is None
        ):
            raise ValueError(f"LM Studio model '{entry.name}' is incomplete.")
        if entry.token_file is not None:
            token_path = Path(expand_template(entry.token_file, env))
            if not token_path.is_file():
                missing.append(f"LM Studio token file not found: {token_path}")
        if probe_lm_studio:
            profile = LMStudioProfile(
                port=entry.server_port,
                model=entry.model,
                context_size=entry.context_size,
                token=_read_optional_token(entry.token_file, env),
            )
            try:
                models, _ = lm_studio_inventory(profile, Cancellation())
                if entry.model not in models:
                    missing.append(
                        f"LM Studio model '{entry.model}' is not installed on 127.0.0.1:{entry.server_port}"
                    )
            except LMStudioError:
                missing.append(
                    f"LM Studio native v1 API is not reachable on 127.0.0.1:{entry.server_port}"
                )

    probed = True
    if entry.backend == "lm-studio" and not probe_lm_studio:
        probed = False
    return PreflightResult(
        ready=probed and not missing,
        resolved_executable=resolved_exec,
        resolved_path=resolved_path,
        missing=tuple(missing),
        probed=probed,
    )


def format_prepare_help(
    entry: CatalogEntry,
    status: PreflightResult,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Format actionable preflight diagnostics and download/preparation steps."""
    lines = [
        f"Model '{entry.name}' ({entry.backend}) is not ready to start.",
        "",
        "Missing prerequisites:",
    ]
    for item in status.missing:
        lines.append(f"  - {item}")
    lines.extend(
        [
            "",
            "How this configuration works:",
            f"  {entry.how_it_works.strip()}",
            "",
            "How to download and prepare this model:",
        ]
    )
    expanded_prepare = expand_template(entry.prepare.strip(), env)
    for step_line in expanded_prepare.splitlines():
        lines.append(f"  {step_line}" if step_line else "")
    return "\n".join(lines) + "\n"


def to_server_config(
    catalog: Catalog,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
    model_names: Iterable[str] | None = None,
    port_override: int | None = None,
) -> dict[str, Any]:
    """Convert catalog entries into the concrete JSON config consumed by server.py."""
    names = list(catalog.models) if model_names is None else list(model_names)
    resolved_models: dict[str, dict[str, Any]] = {}
    for name in names:
        if name not in catalog.models:
            raise ValueError(f"Unknown model alias: '{name}'.")
        entry = catalog.models[name]
        if entry.backend == "llama.cpp":
            if not entry.executable or not entry.artifact or entry.context_size is None:
                raise ValueError(f"llama.cpp model '{name}' is incomplete.")
            executable = resolve_executable(
                entry.executable, env=env, path_lookup=path_lookup
            )
            if executable is None:
                raise ValueError(
                    f"Cannot resolve executable '{entry.executable}' for model '{name}'."
                )
            llama_profile: dict[str, Any] = {
                "backend": "llama.cpp",
                "executable": executable,
                "artifact": str(
                    Path(expand_template(entry.artifact, env)).expanduser()
                ),
                "contextSize": entry.context_size,
            }
            if entry.speculative is not None:
                if entry.speculative.spec_type is not None:
                    llama_profile["specType"] = entry.speculative.spec_type
                if entry.speculative.draft_artifact is not None:
                    llama_profile["draftArtifact"] = str(
                        Path(
                            expand_template(entry.speculative.draft_artifact, env)
                        ).expanduser()
                    )
                if entry.speculative.draft_max_tokens is not None:
                    llama_profile["draftMaxTokens"] = entry.speculative.draft_max_tokens
            resolved_models[name] = llama_profile
        elif entry.backend == "ollama":
            if (
                not entry.executable
                or not entry.model_store
                or not entry.model
                or entry.context_size is None
            ):
                raise ValueError(f"Ollama model '{name}' is incomplete.")
            executable = resolve_executable(
                entry.executable, env=env, path_lookup=path_lookup
            )
            if executable is None:
                raise ValueError(
                    f"Cannot resolve executable '{entry.executable}' for model '{name}'."
                )
            resolved_models[name] = {
                "backend": "ollama",
                "executable": executable,
                "modelStore": str(
                    Path(expand_template(entry.model_store, env)).expanduser()
                ),
                "model": entry.model,
                "contextSize": entry.context_size,
            }
        elif entry.backend == "lm-studio":
            if (
                entry.server_port is None
                or not entry.model
                or entry.context_size is None
            ):
                raise ValueError(f"LM Studio model '{name}' is incomplete.")
            profile: dict[str, Any] = {
                "backend": "lm-studio",
                "serverPort": entry.server_port,
                "model": entry.model,
                "contextSize": entry.context_size,
            }
            if entry.token_file is not None:
                profile["tokenFile"] = str(
                    Path(expand_template(entry.token_file, env)).expanduser()
                )
            resolved_models[name] = profile
        elif entry.backend == "mlx-lm":
            if not entry.executable or not entry.artifact:
                raise ValueError(f"MLX-LM model '{name}' is incomplete.")
            executable = resolve_executable(
                entry.executable, env=env, path_lookup=path_lookup
            )
            if executable is None:
                raise ValueError(
                    f"Cannot resolve executable '{entry.executable}' for model '{name}'."
                )
            mlx_profile: dict[str, Any] = {
                "backend": "mlx-lm",
                "executable": executable,
                "artifact": str(
                    Path(expand_template(entry.artifact, env)).expanduser()
                ),
            }
            if entry.speculative is not None:
                if entry.speculative.draft_artifact is not None:
                    mlx_profile["draftArtifact"] = str(
                        Path(
                            expand_template(entry.speculative.draft_artifact, env)
                        ).expanduser()
                    )
                if entry.speculative.draft_max_tokens is not None:
                    mlx_profile["draftMaxTokens"] = entry.speculative.draft_max_tokens
            resolved_models[name] = mlx_profile

    return {
        "port": catalog.port if port_override is None else port_override,
        "models": resolved_models,
    }
