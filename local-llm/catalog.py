"""Model catalog loading, environment resolution, and preflight readiness checks."""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import shlex
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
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
SHARD_RE = re.compile(r"^(?P<prefix>.+)-(?P<index>\d{5})-of-(?P<total>\d{5})\.gguf$")
HF_REPO_RE = re.compile(r"hf\s+download\s+([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")
HF_REV_RE = re.compile(r"--revision\s+([0-9a-f]{40})\b")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")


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
    state: str = "missing"
    local_revision: str | None = None
    target_revision: str | None = None
    update_reason: str | None = None


@dataclass(frozen=True)
class DownloadStep:
    argv: tuple[str, ...]
    mkdir: Path | None = None
    env_overrides: dict[str, str] = field(default_factory=dict)


def _effective_env(env: Mapping[str, str] | None) -> dict[str, str]:
    merged = dict(os.environ if env is None else env)
    home = merged.get("HOME") or str(Path.home())
    merged["HOME"] = home
    merged.setdefault("LLAMA_CACHE", str(Path(home) / "Models" / "gguf"))
    merged.setdefault("LOCAL_LLM_LLAMA_SERVER", "llama-server")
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
    if (
        type(value) not in (int, float)
        or not math.isfinite(float(value))
        or float(value) < minimum
    ):
        raise ValueError(
            f"Model '{model_name}' field '{key}' must be a finite number >= {minimum}."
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
    if (
        type(max_vram_raw) not in (int, float)
        or not math.isfinite(float(max_vram_raw))
        or float(max_vram_raw) <= 0
    ):
        raise ValueError("Catalog 'maxVramGb' must be a finite positive number.")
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


def extract_hf_source(prepare: str) -> tuple[str | None, str | None]:
    """Extract the primary Hugging Face repo ID and pinned 40-char revision from prepare steps."""
    repo_match = HF_REPO_RE.search(prepare)
    rev_match = HF_REV_RE.search(prepare)
    return (
        repo_match.group(1) if repo_match else None,
        rev_match.group(1) if rev_match else None,
    )


def read_local_hf_revision(artifact: Path) -> str | None:
    """Read the downloaded commit SHA from HF Hub's local .cache/huggingface/download/*.metadata."""
    target = artifact / "config.json" if artifact.is_dir() else artifact
    candidates = [target.parent, *list(target.parents)[:3]]
    seen: set[Path] = set()
    for base in candidates:
        if base in seen:
            continue
        seen.add(base)
        cache_root = base / ".cache" / "huggingface" / "download"
        if not cache_root.is_dir():
            continue
        try:
            rel = target.relative_to(base)
        except ValueError:
            continue
        meta_path = cache_root / f"{rel}.metadata"
        if not meta_path.is_file():
            continue
        try:
            first_line = meta_path.read_text(encoding="utf-8").splitlines()[0].strip()
        except (OSError, IndexError, UnicodeError):
            continue
        if HEX40_RE.fullmatch(first_line):
            return first_line
    return None


def fetch_upstream_revision(repo_id: str, *, timeout: float = 5.0) -> str | None:
    """Query Hugging Face Hub API over HTTPS for the current HEAD commit SHA."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_id):
        return None
    connection = http.client.HTTPSConnection("huggingface.co", timeout=timeout)
    try:
        connection.request(
            "GET",
            f"/api/models/{repo_id}",
            headers={"Accept": "application/json", "User-Agent": "local-llm-cli"},
        )
        with connection.getresponse() as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read(262144))
            sha = payload.get("sha") if isinstance(payload, dict) else None
            if isinstance(sha, str) and HEX40_RE.fullmatch(sha):
                return sha
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        connection.close()
    return None


def _check_gguf_shards(
    artifact: Path, *, label: str = "GGUF"
) -> tuple[bool, list[str]]:
    """Verify single or split GGUF files; return (any_artifact_present, missing_items)."""
    match = SHARD_RE.match(artifact.name)
    if not match:
        if artifact.is_file():
            return True, []
        return False, [f"{label} artifact not found: {artifact}"]
    prefix = match.group("prefix")
    total = int(match.group("total"))
    if total < 1 or total > 256:
        if artifact.is_file():
            return True, []
        return False, [f"{label} artifact not found: {artifact}"]
    present = 0
    missing: list[str] = []
    for idx in range(1, total + 1):
        shard = artifact.with_name(f"{prefix}-{idx:05d}-of-{total:05d}.gguf")
        if shard.is_file():
            present += 1
        else:
            missing.append(f"{label} shard {idx}/{total} not found: {shard}")
    return present > 0, missing


def _check_mlx_checkpoint(path: Path, *, label: str) -> tuple[bool, list[str]]:
    """Verify an MLX checkpoint directory has config.json and its weight files."""
    if not path.is_dir() or not (path / "config.json").is_file():
        return False, [f"{label} (with config.json) not found: {path}"]

    index_file = path / "model.safetensors.index.json"
    if index_file.is_file():
        try:
            index_data = json.loads(index_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True, [f"{label} has unreadable weight index: {index_file}"]
        weight_map = (
            index_data.get("weight_map") if isinstance(index_data, dict) else None
        )
        if not isinstance(weight_map, dict) or not weight_map:
            return True, [
                f"{label} weight index has no weight_map entries: {index_file}"
            ]
        referenced = sorted(
            {val for val in weight_map.values() if isinstance(val, str)}
        )
        if not referenced:
            return True, [f"{label} weight index lists no weight files: {index_file}"]
        missing: list[str] = []
        root_resolved = path.resolve()
        for rel_name in referenced:
            candidate = (path / rel_name).resolve()
            if not candidate.is_relative_to(root_resolved) or not candidate.is_file():
                missing.append(f"{label} weight file missing: {path / rel_name}")
        return True, missing

    has_weight = any(path.glob("*.safetensors")) or any(path.glob("*.npz"))
    if not has_weight:
        return True, [
            f"{label} is missing weight files (*.safetensors or *.npz): {path}"
        ]
    return True, []


def check_model_ready(
    entry: CatalogEntry,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
    probe_lm_studio: bool = True,
    check_updates: bool = False,
    upstream_lookup: Callable[[str], str | None] | None = None,
) -> PreflightResult:
    """Check whether the backend executable and local model files/service are ready."""
    missing: list[str] = []
    resolved_exec: str | None = None
    resolved_path: Path | None = None
    has_weights = False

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
        has_weights, shard_missing = _check_gguf_shards(resolved_path)
        missing.extend(shard_missing)
        if entry.speculative and entry.speculative.draft_artifact:
            draft_path = Path(expand_template(entry.speculative.draft_artifact, env))
            _, draft_missing = _check_gguf_shards(
                draft_path, label="Speculative draft GGUF"
            )
            missing.extend(draft_missing)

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
            has_weights = True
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
        has_weights, mlx_missing = _check_mlx_checkpoint(
            resolved_path, label="Local MLX checkpoint directory"
        )
        missing.extend(mlx_missing)
        if entry.speculative and entry.speculative.draft_artifact:
            draft_path = Path(expand_template(entry.speculative.draft_artifact, env))
            _, draft_mlx_missing = _check_mlx_checkpoint(
                draft_path, label="Local MLX speculative draft directory"
            )
            missing.extend(draft_mlx_missing)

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
                else:
                    has_weights = True
            except LMStudioError:
                missing.append(
                    f"LM Studio native v1 API is not reachable on 127.0.0.1:{entry.server_port}"
                )

    probed = True
    if entry.backend == "lm-studio" and not probe_lm_studio:
        probed = False

    local_rev = (
        read_local_hf_revision(resolved_path)
        if resolved_path is not None and has_weights
        else None
    )
    repo_id, pinned_rev = extract_hf_source(entry.prepare)
    target_rev = pinned_rev
    update_reason: str | None = None

    if not probed:
        state = "attached"
        ready = False
    elif missing:
        state = "partial" if has_weights else "missing"
        ready = False
    else:
        ready = True
        if local_rev and pinned_rev and local_rev != pinned_rev:
            state = "update"
            update_reason = f"Local revision {local_rev[:8]} differs from configured {pinned_rev[:8]}"
        else:
            state = "ready"
            if check_updates and repo_id:
                lookup = upstream_lookup or fetch_upstream_revision
                upstream_rev = lookup(repo_id)
                baseline = local_rev or pinned_rev
                if upstream_rev and baseline and upstream_rev != baseline:
                    state = "update"
                    target_rev = upstream_rev
                    update_reason = (
                        f"Upstream revision {upstream_rev[:8]} available "
                        f"(local {baseline[:8]})"
                    )

    return PreflightResult(
        ready=ready,
        resolved_executable=resolved_exec,
        resolved_path=resolved_path,
        missing=tuple(missing),
        probed=probed,
        state=state,
        local_revision=local_rev,
        target_revision=target_rev,
        update_reason=update_reason,
    )


def render_prepare_text(
    entry: CatalogEntry,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
) -> str:
    """Expand path templates and rewrite `hf download` to `uvx` when `hf` is not on PATH."""
    rendered = expand_template(entry.prepare.strip(), env)
    if "hf download " in rendered and path_lookup("hf") is None:
        if path_lookup("uvx") is not None:
            rendered = rendered.replace(
                "hf download ", "uvx --from huggingface_hub hf download "
            )
        else:
            rendered += (
                "\n\nNote: `hf` is not on PATH yet. Apply your Nix config "
                "(`./rebuild-darwin.sh` / `./rebuild-nixos.sh`) or install "
                "`huggingface_hub` / `uv`."
            )
    return rendered


def _logical_prepare_lines(text: str) -> list[str]:
    """Join backslash-continued shell lines into single logical command strings."""
    logical: list[str] = []
    buf: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if buf:
                logical.append(" ".join(buf))
                buf = []
            continue
        if stripped.endswith("\\"):
            buf.append(stripped[:-1].strip())
        else:
            buf.append(stripped)
            logical.append(" ".join(buf))
            buf = []
    if buf:
        logical.append(" ".join(buf))
    return logical


def extract_download_steps(
    entry: CatalogEntry,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
) -> list[DownloadStep]:
    """Build safe argument-array download steps for a catalog entry (never shell=True)."""
    if entry.backend == "ollama":
        if not entry.model or not entry.model_store:
            return []
        ollama_bin = resolve_executable(
            entry.executable or "ollama", env=env, path_lookup=path_lookup
        )
        if ollama_bin is None:
            raise ValueError(
                "Cannot download Ollama model: `ollama` executable not found on PATH."
            )
        store = str(Path(expand_template(entry.model_store, env)).expanduser())
        return [
            DownloadStep(
                argv=(ollama_bin, "pull", entry.model),
                mkdir=Path(store),
                env_overrides={"OLLAMA_MODELS": store},
            )
        ]

    if entry.backend == "lm-studio":
        return []

    expanded = expand_template(entry.prepare, env)
    steps: list[DownloadStep] = []
    hf_prefix: tuple[str, ...] | None = None
    for line in _logical_prepare_lines(expanded):
        if not line.startswith("hf download "):
            continue
        tokens = shlex.split(line)
        if len(tokens) < 3 or tokens[0] != "hf" or tokens[1] != "download":
            continue
        if hf_prefix is None:
            hf_bin = path_lookup("hf")
            if hf_bin is not None:
                hf_prefix = (hf_bin,)
            else:
                uvx_bin = path_lookup("uvx")
                if uvx_bin is not None:
                    hf_prefix = (uvx_bin, "--from", "huggingface_hub", "hf")
                else:
                    raise ValueError(
                        "Neither `hf` nor `uvx` was found on PATH. "
                        "Apply your Nix config (`./rebuild-darwin.sh` / `./rebuild-nixos.sh`) "
                        "or install `huggingface_hub` / `uv`."
                    )
        local_dir: Path | None = None
        for idx, token in enumerate(tokens):
            if token == "--local-dir" and idx + 1 < len(tokens):
                local_dir = Path(tokens[idx + 1]).expanduser()
                break
        steps.append(DownloadStep(argv=(*hf_prefix, *tokens[1:]), mkdir=local_dir))
    return steps


def format_prepare_help(
    entry: CatalogEntry,
    status: PreflightResult,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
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
    expanded_prepare = render_prepare_text(entry, env=env, path_lookup=path_lookup)
    for step_line in expanded_prepare.splitlines():
        lines.append(f"  {step_line}" if step_line else "")
    return "\n".join(lines) + "\n"


def _to_absolute_path(value: str, env: Mapping[str, str] | None) -> str:
    return os.path.abspath(str(Path(expand_template(value, env)).expanduser()))


def to_server_config(
    catalog: Catalog,
    *,
    env: Mapping[str, str] | None = None,
    path_lookup: Callable[[str], str | None] = shutil.which,
    model_names: Iterable[str] | None = None,
    public_alias: str | None = None,
    port_override: int | None = None,
) -> dict[str, Any]:
    """Convert catalog entries into the concrete JSON config consumed by server.py."""
    names = list(catalog.models) if model_names is None else list(model_names)
    if public_alias is not None:
        if len(names) != 1:
            raise ValueError("public_alias can only be used with a single model.")
        if not NAME_RE.fullmatch(public_alias) or public_alias in {".", ".."}:
            raise ValueError(f"Invalid public model alias: {public_alias!r}")
    resolved_models: dict[str, dict[str, Any]] = {}
    for name in names:
        if name not in catalog.models:
            raise ValueError(f"Unknown model alias: '{name}'.")
        entry = catalog.models[name]
        exposed_name = public_alias if public_alias is not None else name
        if entry.backend == "ollama" and not OLLAMA_ALIASES.fullmatch(exposed_name):
            raise ValueError(
                f"Public alias '{exposed_name}' for Ollama must match lowercase [a-z0-9][a-z0-9_-]*."
            )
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
                "artifact": _to_absolute_path(entry.artifact, env),
                "contextSize": entry.context_size,
            }
            if entry.speculative is not None:
                if entry.speculative.spec_type is not None:
                    llama_profile["specType"] = entry.speculative.spec_type
                if entry.speculative.draft_artifact is not None:
                    llama_profile["draftArtifact"] = _to_absolute_path(
                        entry.speculative.draft_artifact, env
                    )
                if entry.speculative.draft_max_tokens is not None:
                    llama_profile["draftMaxTokens"] = entry.speculative.draft_max_tokens
            resolved_models[exposed_name] = llama_profile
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
            resolved_models[exposed_name] = {
                "backend": "ollama",
                "executable": executable,
                "modelStore": _to_absolute_path(entry.model_store, env),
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
                profile["tokenFile"] = _to_absolute_path(entry.token_file, env)
            resolved_models[exposed_name] = profile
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
                "artifact": _to_absolute_path(entry.artifact, env),
            }
            if entry.speculative is not None:
                if entry.speculative.draft_artifact is not None:
                    mlx_profile["draftArtifact"] = _to_absolute_path(
                        entry.speculative.draft_artifact, env
                    )
                if entry.speculative.draft_max_tokens is not None:
                    mlx_profile["draftMaxTokens"] = entry.speculative.draft_max_tokens
            resolved_models[exposed_name] = mlx_profile

    return {
        "port": catalog.port if port_override is None else port_override,
        "models": resolved_models,
    }
