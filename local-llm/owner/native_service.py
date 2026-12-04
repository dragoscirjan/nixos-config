"""Bind one explicitly approved native worker to the existing guard and launcher."""

from collections.abc import Mapping
from pathlib import Path

from .fenced_chat import FencedNativeChat
from .llamactl_driver import LlamactlBinding, LlamactlForegroundDriver, options_digest
from .managed import ManagedForegroundAdapter
from .native_admission import DarwinMemoryAdmission
from .native_runtime import RuntimeHost
from .process_evidence import (
    DarwinLocalProcessEvidence,
    PinnedNativeWorker,
    ProcessHost,
)

NATIVE_BACKEND_NAME = "native-worker"


def native_backend_settings(gate_python: Path, gate_script: Path) -> dict[str, object]:
    """Return the dedicated llamactl custom backend settings; do not write/apply them.

    The operator must independently approve the trusted gate interpreter/script and
    protect the dispatcher's config, arguments, management and proxy access.
    """
    if any(
        not p.is_absolute() or any(c in str(p) for c in "{}\0")
        for p in (gate_python, gate_script)
    ):
        raise ValueError("An absolute trusted launch gate is required.")
    return {
        "command": str(gate_python),
        "args": ["-I", "-S", "-B", str(gate_script)],
        "environment": {},
        "health_path": "/owner/live",
        "docker": {"enabled": False},
    }


def native_instance_backend(definition: PinnedNativeWorker) -> dict[str, object]:
    """Exact approved wire arguments before the driver substitutes an operation."""
    if any(c in definition.directory for c in "{}"):
        raise ValueError("Evidence path cannot contain caller-controlled placeholders.")
    return {
        "name": NATIVE_BACKEND_NAME,
        "model": definition.model_id,
        "host": "127.0.0.1",
        "port": definition.port,
        "args": [
            "--directory",
            definition.directory,
            "--port",
            "{port}",
            "--operation",
            "unarmed",
        ],
    }


def native_adapter(
    definition: PinnedNativeWorker,
    instance_name: str,
    approved_options: Mapping[str, object],
    environment: Mapping[str, str],
    admission: DarwinMemoryAdmission,
    *,
    host: ProcessHost | None = None,
    runtime_host: RuntimeHost | None = None,
) -> ManagedForegroundAdapter:
    """The only production-shaped SDK composition; no tuple is enabled by default."""
    if approved_options.get("backend_options") != native_instance_backend(
        definition
    ) or environment.get("LOCAL_LLM_LLAMACTL_PORT") != str(definition.dispatcher.port):
        raise ValueError(
            "Native launcher options do not match the approved definition."
        )
    pin = definition.profile_pin
    evidence = DarwinLocalProcessEvidence(
        Path(definition.directory),
        definition,
        profile_admission=admission.launch,
        host=host,
        runtime_host=runtime_host,
    )
    driver = LlamactlForegroundDriver(
        environment,
        {
            pin: LlamactlBinding(
                instance_name, options_digest(approved_options), operation_fenced=True
            )
        },
        evidence,
    )
    return ManagedForegroundAdapter(
        driver,
        {pin: definition.model_id},
        inference={
            pin: FencedNativeChat(
                definition.port,
                definition.model_id,
                bearer_token_file=definition.api_key_file,
            )
        },
        generation_admission=admission.generation,
    )
