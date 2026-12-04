"""Private foreground SDK worker. Start only via the durable launch gate."""

import importlib
import os
import sys
from collections.abc import Callable, Generator, Iterator
from contextlib import closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import monotonic
from typing import Any

# These modules are in the worker tree verified by the trusted pre-exec gate.
# Direct execution with -I -S never sees site packages or the working directory.
if __package__ in (None, ""):
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from owner.credentials import read_private_inference_key
from owner.native_bridge import NativeBridge, NativeChunk, NativeEngine, NativePrompt
from owner.native_mlx import MLXLMEngine, MLXVLMEngine
from owner.native_runtime import (
    ApprovedRuntime,
    DarwinRuntimeHost,
    RuntimeHost,
    attest_runtime,
    model_verified,
)
from owner.native_vendor import LMStudioMLXLMEngine, LMStudioMLXVLMEngine
from owner.process_evidence import ProcessHost, authorize_native_worker
from owner.process_probe import DarwinHost
from owner.profiles import OwnerError


def _denied() -> OwnerError:
    return OwnerError(
        "unsupported_feature", "The approved native worker tuple could not be verified."
    )


class _VerifiedEngine:
    def __init__(self, engine: NativeEngine, verify: Callable[[], bool]) -> None:
        self._engine = engine
        self._verify = verify
        self._ready = engine.ready is True
        self._check()

    @property
    def ready(self) -> bool:
        if self._ready and (
            self._engine.ready is not True or self._verify() is not True
        ):
            self._ready = False
        return self._ready

    def _check(self) -> None:
        if not self.ready:
            raise _denied()

    def prepare(self, payload: dict) -> NativePrompt:
        self._check()
        try:
            return self._engine.prepare(payload)
        finally:
            self._check()

    def stream(
        self, prompt: NativePrompt, maximum: int
    ) -> Generator[NativeChunk, None, None]:
        self._check()
        with closing(self._engine.stream(prompt, maximum)) as stream:
            for chunk in stream:
                self._check()
                yield chunk

    def synchronize(self) -> None:
        self._engine.synchronize()
        self._check()


def _restrict_imports(
    approved: ApprovedRuntime, host: RuntimeHost, roots: tuple[str, ...]
) -> Callable[[], bool]:
    frozen_finders = tuple(sys.meta_path)
    frozen_hooks = tuple(sys.path_hooks)

    def unchanged() -> bool:
        return (
            tuple(sys.path) == roots
            and tuple(sys.meta_path) == frozen_finders
            and tuple(sys.path_hooks) == frozen_hooks
        )

    def audit(event: str, args: tuple[object, ...]) -> None:
        if event == "import":
            if not unchanged():
                raise _denied()
            if (
                len(args) > 1
                and args[1] is not None
                and (
                    not isinstance(args[1], str)
                    or not approved.allows_image(Path(args[1]), host)
                )
            ):
                raise _denied()
        elif event == "ctypes.dlopen" and args and args[0] is not None:
            if not isinstance(args[0], str) or not approved.allows_image(
                Path(args[0]), host
            ):
                raise _denied()

    sys.addaudithook(audit)
    return unchanged


@contextmanager
def open_worker(
    directory: Path,
    operation_id: str,
    port: int,
    definition_sha256: str,
    *,
    pid: int,
    host: ProcessHost,
    runtime_host: RuntimeHost,
    module_loader: Callable[[str], Any] = importlib.import_module,
    restrict_process: bool = False,
) -> Iterator[ThreadingHTTPServer]:
    """Authorize, validate, load, then bind. Never report readiness during load."""

    def authorize():
        return authorize_native_worker(
            directory,
            operation_id,
            port,
            definition_sha256,
            pid=pid,
            host=host,
            deadline=monotonic() + 5,
        )

    definition, handle = authorize()
    runtime = definition.runtime
    key = read_private_inference_key(definition.api_key_file, monotonic() + 5)

    # The pre-exec gate and the worker independently verify the real closure.
    approved = attest_runtime(runtime, monotonic() + 120, host=runtime_host)
    if approved is None or not model_verified(
        definition.model, monotonic() + 600, host=runtime_host
    ):
        raise _denied()
    unchanged = (
        _restrict_imports(approved, runtime_host, runtime.import_roots)
        if restrict_process
        else None
    )

    def verify() -> bool:
        return (unchanged is None or unchanged()) and approved.loaded(runtime_host)

    authorize()
    args = (definition.model.path, definition.template_sha256)
    if runtime.contract == "reference/mlx-lm":
        engine = MLXLMEngine(
            *args, runtime_verified=verify, module_loader=module_loader
        )
    elif runtime.contract == LMStudioMLXLMEngine.sdk_contract:
        engine = LMStudioMLXLMEngine(
            *args, runtime_verified=verify, module_loader=module_loader
        )
    elif (
        definition.template_target is not None
        and runtime.contract == "reference/mlx-vlm"
    ):
        engine = MLXVLMEngine(
            *args,
            template_target=definition.template_target,
            runtime_verified=verify,
            module_loader=module_loader,
        )
    elif (
        definition.template_target is not None
        and runtime.contract == LMStudioMLXVLMEngine.sdk_contract
    ):
        engine = LMStudioMLXVLMEngine(
            *args,
            template_target=definition.template_target,
            runtime_verified=verify,
            module_loader=module_loader,
        )
    else:
        raise _denied()
    if engine.ready is not True or authorize() != (definition, handle):
        raise _denied()
    bridge = NativeBridge(
        handle,
        definition.model_id,
        key,
        _VerifiedEngine(engine, verify),
        context_tokens=definition.context_size,
        output_tokens=definition.output_size,
        request_seconds=definition.request_ms / 1000,
        dispatcher_health=True,
    )
    with bridge.server(port) as server:
        yield server


def main() -> int:
    try:
        args = sys.argv[1:]
        if (
            len(args) != 8
            or args[::2] != ["--directory", "--definition", "--port", "--operation"]
            or not sys.flags.isolated
            or not sys.flags.no_site
            or not sys.flags.dont_write_bytecode
            or sys.implementation.name != "cpython"
            or not args[5].isascii()
            or not args[5].isdigit()
            or len(args[5]) > 5
            or os.getcwd() != "/"
        ):
            raise _denied()
        directory, digest, port, operation = (
            Path(args[1]),
            args[3],
            int(args[5]),
            args[7],
        )
        host = DarwinHost()
        definition, _ = authorize_native_worker(
            directory,
            operation,
            port,
            digest,
            pid=os.getpid(),
            host=host,
            deadline=monotonic() + 5,
        )
        runtime = definition.runtime
        if (
            str(runtime.interpreter) != sys.executable
            or sys.prefix != runtime.python.path
            or sys.base_prefix != runtime.python.path
            or ".".join(map(str, sys.version_info[:3])) != runtime.python_version
            or sys.version_info.releaselevel != "final"
            or Path(__file__) != runtime.script
        ):
            raise _denied()
        sys.path[:] = runtime.import_roots
        with open_worker(
            directory,
            operation,
            port,
            digest,
            pid=os.getpid(),
            host=host,
            runtime_host=DarwinRuntimeHost(),
            restrict_process=True,
        ) as worker:
            worker.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        return 0
    except BaseException:
        # Includes SDK-raised SystemExit: no raw exception or path on stderr.
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
