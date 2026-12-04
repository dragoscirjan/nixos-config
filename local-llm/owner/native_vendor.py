"""Explicit SDK contracts reviewed in LM Studio's vendor release @33.

These classes do not execute the app, its wrappers or its post-install scripts.
They do not automatically replace the reference bindings when an API is absent.
The required runtime verifier must bind the complete dependency closure and this
specific contract; package version labels and these reference hashes alone are
not qualification or permission to execute a runtime.
"""

from typing import Any

from .native_bridge import NativePrompt
from .native_mlx import MLXLMEngine, MLXVLMEngine, _unsupported

LMSTUDIO_33_SOURCES = (
    (
        "mlx_lm/generate.py",
        "35f77a8daacfd8a721236f7246406dd757f6947a4649dd54d2a59550c0f2bd15",
    ),
    (
        "mlx_lm/utils.py",
        "1ce7267784670a8a70db927ca33a594d400941517fbbaf914a7f780a0c04977d",
    ),
    (
        "mlx_vlm/generate/dispatch.py",
        "95b1c7f1c219b20623f398dd262c18a13c5acb8862828471f6256ae59be241d5",
    ),
    (
        "mlx_vlm/generate/common.py",
        "7688f65bf4ccb9ee5516b8ec03da167458b4145ac45ead733a5d41cf904d0d18",
    ),
    (
        "mlx_vlm/prompt_utils.py",
        "9619e69eb031047c07cf8de3ea5c3ed51b2b7ba6e4c95c30f44f05bfb5983dfd",
    ),
    (
        "mlx_vlm/utils.py",
        "9fb8dbc2834074cdafc9b9580efa5f247c3aba3a1fa99f4ff995d202f26bb237",
    ),
)


class LMStudioMLXLMEngine(MLXLMEngine):
    """MLX-LM 0.31.3 as installed in app-mlx-generate-mac26-arm64@33."""

    sdk_contract = "lmstudio-vendor33/mlx-lm"

    def _native_generate(self, prompt: NativePrompt, maximum: int) -> Any:
        # This version forwards extra kwargs to generate_step, which does not
        # accept stream. Its native generator uses the module generation_stream;
        # inherited close/synchronize still fences that exact native stream.
        return self._generation.stream_generate(
            self._model,
            self._tokenizer,
            prompt.value,
            max_tokens=maximum,
            draft_model=None,
        )


class LMStudioMLXVLMEngine(MLXVLMEngine):
    """MLX-VLM 0.6.5 native input-preparation contract in vendor release @33."""

    sdk_contract = "lmstudio-vendor33/mlx-vlm"

    def _prepared_inputs(self, rendered: str) -> tuple[Any, Any, Any, dict]:
        # These are the installed dispatcher's own text-input flags. Delegate
        # tokenization/tensor creation to its native prepare_inputs, then retain
        # those exact tensors for its explicit input_ids generation branch.
        gemma = self._model.config.model_type in (
            "gemma3",
            "gemma3n",
            "gemma4",
            "gemma4_unified",
        )
        special = (
            getattr(self._processor, "chat_template", None) is None if gemma else True
        )
        inputs = self._dispatch.prepare_inputs(
            self._processor,
            images=None,
            audio=None,
            videos=None,
            prompts=rendered,
            image_token_index=getattr(self._model.config, "image_token_index", None),
            resize_shape=None,
            add_special_tokens=special,
        )
        if not isinstance(inputs, dict):
            raise _unsupported()
        extras = {
            key: value
            for key, value in inputs.items()
            if key not in ("input_ids", "pixel_values", "attention_mask")
        }
        return (
            inputs.get("input_ids"),
            inputs.get("pixel_values"),
            inputs.get("attention_mask"),
            extras,
        )
