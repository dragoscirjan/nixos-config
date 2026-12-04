"""Pinned native SDK bindings; importing this module never imports MLX.

Construct engines only in an approved owned native process. The foreground entrypoint
supplies the runtime verifier; weightless conformance injects the SDK boundary.
"""

import importlib
import os
import re
from collections.abc import Callable, Generator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from .native_bridge import NativeChunk, NativePrompt
from .profiles import MAX_JSON_BYTES, OwnerError, decode_json

MLX_LM_SOURCE = "2d4df8d94a80c0f9f8794e54fafee08728b04fc6"
MLX_VLM_SOURCE = "22592742ba2b9c56acd37982e0dacd5f61b662ee"


def _unsupported() -> OwnerError:
    return OwnerError(
        "unsupported_feature", "The native runtime tuple is not qualified."
    )


def _require_metal(mx: Any) -> None:
    if mx.metal.is_available() is not True or mx.default_device() != mx.gpu:
        raise _unsupported()


def _runtime_path(
    model_path: str, template_sha256: str, runtime_verified: Callable[[], bool]
) -> Path:
    path = Path(model_path)
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or not path.is_dir()
        or not (path / "config.json").is_file()
        or re.fullmatch(r"[a-f0-9]{64}", template_sha256) is None
        or os.environ.get("HF_HUB_OFFLINE") != "1"
        or os.environ.get("TRANSFORMERS_OFFLINE") != "1"
        or runtime_verified() is not True
    ):
        raise _unsupported()
    return path


def _verify_template(template: object, digest: str) -> None:
    if (
        not isinstance(template, str)
        or not 0 < len(template) <= MAX_JSON_BYTES
        or sha256(template.encode("utf-8")).hexdigest() != digest
    ):
        raise _unsupported()


class MLXLMEngine:
    """Target-only text binding for the inspected MLX-LM SDK, not its HTTP API."""

    def __init__(
        self,
        model_path: str,
        template_sha256: str,
        *,
        runtime_verified: Callable[[], bool],
        module_loader: Callable[[str], Any] = importlib.import_module,
    ):
        self.ready = False
        self._inflight = None
        self._template_sha256 = template_sha256
        path = _runtime_path(model_path, template_sha256, runtime_verified)
        self._mx = module_loader("mlx.core")
        _require_metal(self._mx)
        loader = module_loader("mlx_lm.utils")
        self._generation = module_loader("mlx_lm.generate")
        self._model, self._tokenizer = loader.load(
            str(path),
            tokenizer_config={"local_files_only": True, "trust_remote_code": False},
            lazy=False,
            trust_remote_code=False,
        )
        self._verify_renderer()
        # load(lazy=False) evaluates the model parameters; finish that native
        # default-stream work before reporting target readiness.
        self._mx.synchronize()
        self.ready = True

    def _native_generate(self, prompt: NativePrompt, maximum: int) -> Any:
        return self._generation.stream_generate(
            self._model,
            self._tokenizer,
            prompt.value,
            max_tokens=maximum,
            draft_model=None,
            stream=self._generation.generation_stream,
        )

    def _verify_renderer(self) -> None:
        # Both pinned TokenizerWrapper implementations prefer this Python
        # override to the exposed Jinja text. No override is approved here.
        if getattr(self._tokenizer, "_chat_template", object()) is not None:
            raise _unsupported()
        _verify_template(self._tokenizer.chat_template, self._template_sha256)

    def prepare(self, payload: dict) -> NativePrompt:
        self._verify_renderer()
        tokens = self._tokenizer.apply_chat_template(
            payload["messages"], tokenize=True, add_generation_prompt=True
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
        if self._inflight is not None:
            raise _unsupported()
        native = self._native_generate(prompt, maximum)
        self._inflight = native
        try:
            for row in native:
                yield NativeChunk(row.text, row.generation_tokens, row.finish_reason)
        finally:
            # Do not clear the marker if native close fails: synchronize must
            # then refuse idle proof even if a GPU queue happens to be empty.
            native.close()
            self._inflight = None

    def synchronize(self) -> None:
        if self._inflight is not None:
            raise _unsupported()
        # stream_generate runs on this explicit non-default SDK stream. Merely
        # synchronizing the default stream cannot establish request completion.
        self._mx.synchronize(self._generation.generation_stream)


@dataclass(frozen=True, slots=True)
class _VLMInput:
    prompt: str
    identifiers: object
    mask: object
    extras: dict


class MLXVLMEngine:
    """Target-only autoregressive text using the distinct VLM native pipeline.

    Vision/audio/video and diffusion generation are explicitly unsupported here.
    A template target is pinned rather than accepting the SDK helper's silent
    missing-template/plain-prompt fallback.
    """

    def __init__(
        self,
        model_path: str,
        template_sha256: str,
        *,
        template_target: str,
        runtime_verified: Callable[[], bool],
        module_loader: Callable[[str], Any] = importlib.import_module,
    ):
        self.ready = False
        self._inflight = None
        if template_target not in ("processor", "tokenizer"):
            raise _unsupported()
        path = _runtime_path(model_path, template_sha256, runtime_verified)
        tokenizer_config = path / "tokenizer_config.json"
        if tokenizer_config.exists():
            with tokenizer_config.open("rb") as source:
                config = decode_json(source.read(MAX_JSON_BYTES + 1))
            if not isinstance(config, dict) or config.get("auto_map"):
                raise _unsupported()
        self._mx = module_loader("mlx.core")
        _require_metal(self._mx)
        loader = module_loader("mlx_vlm.utils")
        self._format = module_loader("mlx_vlm.prompt_utils")
        self._dispatch = module_loader("mlx_vlm.generate.dispatch")
        self._common = module_loader("mlx_vlm.generate.common")
        self._model, self._processor = loader.load(
            str(path),
            lazy=False,
            strict=True,
            trust_remote_code=False,
            local_files_only=True,
        )
        self._template = (
            self._processor
            if template_target == "processor"
            else self._processor.tokenizer
        )
        template = self._template.chat_template
        _verify_template(template, template_sha256)
        if self._dispatch.is_diffusion_model(self._model, {}):
            raise _unsupported()
        self._mx.synchronize()
        self.ready = True

    def _prepared_inputs(self, rendered: str) -> tuple[Any, Any, Any, dict]:
        return self._dispatch._prepare_generation_inputs(
            self._model, self._processor, rendered, None, None, None, {}
        )

    def prepare(self, payload: dict) -> NativePrompt:
        try:
            return self._prepare(payload)
        finally:
            # prepare_inputs may enqueue MLX work on this HTTP thread's default
            # stream, independently of the SDK's generation stream.
            try:
                self._mx.synchronize()
            except BaseException:
                self.ready = False
                raise

    def _prepare(self, payload: dict) -> NativePrompt:
        messages = self._format.apply_chat_template(
            self._processor,
            self._model.config,
            payload["messages"],
            add_generation_prompt=True,
            return_messages=True,
            num_images=0,
            num_audios=0,
        )
        if not isinstance(messages, list):
            raise _unsupported()
        rendered = self._template.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        if not isinstance(rendered, str) or len(rendered) > MAX_JSON_BYTES:
            raise _unsupported()
        identifiers, pixels, mask, extras = self._prepared_inputs(rendered)
        shape = identifiers.shape
        if (
            len(shape) != 2
            or shape[0] != 1
            or type(shape[1]) is not int
            or shape[1] <= 0
            or pixels is not None
            or not isinstance(extras, dict)
            or set(extras)
            & {
                "model",
                "processor",
                "prompt",
                "image",
                "audio",
                "video",
                "input_ids",
                "pixel_values",
                "mask",
                "max_tokens",
                "draft_model",
            }
        ):
            raise _unsupported()
        return NativePrompt(shape[1], _VLMInput(rendered, identifiers, mask, extras))

    def stream(
        self, prompt: NativePrompt, maximum: int
    ) -> Generator[NativeChunk, None, None]:
        if self._inflight is not None or not isinstance(prompt.value, _VLMInput):
            raise _unsupported()
        value = prompt.value
        native = self._dispatch.stream_generate(
            self._model,
            self._processor,
            value.prompt,
            image=None,
            audio=None,
            video=None,
            max_tokens=maximum,
            draft_model=None,
            input_ids=value.identifiers,
            pixel_values=None,
            mask=value.mask,
            **value.extras,
        )
        self._inflight = native
        try:
            for row in native:
                yield NativeChunk(row.text, row.generation_tokens, row.finish_reason)
        finally:
            native.close()
            self._inflight = None

    def synchronize(self) -> None:
        if self._inflight is not None:
            raise _unsupported()
        self._mx.synchronize(self._common.generation_stream)
