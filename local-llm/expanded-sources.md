# Expanded evidence register

**Inspected 20 November 2026.** This register supplements [the baseline sources](sources.md). It supports [the compatibility report](compatibility.md) and [the interface recommendation](interface.md).

Evidence came from direct primary-source retrieval, static source inspection, Hugging Face metadata/tokenizer/config inspection, public Ollama manifests, and Context7 extracts with primary-source links. No weights were downloaded, no imported code was executed, and no engine was installed or benchmarked. Source support is not proof of a packaged release or successful inference.

## E01 GLM identity and cloud catalogues

- [Official GLM-5.3-Flash card](https://huggingface.co/zai-org/GLM-5.3-Flash): 320B total/18B active, native multimodal model, architecture/deployment discussion. Metadata/config were inspected at revision `46a050bec13002ad29ee795c16e61cf4fa3c4a9c`; `glm5_next_text` is its text configuration type.
- [LM Studio GLM-5.3-Flash listing](https://lmstudio.ai/models/glm-5.3-flash) and [model catalogue](https://lmstudio.ai/models): inspected listing describes a cloud offering, not evidence that separate local conversions are impossible.
- [Ollama GLM-5.3-Flash library page](https://ollama.com/library/glm-5.3-flash): describes cloud hosting. No local GLM-Flash tag was qualified through that listing.
- [Official non-Flash GLM-5.3 card](https://huggingface.co/zai-org/GLM-5.3) and LM Studio catalogue: a separate, much larger flagship. The catalogue describes 753B total/40B active. This report does not equate it with Flash.

The owner supplied the LM Studio Flash URL and recalled local execution. That observation is retained as an owner report, not dismissed because of the catalogue label and not elevated to an agent-verified run.

## E02 GLM GGUF artifacts

[Unsloth GLM-5.3-Flash-GGUF](https://huggingface.co/unsloth/GLM-5.3-Flash-GGUF/tree/a38483c8cd5df544f53d70fb281afe97369d5ab6), revision `a38483c8cd5df544f53d70fb281afe97369d5ab6`.

Observed file sizes through pinned repository metadata, grouping split GGUF shards into each quantization:

| Quantization | Sum, decimal GB |
|---|---:|
| UD-IQ2_XXS | 101.84 |
| UD-Q2_K_XL | 108.72 |
| UD-IQ3_XXS | 120.37 |
| UD-Q3_K_XL | 147.54 |
| UD-IQ4_XS | 156.82 |
| UD-Q4_K_XL | 199.71 |

This is artifact availability/size evidence, not a low-bit quality result, installed LM Studio runtime check, or process-memory measurement.

## E03 GLM MLX artifacts

| Artifact / inspected card | Revision | Safetensors files, GB |
|---|---|---:|
| [Jundot oQ2e-MTP](https://huggingface.co/Jundot/GLM-5.3-Flash-oQ2e-mtp/tree/1ded42263305c0389534aa9a0f8905d373ef1e19) | `1ded42263305c0389534aa9a0f8905d373ef1e19` | 110.30 |
| [TensorFold hybrid 2-bit-MTP](https://huggingface.co/TensorFold/GLM-5.3-Flash-MLX-2bit-MTP/tree/48445b5d698522a3a314993d73c6d97cef70f03d) | `48445b5d698522a3a314993d73c6d97cef70f03d` | 111.33 |
| [Jundot oQ4e-MTP](https://huggingface.co/Jundot/GLM-5.3-Flash-oQ4e-mtp/tree/3b7a583188e4cacf1cfa61de7f075fbb18664dd9) | `3b7a583188e4cacf1cfa61de7f075fbb18664dd9` | 186.40 |

The inspected Jundot oQ2e card reports re-quantization on 19 November 2026 using oMLX 0.8.0, retained MTP, mixed precision, and 102.725 GiB tensor storage. The TensorFold card gives its per-module recipe, preserved prediction layer/depth 1, and converter-reported tested versions: oMLX 0.6.3rc3 build 2475, MLX 0.32.0, mlx-lm 0.31.3, mlx-vlm 0.6.3. It explicitly labels its demo prompt as not a captured successful demonstration.

The TensorFold payload figure (111,317,859,192 bytes) differs slightly from summed file sizes because those include file overhead. Neither source proves a practical 1M-context configuration on a 128 GB Mac. Original GLM and listed conversion metadata report MIT.

## E04 oMLX model-specific offload and MTP

Source revision: [`9d0f474bcb698d123c9eafdae683d613a58ebcd2`](https://github.com/jundot/omlx/tree/9d0f474bcb698d123c9eafdae683d613a58ebcd2).

- [Offload guide](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/docs/experimental/MoE_Expert_Offload.md): explicitly experimental; describes expert residency, disk reads, source-family limits, and examples. Its measured 128 GB examples include DeepSeek V4.1 and GLM-5.2, **not a matched GLM-5.3-Flash benchmark**. Those figures are not transferred to Flash.
- [Eligibility checks](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/omlx/patches/moe_offload_compat.py#L12-L70): includes `glm5_next`, then inspects checkpoint layout rather than assuming every conversion qualifies.
- [Expert adapter dispatch](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/omlx/patches/moe_expert_offload.py#L1100-L1143): documents `mtp_resident` for GLM5-Next Lightning MTP and dispatches the dedicated DeepSeek-V4/GLM5-Next adapter before weights materialize.
- [Dedicated adapter](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/omlx/patches/deepseek_v4/moe_offload.py#L1-L29): positional expert reads into bounded resident slots while preserving the model-specific forward/kernel path.
- [DFlash integration](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/docs/experimental/dflash_mlx_integration.md): model/concurrency matrix, GLM5-Next VLM entry with block at most 8, incompatibility with DFlash/MTP/offload stacking, and cache rollback.

**Conflicting documentation was inspected, not ignored:** the guide's general list admits GLM5-Next, while some adapter-local text excludes it and generic combination rules differ. The dedicated source path and eligibility code support the narrowly worded source-level conclusion in the report. They do not establish that every release, artifact, or acceleration mode works together.

## E05 Ripple and its draft

- [Official Ripple-65B-Preview card](https://huggingface.co/ricursiveAI/Ripple-65B-Preview/blob/d58dbcf43344e27494a40cec6727e180450f4a6b/README.md): dense 65B, 80 layers, Apache-2.0, long-context claim, and publisher's Terminal-Bench 2.1 score of 80.52.
- [Launch article](https://www.ricursive.com/ripple): publisher account, not independent evaluation.
- [Official DFlash2 draft](https://huggingface.co/ricursiveAI/Ripple-65B-Preview-DFlash2/tree/35609b3be3dd08a822b3ba1257c1ea5dd6f87632): config and card describe `DFlash2DraftModel`, five draft layers, target hidden-state taps, and requirements. Safetensors sum: **8.08 GB**. The recorded validation used `ripple-sglang`, eight H100s, and a particular RL-step-500 target checkpoint; the card explicitly limits what this establishes elsewhere.

No Ripple weights, draft weights, or checkpoint Python were executed. Publisher benchmarks are not claimed as quantized-Mac measurements.

## E06 Native MLX-VLM Ripple and GLM

Source revision: [`22592742ba2b9c56acd37982e0dacd5f61b662ee`](https://github.com/Blaizzy/mlx-vlm/tree/22592742ba2b9c56acd37982e0dacd5f61b662ee).

- [Native Ripple README](https://github.com/Blaizzy/mlx-vlm/blob/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/models/ricursive/README.md): explicitly supports text-only Ripple, original tokenizer/stops, native loading without checkpoint Python execution, and the official DFlash2 drafter through generation and server interfaces.
- [Ripple verifier implementation](https://github.com/Blaizzy/mlx-vlm/blob/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/models/ricursive/speculative_verifier.py) and [DFlash2 drafter](https://github.com/Blaizzy/mlx-vlm/tree/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/speculative/drafters/dflash2): implementation paths were located; no numerical validation performed.
- [GLM5-Next README](https://github.com/Blaizzy/mlx-vlm/blob/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/models/glm5_next/README.md): explicitly maps architecture to GLM-5.3-Flash, describes hybrid KDA/DSA, MTP head, optimizations, and batching.
- [GLM MTP drafter](https://github.com/Blaizzy/mlx-vlm/tree/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/speculative/drafters/glm5_next_mtp): source path present.

Plain MLX-LM, MLX-VLM, oMLX, and LM Studio's packaged engine are not treated as identical programs. Source support does not establish the minimum released application version.

## E07 Ripple conversions

- [frogggias MLX 4-bit](https://huggingface.co/frogggias/Ripple-65B-Preview-MLX-4bit/tree/4a33b33f043f41a51ae7236edd440d64cfa7cc94): safetensors sum **36.44 GB**. Its inspected card describes an unofficial conversion and the plain-mlx-lm custom-code loading route. That card does not negate the separate native MLX-VLM implementation.
- [AtomicChat GGUF](https://huggingface.co/AtomicChat/Ripple-65B-Preview-GGUF/tree/df550a7178a87bbfb6ee2bdbd37603c553d536ee): conventional `Ripple-65B-Preview-Q4_K_M.gguf` is **38.80 GB**. The repository also contains `AD-` variants with different sizes; they are not silently substituted for the conventional artifact.

Quantization provenance and fidelity were not audited. The existence of an importable format is not an LM Studio version qualification.

## E08 Mistral Small 4

[Official card](https://huggingface.co/mistralai/Mistral-Small-4-119B-2603/blob/a11f36bebf709121056b1dbcc943d1c6afbe494d/README.md): **119B / 6.5B active**, 128 experts/top-4, tools/reasoning/vision, Apache-2.0, and explicit llama.cpp/LM Studio support links. It also supplies a matching [Eagle head](https://huggingface.co/mistralai/Mistral-Small-4-119B-2603-eagle) but does not establish a qualified Apple speculative configuration in this report.

Inspected MLX artifacts:

- [4-bit](https://huggingface.co/mlx-community/Mistral-Small-4-119B-2603-4bit/tree/87b1249207734f029ec9dcefab80eabedfa6b812): **67.75 GB** safetensors.
- [6-bit](https://huggingface.co/mlx-community/Mistral-Small-4-119B-2603-6bit/tree/64e0ef330101f0b3ee6a9908645b9560c6da4e7f): **97.50 GB** safetensors.
- [LM Studio model page](https://lmstudio.ai/models/mistralai/mistral-small-4), inspected alongside the publisher's link.

Model configs use `mistral3` with a `mistral4` text subconfiguration. Loading only the wrong text wrapper can lose the intended multimodal behavior.

## E09 Mistral Medium 3.5

[Official card](https://huggingface.co/mistralai/Mistral-Medium-3.5-128B/blob/22b2b868a15677cfa6061277ed2f653d1349a9ab/README.md): dense 128B, text/vision, configurable reasoning, coding role, and **Modified MIT License** with exceptions for large-revenue companies. Its CUDA multi-GPU recipes are not Mac instructions.

[MLX 4-bit artifact](https://huggingface.co/mlx-community/Mistral-Medium-3.5-128B-4bit/tree/5a7b6b72ca9eb2324a90bdb5e6079789dae68348): **78.00 GB** safetensors; `mistral3` wrapper / `ministral3` text configuration. The conversion's missing license metadata is not a replacement for the original publisher's terms. No Mac serving or speculative test was run.

## E10 gpt-oss local artifacts

[Official card and Harmony requirement](https://huggingface.co/openai/gpt-oss-120b); [baseline evidence](sources.md#s12-gpt-oss).

[MLX MXFP4-Q8 artifact](https://huggingface.co/mlx-community/gpt-oss-120b-MXFP4-Q8/tree/81e5ac3ad0af6efb1298a8e8c7a10ed2990c137b): **63.39 GB** safetensors. Public Ollama `gpt-oss:120b` manifest layers total **65.37 GB** at the observed digest in E15. The `latest` tag resolved to a much smaller artifact during inspection, so the report deliberately specifies `120b`.

## E11 Nemotron

- [Nemotron 3.5 Super VL official card](https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16/blob/fb0ee0bc6b3f70342afd8d84cb80dbadbaa8a1fe/README.md): 120B/12B-active Mamba-2/attention/MoE, vision, native MTP; **OpenMDW-1.1** terms. Its H100/GB200 serving recipes are not evidence of Metal speculation.
- The same card's synthetic training-data tables explicitly name Qwen and DeepSeek generators/filtering models. A different publisher therefore does not certify absence of Qwen-derived data.
- [Ollama native model page](https://ollama.com/library/nemotron-3.5-super) and public manifest: concrete local artifact, **90.15 GB** total layers at the observed digest. Current Ollama source has dedicated Nemotron hybrid execution, vision, and renderer paths; no local run was performed.
- Earlier Nemotron 3 Super [4-bit MLX](https://huggingface.co/mlx-community/NVIDIA-Nemotron-3-Super-120B-A12B-4bit/tree/46d2ec99579734e0da13b6189bb7ea500b7a1e00): **68.00 GB**.
- Earlier Nemotron 3 Super [6-bit MLX](https://huggingface.co/mlx-community/NVIDIA-Nemotron-3-Super-120B-A12B-6bit/tree/0776e7a7a8b3175404e075d7ffc11fe732ac8d12): **98.15 GB**.

No official `mlx-community` 3.5-Super conversion was returned by the specific publisher query used; this is a search limit, not proof no third-party route exists. The earlier 3 and newer 3.5 VL variants are not interchangeable.

## E12 Runtime source matrix

Static architecture/path inspection used:

| Runtime | Source revision | Inspected evidence |
|---|---|---|
| [llama.cpp](https://github.com/ggml-org/llama.cpp/tree/29b52d398b294509746ec0a3f28948a3107c0213) | `29b52d398b294509746ec0a3f28948a3107c0213` | `src/llama-arch.cpp` registry includes `glm5-next`, `ricursive`, `mistral4`, `gpt-oss`, Nemotron hybrids, `qwen4exp`; Ripple/Mistral model implementation paths present. |
| [MLX-LM](https://github.com/ml-explore/mlx-lm/tree/2d4df8d94a80c0f9f8794e54fafee08728b04fc6) | `2d4df8d94a80c0f9f8794e54fafee08728b04fc6` | Mistral3/4, Ministral3, gpt-oss, Nemotron-H, Qwen3-Next/Qwen4-Exp paths present; no native Ricursive/GLM5-Next path in inspected tree. |
| [MLX-VLM](https://github.com/Blaizzy/mlx-vlm/tree/22592742ba2b9c56acd37982e0dacd5f61b662ee) | `22592742ba2b9c56acd37982e0dacd5f61b662ee` | Native Ricursive and GLM5-Next, DFlash2 and GLM MTP drafter, Mistral and other model paths. |
| [Ollama](https://github.com/ollama/ollama/tree/5187f59581d5a3d502f8d89550f12314063c3a96) | `5187f59581d5a3d502f8d89550f12314063c3a96` | Native Nemotron hybrid MLX runner, vision and renderer tests; Qwen4-Exp internal paths. No exact local GLM-Flash/Ripple route qualified. |
| [oMLX](https://github.com/jundot/omlx/tree/9d0f474bcb698d123c9eafdae683d613a58ebcd2) | `9d0f474bcb698d123c9eafdae683d613a58ebcd2` | Model loading/compatibility, native MTP, DFlash and expert-offload gates, rather than assuming every upstream MLX-VLM model is exposed. |

A filename/registry entry establishes source recognition, not complete inference behavior or minimum supported released version. Test-file existence is not a passing test result. Baseline vLLM Metal evidence remains in [S17](sources.md#s17-vllm-metal); no CUDA-only recipe was treated as an Apple result.

## E13 Smaller controls and dense baselines

[Gemma 4 official card](https://huggingface.co/google/gemma-4-31B-it), [Muse Glimmer official catalogue](https://huggingface.co/meta-models/Muse-Glimmer-30B), and baseline [vLLM Metal assistant-method documentation](sources.md#s17-vllm-metal). Smaller models are optional controls, not the focus of the requested large-model investigation. No comparative win is claimed.

Llama 3.3 artifact sizes/licensing and model-specific EAGLE catalogue evidence remain in [baseline S10/S14](sources.md#s10-llama-33) and [S24](sources.md#s24-eagle-3). No newly qualified 70B Apple speculative pairing is claimed.

## E14 LM Studio version boundary

Inspected [OpenAI compatibility](https://lmstudio.ai/docs/developer/openai-compat), [headless operation](https://lmstudio.ai/docs/developer/core/headless), [API-token authentication](https://lmstudio.ai/docs/developer/core/authentication), and [speculative-decoding documentation](https://lmstudio.ai/docs/app/advanced/speculative-decoding); publisher model pages linked above.

These establish general product capabilities, not that the owner's installed GGUF/MLX engine includes current upstream architecture code. Guessed runtime/CLI documentation paths returned 404 and sitemap retrieval returned 403; no unverified version-specific CLI inspection commands are prescribed. There is no inspected minimum LM Studio build for Ripple/GLM-Flash in this report.

## E15 Ollama local manifests

Public registry metadata was read without downloading model layers:

| Model tag | Manifest SHA-256 of retrieved bytes | Total layer bytes |
|---|---|---:|
| `gpt-oss:120b` | `714d86958b6e870a9320e78126ac1ce3477727a1cd9bf7194b8ace0d84c62fd8` | 65,369,819,443 |
| `nemotron-3.5-super:120b` | `8a58f3e6008244525e5d6e2df9fb0485e4dde9a88da61c25953818cf8c051f6d` | 90,153,518,159 |

Retrieval endpoints: [gpt-oss manifest](https://registry.ollama.ai/v2/library/gpt-oss/manifests/120b), [Nemotron manifest](https://registry.ollama.ai/v2/library/nemotron-3.5-super/manifests/120b). Digests were calculated from the retrieved JSON bytes; tags can change. Sums include model/projector/license/template/parameter layers as present, not runtime memory. No inference server was contacted or launched.

## E16 Qwen 4 verification

Inspected official catalogue queries:

- [Official Qwen publisher search for Qwen4](https://huggingface.co/api/models?author=Qwen&search=Qwen4&limit=30): empty result on the review date.
- [Official QwenLM repository search](https://api.github.com/search/repositories?q=org%3AQwenLM%20Qwen4): empty result on the review date.
- [Official recently modified model catalogue](https://huggingface.co/api/models?author=Qwen&limit=18&sort=lastModified&direction=-1): includes Qwen3.8 models; modification time is not treated as release date.
- [Pinned Qwen3.8-Flash-Next config](https://huggingface.co/Qwen/Qwen3.8-Flash-Next/resolve/812d96e10a0dd82b69d749e68693698cf6c36daa/config.json): `model_type: qwen4_exp`, text type `qwen4_exp_text`.
- [oMLX mapping](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/docs/experimental/MoE_Expert_Offload.md#L339-L364): explicitly names Qwen3.8-Flash-Next with that internal architecture.

The official blog reader failed to extract content from `qwen.ai/blog`; broad web discovery was limited. Alternate official searches for `Qwen-4` and `Qwen_4` returned mostly 4B/Int4 matches, not an identified Qwen 4 release. Community search returned unrelated 4B models and unofficial names, not verified release evidence. Therefore the report says **not verified**, not “definitely unreleased.” Baseline Qwen3.8 artifact metadata reports 360.00 GB safetensors before any separately reviewed conversion/offload route.

## E17 LiteLLM gateway

Inspected [OpenAI-compatible providers](https://docs.litellm.ai/docs/providers/openai_compatible) and [virtual keys](https://docs.litellm.ai/docs/proxy/virtual_keys), plus Context7 lookup for `/berriai/litellm` on local routing, `api_base`, model-prefix provider selection, and key/database requirements. Context7 extracts linked the primary repository's provider-resolution and completion code.

These support an existing gateway rather than a new inference engine. Native Ollama prefixes and OpenAI-compatible prefixes are distinct routes; a deployment should choose and test one rather than assume identical behavior. Database-backed key management is extra operational state. Edition-specific controls and chosen-release security were not audited. No model-list YAML or provider credentials were installed.

## E18 llama-swap

Revision: [`9cc0aecbe7fbf00ea5870992d4c3761127e1be88`](https://github.com/mostlygeek/llama-swap/tree/9cc0aecbe7fbf00ea5870992d4c3761127e1be88).

- [README](https://github.com/mostlygeek/llama-swap/blob/9cc0aecbe7fbf00ea5870992d4c3761127e1be88/README.md): single binary/config, OpenAI-compatible endpoints, process switching, aliases, TTL, macOS install routes.
- [Configuration overview](https://github.com/mostlygeek/llama-swap/blob/9cc0aecbe7fbf00ea5870992d4c3761127e1be88/docs/kb/guides/configuration/configuration-overview.md): `cmd` is the required model setting.
- [Writing cmd/proxy](https://github.com/mostlygeek/llama-swap/blob/9cc0aecbe7fbf00ea5870992d4c3761127e1be88/docs/kb/guides/model-runtime/writing-cmd.md): process/port/health-check model and OpenAI-compatible servers, including Ollama endpoints.
- [API keys and access control](https://github.com/mostlygeek/llama-swap/blob/9cc0aecbe7fbf00ea5870992d4c3761127e1be88/docs/kb/guides/api-integration/api-keys-and-auth.md): all keys equivalent; explicitly no per-key rate limits, user accounts, roles, or permissions. Warns bearer keys are not a firewall.

Those limits explain why the report prefers LiteLLM for mixed applications/per-user policy while retaining llama-swap as the simpler process-management alternative.

## E19 Open WebUI

Inspected [quick start](https://docs.openwebui.com/getting-started/quick-start/) and Context7 `/open-webui/docs` extracts linked to:

- [OpenAI-compatible provider connection documentation](https://github.com/open-webui/docs/blob/main/docs/getting-started/quick-start/connect-a-provider/starting-with-openai-compatible/index.mdx): LM Studio, llama.cpp, and LiteLLM connection examples, provider selection, URL/API-key setup.
- [Environment configuration](https://github.com/open-webui/docs/blob/main/docs/reference/env-configuration.mdx): `OPENAI_API_BASE_URL(S)`, keys, per-connection settings, and warning to use least-privilege provider keys rather than management/master keys.

These establish the browser/provider integration path. They do not demonstrate automatic per-user identity propagation through a shared gateway key or equivalence between all external-agent protocols. No UI, account database, or provider connection was created.

## E20 Network privacy and native Mac boundary

- [Tailscale sharing/access policies](https://tailscale.com/kb/1084/sharing): external machine-sharing behavior; explicit port/access policy is still needed.
- [Ollama FAQ](https://docs.ollama.com/faq): Docker Desktop/macOS GPU limitation and parallel-request memory/queue controls.
- [oMLX authentication and architecture](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/README.md): management/auth boundary, model engine pool, caching and memory enforcement.

Local-only routing, no automatic cloud/Qwen fallback, prompt-retention limits, tool isolation, and one-resident-model policy are **recommendations**, not controls demonstrated by these sources or implemented in this repository.

## Size method and investigation limits

For Hugging Face artifacts, pinned model metadata with `blobs=true` was used to sum `size` for `.safetensors` files, or GGUF shard sizes grouped by quantization. Decimal GB is bytes divided by 1e9. For Ollama, public manifest layer sizes were summed and retrieved manifest bytes hashed. No process-memory inference is made from either measure.

This is a bounded model-family/tool investigation, not an exhaustive listing of all models or a release security audit. Custom/modified/abliterated conversions were not preferred merely because they appeared in search. Exact target weights, converters, custom code, licenses, templates, kernels, and release versions still need review before execution or redistribution.
