from __future__ import annotations

import http.client
import json
import os
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from backend_process import (
    LOOPBACK,
    MAX_JSON,
    Cancellation,
    Cancelled,
    StartupError,
    StderrTail,
    Worker,
    available_port,
    format_startup_failure,
)


SPEC_TYPES = frozenset(
    {
        "draft-simple",
        "draft-eagle3",
        "draft-mtp",
        "draft-dflash",
        "draft-dflash2",
        "draft-dspark",
        "ngram-simple",
        "ngram-map-k",
        "ngram-map-k4v",
        "ngram-mod",
        "ngram-cache",
    }
)
DRAFT_REQUIRED_SPEC_TYPES = frozenset(
    {"draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash", "draft-dflash2"}
)


def validate_speculative(
    spec_type: object,
    draft_artifact: object,
    draft_max_tokens: object,
    *,
    require_absolute_draft: bool = False,
) -> tuple[str | None, str | None, int | None]:
    """Validate llama.cpp speculative decoding options and apply default specType."""
    if draft_artifact is not None:
        if (
            not isinstance(draft_artifact, str)
            or not draft_artifact.strip()
            or "\0" in draft_artifact
        ):
            raise ValueError("llama.cpp draftArtifact must be a non-empty path.")
        if require_absolute_draft and not Path(draft_artifact).is_absolute():
            raise ValueError("llama.cpp draftArtifact must be an absolute path.")

    resolved_type: str | None
    if spec_type is None:
        resolved_type = "draft-simple" if draft_artifact is not None else None
    elif isinstance(spec_type, str) and spec_type in SPEC_TYPES:
        resolved_type = spec_type
    else:
        raise ValueError(f"Unsupported llama.cpp specType '{spec_type}'.")

    if resolved_type in DRAFT_REQUIRED_SPEC_TYPES and draft_artifact is None:
        raise ValueError(
            f"llama.cpp specType '{resolved_type}' requires draftArtifact."
        )
    if (
        resolved_type is not None
        and resolved_type.startswith("ngram-")
        and draft_artifact is not None
    ):
        raise ValueError(
            f"llama.cpp specType '{resolved_type}' does not use a draftArtifact."
        )

    if draft_max_tokens is not None and (
        type(draft_max_tokens) is not int or not 1 <= draft_max_tokens <= 64
    ):
        raise ValueError("draftMaxTokens must be an integer between 1 and 64.")

    return resolved_type, draft_artifact, draft_max_tokens


@dataclass(frozen=True)
class Profile:
    executable: str
    artifact: str
    context_size: int
    spec_type: str | None = None
    draft_artifact: str | None = None
    draft_max_tokens: int | None = None


class LlamaBackend:
    def __init__(self, runtime: Path) -> None:
        self.key_file = runtime / "key"
        self.worker: Worker | None = None

    def stop(self) -> int | None:
        if self.worker is None:
            return None
        pid = self.worker.stop()
        self.worker = None
        self.key_file.unlink(missing_ok=True)
        return pid

    def start(self, name: str, profile: Profile, cancel: Cancellation) -> Worker:
        cancel.check()
        if (
            self.worker
            and self.worker.name == name
            and self.worker.process.poll() is None
        ):
            return self.worker
        try:
            self.stop()
            port = available_port()
            cancel.check()
            key = secrets.token_hex(32)
            with os.fdopen(
                os.open(self.key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
            ) as file:
                file.write(key + "\n")
            command = [
                profile.executable,
                "--host",
                LOOPBACK,
                "--port",
                str(port),
                "--model",
                profile.artifact,
                "--alias",
                name,
                "--ctx-size",
                str(profile.context_size),
                "--parallel",
                "1",
                "--api-key-file",
                str(self.key_file),
                "--no-webui",
            ]
            if profile.spec_type is not None:
                command.extend(["--spec-type", profile.spec_type])
            if profile.draft_artifact is not None:
                command.extend(["--spec-draft-model", profile.draft_artifact])
            if profile.draft_max_tokens is not None:
                command.extend(["--spec-draft-n-max", str(profile.draft_max_tokens)])
            process = subprocess.Popen(
                command,
                env={
                    key: value
                    for key, value in os.environ.items()
                    if not key.startswith("LLAMA_ARG_")
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            self.worker = Worker(name, process, port, key, StderrTail(process.stderr))
            self.wait_ready(self.worker, cancel)
            return self.worker
        except (Cancelled, StartupError, OSError, subprocess.SubprocessError) as exc:
            self.stop()
            self.key_file.unlink(missing_ok=True)
            if isinstance(exc, Cancelled):
                raise
            if isinstance(exc, StartupError) and str(exc):
                raise
            raise StartupError(str(exc) if isinstance(exc, OSError) else "") from exc

    @staticmethod
    def wait_ready(worker: Worker, cancel: Cancellation) -> None:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline and worker.process.poll() is None:
            cancel.check()
            try:
                with worker.request("/health", cancel, timeout=1) as health:
                    healthy = health.status == 200
                if healthy:
                    with worker.request("/v1/models", cancel, timeout=1) as response:
                        if response.status == 200:
                            body = response.read(MAX_JSON + 1)
                            catalog = (
                                json.loads(body) if len(body) <= MAX_JSON else None
                            )
                            entries = (
                                catalog.get("data")
                                if isinstance(catalog, dict)
                                else None
                            )
                            if (
                                isinstance(entries, list)
                                and len(entries) == 1
                                and isinstance(entries[0], dict)
                                and entries[0].get("id") == worker.name
                            ):
                                cancel.check()
                                return
            except (OSError, http.client.HTTPException, ValueError):
                pass
            cancel.event.wait(0.2)
        raise StartupError(
            format_startup_failure("llama-server", worker.process, worker.stderr)
        )
