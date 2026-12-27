from __future__ import annotations

import http.client
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer

from backend_process import (
    MAX_JSON,
    Cancellation,
    Cancelled,
    StartupError,
    StderrTail,
    Worker,
    format_startup_failure,
)

ENTRY = Path(__file__).with_name("mlx_worker.py").resolve()


@dataclass(frozen=True)
class MLXProfile:
    executable: str
    artifact: Path
    draft_artifact: Path | None = None
    draft_max_tokens: int | None = None


class MLXBackend:
    def __init__(self, runtime: Path) -> None:
        self.runtime = runtime
        self.socket = runtime / "mlx"
        self.workspace: TemporaryDirectory[str] | None = None
        self.worker: Worker | None = None

    def stop(self) -> int | None:
        pid = self.worker.stop() if self.worker is not None else None
        self.worker = None
        self.socket.unlink(missing_ok=True)
        if self.workspace is not None:
            self.workspace.cleanup()
            self.workspace = None
        return pid

    def start(self, name: str, profile: MLXProfile, cancel: Cancellation) -> Worker:
        cancel.check()
        if (
            self.worker
            and self.worker.name == name
            and self.worker.process.poll() is None
        ):
            return self.worker
        try:
            self.stop()
            artifact = profile.artifact.resolve(strict=True)
            if not (artifact / "config.json").is_file():
                raise StartupError
            self.workspace = TemporaryDirectory(prefix="mlx-", dir=self.runtime)
            work = Path(self.workspace.name)
            # MLX-LM uses the request model as a path and echoes it in the response.
            # Give it one local path whose spelling is exactly the public alias.
            (work / name).symlink_to(artifact, target_is_directory=True)
            command = [profile.executable, "-B", str(ENTRY), str(self.socket), name]
            if profile.draft_artifact is not None:
                draft = profile.draft_artifact.resolve(strict=True)
                if not (draft / "config.json").is_file():
                    raise StartupError
                draft_link = "__draft__"
                (work / draft_link).symlink_to(draft, target_is_directory=True)
                command.extend(["--draft-model", draft_link])
                if profile.draft_max_tokens is not None:
                    command.extend(
                        ["--num-draft-tokens", str(profile.draft_max_tokens)]
                    )
            cancel.check()
            env = os.environ | {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            env.pop("MLXLM_USE_MODELSCOPE", None)
            child = subprocess.Popen(
                command,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            self.worker = Worker(name, child, self.socket, stderr=StderrTail(child.stderr))
            self.wait_ready(self.worker, cancel)
            return self.worker
        except Cancelled:
            self.stop()
            raise
        except (
            OSError,
            subprocess.SubprocessError,
            http.client.HTTPException,
            StartupError,
            ValueError,
            RuntimeError,
        ) as exc:
            detail = str(exc) if isinstance(exc, (StartupError, OSError)) else ""
            if not detail and self.worker is not None:
                detail = format_startup_failure(
                    "mlx-lm", self.worker.process, self.worker.stderr
                )
            self.stop()
            raise StartupError(detail) from exc

    @staticmethod
    def wait_ready(worker: Worker, cancel: Cancellation) -> None:
        deadline = time.monotonic() + 180
        # A socket timeout applies to individual reads. Interrupt the socket at
        # the wall-clock deadline, even if the worker has sent part of a reply.
        timer = Timer(deadline - time.monotonic(), cancel.cancel)
        timer.start()
        try:
            MLXBackend.probe_ready(worker, cancel, deadline)
        except Cancelled as exc:
            if time.monotonic() < deadline:
                raise
            raise StartupError from exc
        finally:
            timer.cancel()
            timer.join()
        if time.monotonic() >= deadline:
            raise StartupError

    @staticmethod
    def probe_ready(worker: Worker, cancel: Cancellation, deadline: float) -> None:
        # The MLX-LM inventory lists configured paths before they can be loaded.
        # A one-token completion drives its normal lazy load before we report ready.
        probe = json.dumps(
            {
                "model": worker.name,
                "messages": [{"role": "user", "content": "Reply with OK."}],
                "max_tokens": 1,
            }
        ).encode()
        while (
            remaining := deadline - time.monotonic()
        ) > 0 and worker.process.poll() is None:
            cancel.check()
            try:
                with worker.request(
                    "/v1/chat/completions", cancel, timeout=remaining, body=probe
                ) as response:
                    if response.status != 200:
                        raise StartupError
                    raw = response.read(MAX_JSON + 1)
                    if len(raw) > MAX_JSON:
                        raise StartupError
                    result = json.loads(raw)
                if (
                    not isinstance(result, dict)
                    or result.get("model") != worker.name
                    or not isinstance(choices := result.get("choices"), list)
                    or not choices
                ):
                    raise StartupError
                cancel.check()
                return
            except (FileNotFoundError, ConnectionRefusedError):
                # Before the socket listens, no request has reached the worker.
                cancel.event.wait(min(remaining, 0.05))
        raise StartupError(
            format_startup_failure("mlx-lm", worker.process, worker.stderr)
        )
