from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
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

ALIASES = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
MODEL_IDS = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}:[a-z0-9][a-z0-9_.-]{0,63}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MODEL_LIBRARY = Path("manifests/registry.ollama.ai/library")
PARAMS = "application/vnd.ollama.image.params"


@dataclass(frozen=True)
class OllamaProfile:
    executable: str
    store: Path
    model: str
    context_size: int


class ModelUnavailable(StartupError):
    pass


class UnloadUnconfirmed(OSError):
    pass


def read_metadata(path: Path) -> bytes:
    with path.open("rb") as file:
        data = file.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise ValueError("Ollama metadata exceeds the configured limit.")
    return data


def local_files(
    profile: OllamaProfile,
) -> tuple[bytes, tuple[Path, ...], tuple[str, bytes] | None]:
    name, tag = profile.model.split(":")
    try:
        manifests = (profile.store / MODEL_LIBRARY).resolve(strict=True)
        manifest = (manifests / name / tag).resolve(strict=True)
        if not manifest.is_relative_to(manifests) or not manifest.is_file():
            raise ValueError("Not a local library manifest.")
        data = read_metadata(manifest)
        metadata = json.loads(data)
        layers = metadata["layers"]
        if not any(
            layer.get("mediaType") == "application/vnd.ollama.image.model"
            for layer in layers
        ):
            raise ValueError("Expected local model weights.")
        blobs_dir = (profile.store / "blobs").resolve(strict=True)
        blobs = []
        for entry in [metadata["config"], *layers]:
            digest = entry["digest"]
            if not DIGEST.fullmatch(digest):
                raise ValueError("Expected a SHA-256 blob name.")
            blob = blobs_dir / digest.replace(":", "-")
            if (
                not blob.resolve(strict=True).is_relative_to(blobs_dir)
                or not blob.is_file()
            ):
                raise ValueError("Not a local model blob.")
            blobs.append(blob)
        metadata_config = json.loads(read_metadata(blobs[0]))
        if metadata_config.get("remote_host") or metadata_config.get("remote_model"):
            raise ValueError("Cloud models are not supported.")
        context_layer = None
        for index, (layer, blob) in enumerate(zip(layers, blobs[1:], strict=True)):
            if layer.get("mediaType") == PARAMS:
                options = json.loads(read_metadata(blob))
                if not isinstance(options, dict):
                    raise ValueError("Invalid Ollama model parameters.")
                if "num_ctx" in options:
                    context_layer = index, options
        if context_layer is not None:
            index, options = context_layer
            context = options["num_ctx"]
            if type(context) is not int or context != profile.context_size:
                # Ollama applies model options after daemon defaults. Change only the staged
                # parameters, so OpenAI chat and native preload use the same context.
                options["num_ctx"] = profile.context_size
                parameters = json.dumps(options).encode()
                digest = hashlib.sha256(parameters).hexdigest()
                layers[index] = {
                    **layers[index],
                    "digest": f"sha256:{digest}",
                    "size": len(parameters),
                }
                return (
                    json.dumps(metadata).encode(),
                    tuple(blobs),
                    (f"sha256-{digest}", parameters),
                )
        return data, tuple(blobs), None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ModelUnavailable from exc


def provider_json(
    worker: Worker, path: str, cancel: Cancellation, *, data=None, timeout: float = 2
) -> dict:
    body = json.dumps(data).encode() if data is not None else None
    with worker.request(path, cancel, timeout=timeout, body=body) as response:
        raw = response.read(MAX_JSON + 1)
        if response.status != 200 or len(raw) > MAX_JSON:
            raise OSError("Ollama did not complete the requested operation.")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Invalid Ollama response.")
    return value


def list_models(
    worker: Worker, path: str, cancel: Cancellation, *, timeout: float = 2
) -> list[dict]:
    models = provider_json(worker, path, cancel, timeout=timeout).get("models")
    if not isinstance(models, list) or not all(
        isinstance(item, dict) for item in models
    ):
        raise ValueError("Invalid Ollama model inventory.")
    return models


class OllamaBackend:
    def __init__(self, runtime: Path) -> None:
        self.home = runtime / "ollama"
        self.worker: Worker | None = None

    def start(self, name: str, profile: OllamaProfile, cancel: Cancellation) -> Worker:
        cancel.check()
        if (
            self.worker
            and self.worker.name == name
            and self.worker.process.poll() is None
        ):
            return self.worker
        manifest, blobs, override = local_files(profile)
        self.stop()
        try:
            store = self.home / "models"
            staged = store / MODEL_LIBRARY / name / "latest"
            staged.parent.mkdir(parents=True)
            staged.write_bytes(manifest)
            staged_blobs = store / "blobs"
            staged_blobs.mkdir()
            if override is not None:
                filename, data = override
                with (staged_blobs / filename).open("xb") as file:
                    file.write(data)
            for blob in set(blobs):
                if override is None or blob.name != override[0]:
                    (staged_blobs / blob.name).symlink_to(blob)
            port = available_port()
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("OLLAMA_")
            }
            env.update(
                {
                    "HOME": str(self.home),
                    "OLLAMA_MODELS": str(store),
                    "OLLAMA_HOST": f"{LOOPBACK}:{port}",
                    "OLLAMA_NO_CLOUD": "1",
                    "OLLAMA_NOPRUNE": "1",
                    "OLLAMA_KEEP_ALIVE": "-1",
                    "OLLAMA_CONTEXT_LENGTH": str(profile.context_size),
                    "OLLAMA_NUM_PARALLEL": "1",
                    "OLLAMA_MAX_LOADED_MODELS": "1",
                }
            )
            cancel.check()
            process = subprocess.Popen(
                [profile.executable, "serve"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            self.worker = Worker(name, process, port, stderr=StderrTail(process.stderr))
            digest = hashlib.sha256(manifest).hexdigest()
            self.load(self.worker, digest, profile.context_size, cancel)
            return self.worker
        except (
            Cancelled,
            StartupError,
            OSError,
            ValueError,
            http.client.HTTPException,
            subprocess.SubprocessError,
        ) as exc:
            detail = str(exc) if isinstance(exc, (StartupError, OSError)) else ""
            if not detail and self.worker is not None:
                detail = format_startup_failure(
                    "ollama", self.worker.process, self.worker.stderr
                )
            self.release()
            cancel.check()
            raise StartupError(detail) from exc

    @staticmethod
    def load(
        worker: Worker, digest: str, context_size: int, cancel: Cancellation
    ) -> None:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline and worker.process.poll() is None:
            cancel.check()
            try:
                tags = list_models(worker, "/api/tags", cancel)
            except (OSError, http.client.HTTPException):
                cancel.event.wait(0.2)
                continue
            if (
                len(tags) != 1
                or tags[0].get("name") != f"{worker.name}:latest"
                or tags[0].get("digest") != digest
            ):
                raise StartupError
            loaded = provider_json(
                worker,
                "/api/generate",
                cancel,
                data={
                    "model": worker.name,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": -1,
                    "options": {"num_ctx": context_size},
                },
                timeout=max(0.1, deadline - time.monotonic()),
            )
            if loaded.get("done") is not True or loaded.get("done_reason") != "load":
                raise StartupError
            running = list_models(worker, "/api/ps", cancel)
            if len(running) != 1 or running[0].get("digest") != digest:
                raise StartupError
            return
        raise StartupError(
            format_startup_failure("ollama", worker.process, worker.stderr)
        )

    @staticmethod
    def confirm_unload(worker: Worker) -> None:
        cancel = Cancellation()
        try:
            if not list_models(worker, "/api/ps", cancel):
                return  # The previous stop may have unloaded it even if we lost the reply.
        except (OSError, ValueError, http.client.HTTPException):
            pass  # A failed inventory cannot establish absence.

        try:
            unloaded = provider_json(
                worker,
                "/api/generate",
                cancel,
                data={
                    "model": worker.name,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": 0,
                },
            )
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise UnloadUnconfirmed from exc
        if unloaded.get("done") is not True or unloaded.get("done_reason") != "unload":
            raise UnloadUnconfirmed

        deadline = time.monotonic() + 6
        while (
            worker.process.poll() is None
            and (remaining := deadline - time.monotonic()) > 0
        ):
            try:
                if not list_models(
                    worker, "/api/ps", cancel, timeout=min(remaining, 2)
                ):
                    return
            except (OSError, ValueError, http.client.HTTPException):
                # Ollama 0.31.1 can fail this poll while a runner is unloading.
                pass
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        raise UnloadUnconfirmed

    def stop(self) -> int | None:
        worker = self.worker
        if worker is None:
            return None
        if worker.process.poll() is None:
            self.confirm_unload(worker)
        self.release()
        return worker.process.pid

    def shutdown(self) -> None:
        try:
            self.stop()
        except UnloadUnconfirmed:
            self.release()  # Final server teardown must reap the owned process.

    def release(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self.worker = None
        if self.home.exists():
            shutil.rmtree(self.home)
