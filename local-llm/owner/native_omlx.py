"""Pinned oMLX single-engine SDK binding, not its retained multi-model pool.

No native package is imported at module import time. The SDK's event loop and
its actual GPU executor remain distinct from the private HTTP handler threads.
"""

import asyncio
import importlib
from collections.abc import Callable, Generator
from threading import Thread
from time import monotonic
from typing import Any, Coroutine
from uuid import uuid4

from .native_bridge import NativeChunk, NativePrompt
from .native_mlx import _require_metal, _runtime_path, _unsupported, _verify_template

OMLX_SOURCE = "9d0f474bcb698d123c9eafdae683d613a58ebcd2"


class OMLXEngine:
    """One fixed native engine. Pools, drafts, offload and media are unsupported."""

    def __init__(
        self,
        model_path: str,
        template_sha256: str,
        *,
        runtime_verified: Callable[[], bool],
        module_loader: Callable[[str], Any] = importlib.import_module,
        operation_seconds: float = 30,
    ):
        path = _runtime_path(model_path, template_sha256, runtime_verified)
        if not 0 < operation_seconds <= 600:
            raise _unsupported()
        self._mx = module_loader("mlx.core")
        _require_metal(self._mx)
        sdk = module_loader("omlx.engine.batched")
        self._seconds = operation_seconds
        self._closed = False
        self._native: Any = None
        self._sdk: Any = None
        self._core: Any = None
        self._known_ids: set[str] = set()
        self._loop = asyncio.new_event_loop()
        self._loop.set_exception_handler(lambda loop, context: None)
        self._thread = Thread(target=self._run, name="native-omlx-control", daemon=True)
        self._thread.start()

        async def start():
            self._sdk = sdk.BatchedEngine(
                model_name=str(path),
                trust_remote_code=False,
                stream_interval=1,
                model_settings=None,
                prefill_eviction_callback=None,
            )
            await self._sdk.start()
            self._core = self._sdk._engine.engine
            _verify_template(self._sdk.tokenizer.chat_template, template_sha256)
            if not callable(getattr(self._sdk.tokenizer, "apply_chat_template", None)):
                raise _unsupported()
            await self._barrier()

        try:
            self._call(start())
        except BaseException as error:
            self._closed = True
            try:
                if self._sdk is not None:
                    self._call(self._sdk.stop())
            except BaseException:
                error.add_note("Native SDK teardown could not be verified.")
            finally:
                self._loop.call_soon_threadsafe(self._loop.stop)
                self._thread.join(self._seconds)
                if self._thread.is_alive():
                    error.add_note(
                        "Native control loop shutdown could not be verified."
                    )
            raise

    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            self._loop.close()

    def _call(self, coroutine: Coroutine[Any, Any, Any]) -> Any:
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        try:
            return future.result(timeout=self._seconds)
        except TimeoutError:
            future.cancel()
            raise

    @property
    def ready(self) -> bool:
        return (
            not self._closed
            and self._thread.is_alive()
            and self._sdk is not None
            and self._sdk._loaded is True
            and self._core is not None
            and self._core._running is True
            and self._core._closed is False
        )

    def prepare(self, payload: dict) -> NativePrompt:
        if not self.ready:
            raise _unsupported()
        tokens = self._call(
            self._sdk.tokenize_chat(
                payload["messages"], tools=None, add_generation_prompt=True
            )
        )
        if (
            not isinstance(tokens, list)
            or not tokens
            or any(type(token) is not int or token < 0 for token in tokens)
        ):
            raise _unsupported()
        return NativePrompt(len(tokens), tokens)

    def stream(
        self, prompt: NativePrompt, maximum: int
    ) -> Generator[NativeChunk, None, None]:
        if not self.ready or self._native is not None or len(self._known_ids) >= 512:
            raise _unsupported()
        self.synchronize()
        request_id = "owner-" + uuid4().hex
        self._known_ids.add(request_id)

        async def create():
            return self._sdk.stream_generate(
                prompt.value, max_tokens=maximum, _request_id=request_id
            )

        native = self._call(create())
        self._native = native
        try:
            while True:
                try:
                    row = self._call(anext(native))
                except StopAsyncIteration:
                    break
                if type(row.finished) is not bool or row.tool_calls:
                    raise _unsupported()
                yield NativeChunk(
                    row.new_text,
                    row.completion_tokens,
                    row.finish_reason if row.finished else None,
                )
        finally:
            # aclose must acknowledge the exact async generator. A timed-out
            # anext may still be unwinding; never clear its marker on failure.
            self._call(native.aclose())
            self._native = None

    async def _barrier(self) -> None:
        deadline = monotonic() + self._seconds
        loop = asyncio.get_running_loop()

        def fence():
            if not self.ready:
                raise _unsupported()
            core = self._core
            scheduler = core.scheduler
            if (
                set(scheduler.requests) - self._known_ids
                or set(core._output_collectors) - self._known_ids
            ):
                raise _unsupported()
            # Collector disappearance is not completion: oMLX defers aborts,
            # async removals and Metal cache work to later scheduler steps.
            if core._output_collectors or scheduler.has_requests():
                return False
            _require_metal(self._mx)
            self._mx.synchronize(scheduler._stream)
            self._mx.synchronize()
            return not core._output_collectors and not scheduler.has_requests()

        while monotonic() < deadline:
            # This is the engine's own single-worker executor, not the global
            # loader executor, the HTTP thread, or a guessed default stream.
            if await loop.run_in_executor(self._core._mlx_executor, fence):
                return
            await asyncio.sleep(min(0.01, max(0, deadline - monotonic())))
        raise _unsupported()

    def synchronize(self) -> None:
        if self._native is not None:
            raise _unsupported()
        self._call(self._barrier())

    def close(self) -> None:
        """Owned process teardown only; not a provider/model lifecycle HTTP API."""
        if self._closed:
            return
        self._closed = True
        try:
            self._call(self._sdk.stop())
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(self._seconds)
