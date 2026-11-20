# Baseline evidence register

For the expanded GLM, Ripple, Mistral, Nemotron, gateway, and Qwen 4 investigation, see [the expanded evidence register](expanded-sources.md).

Inspected **20 November 2026**. Documentation URLs without revisions are moving pages. GitHub and Hugging Face revisions below identify the snapshots used for code and artifact findings. Publisher benchmarks are reported claims unless explicitly identified as local observations.

No model inference or imported-code execution was performed. HTTP retrieval of documentation, source text, tokenizer definitions, and repository metadata was read-only. Tensor-file sizes were obtained from metadata, not by downloading weights.

## S01 Hardware

[Apple: MacBook Pro technical specifications](https://www.apple.com/macbook-pro/specs/), Memory/configuration sections. The inspected page lists 24/48/64 GB for M5 Pro and configurations up to 128 GB for M5 Max. It does not resolve which Mac the owner actually has.

## S02 LM Studio

- [OpenAI compatibility](https://lmstudio.ai/docs/developer/openai-compat): supported API routes and client base-URL configuration.
- [Headless operation](https://lmstudio.ai/docs/developer/core/headless): llmster daemon and background operation.
- [Authentication](https://lmstudio.ai/docs/developer/core/authentication): API tokens; requires version 0.4.0 or newer.
- [Speculative decoding](https://lmstudio.ai/docs/app/advanced/speculative-decoding): target/draft workflow, same-vocabulary requirement, example pairs, prompt-dependent speed, and explicit warning that speculation can slow generation.

These pages establish documented product capabilities, not a tested MLX/GGUF parity matrix or verified 70B throughput.

## S03 llama.cpp

Revision: [`919794500475862f6768c353255469dc661cb734`](https://github.com/ggml-org/llama.cpp/tree/919794500475862f6768c353255469dc661cb734).

- [Server documentation](https://github.com/ggml-org/llama.cpp/blob/919794500475862f6768c353255469dc661cb734/tools/server/README.md): OpenAI-compatible routes, draft-model arguments, speculative modes including `draft-simple`, `draft-eagle3`, `draft-mtp`, DFlash-related modes and n-gram variants; draft/acceptance metrics.
- [Speculative example](https://github.com/ggml-org/llama.cpp/tree/919794500475862f6768c353255469dc661cb734/examples/speculative): links to the original implementation work.

Modes listed by a server do not establish support for every model/Metal combination. No binary was built or executed.

## S04 LiteLLM

- [OpenAI-compatible providers](https://docs.litellm.ai/docs/providers/openai_compatible): proxying an OpenAI-compatible backend.
- [Virtual keys](https://docs.litellm.ai/docs/proxy/virtual_keys): per-key/model controls and database-backed key setup.

Capabilities and edition requirements must be verified for a chosen release. No gateway/database was configured and no security review of a release was performed.

## S05 Ollama

- [OpenAI compatibility](https://docs.ollama.com/openai): supported subset of OpenAI APIs.
- [FAQ](https://docs.ollama.com/faq): parallel requests, memory scaling, queue controls, and lack of GPU passthrough for Docker Desktop on macOS.
- [MLX announcement](https://ollama.com/blog/mlx): Ollama 0.19 preview, Qwen3.5-35B-A3B example, M5 GPU Neural Accelerator use, and reported cache changes. Its benchmark description names a March 29, 2026 test and different quantizations for the compared implementations. It is not evidence of 70–80B speculative performance or a controlled quantization-equivalent comparison.

## S06 oMLX

Revision: [`e1a402cf7b8e36599a3c1689b9d12cec5da79ade`](https://github.com/jundot/omlx/tree/e1a402cf7b8e36599a3c1689b9d12cec5da79ade).

[README](https://github.com/jundot/omlx/blob/e1a402cf7b8e36599a3c1689b9d12cec5da79ade/README.md), Features, CLI Configuration, and Architecture: continuous batching, model engine pool, memory enforcement, hot/SSD prefix cache, API interfaces, and authentication. The inspected text says non-loopback binding requires a main API key. It separately warns that unauthenticated inference can expose stored responses/audio, MCP tools, and web search.

These are upstream descriptions/source findings, not a security audit or observed multi-user isolation test.

## S07 Qwen3-Coder-Next

[Official model card](https://huggingface.co/Qwen/Qwen3-Coder-Next/blob/a7fbcb5c0e12d62a448eaa0e260346bf5dcc0feb/README.md): coding/agent role, 80B total/3B active architecture. [Repository metadata](https://huggingface.co/api/models/Qwen/Qwen3-Coder-Next/revision/a7fbcb5c0e12d62a448eaa0e260346bf5dcc0feb) reports Apache-2.0. Community conversion sizes are recorded below.

## S08 Qwen3-Next

[Official Instruct card](https://huggingface.co/Qwen/Qwen3-Next-80B-A3B-Instruct/blob/9c7f2fbe84465e40164a94cc16cd30b6999b0cc7/README.md): hybrid Gated DeltaNet/attention, sparse MoE, MTP discussion, and Instruct model behavior. [Config](https://huggingface.co/Qwen/Qwen3-Next-80B-A3B-Instruct/resolve/9c7f2fbe84465e40164a94cc16cd30b6999b0cc7/config.json) supplies architecture/cache dimensions; metadata reports Apache-2.0. The official catalogue also lists a distinct [Thinking variant](https://huggingface.co/Qwen/Qwen3-Next-80B-A3B-Thinking); it was not benchmarked here.

## S09 Qwen2.5-72B

[Official card](https://huggingface.co/Qwen/Qwen2.5-72B-Instruct/blob/495f39366efef23836d0cfae4fbe635880d2be31/README.md), model details and long-text sections; [config](https://huggingface.co/Qwen/Qwen2.5-72B-Instruct/resolve/495f39366efef23836d0cfae4fbe635880d2be31/config.json): 80 layers, 8 KV heads, hidden size 8192, 64 attention heads, and default 32768 positions. The card describes longer context with YaRN.

[Custom Qwen license](https://huggingface.co/Qwen/Qwen2.5-72B-Instruct/blob/495f39366efef23836d0cfae4fbe635880d2be31/LICENSE), sections 2–4: grants, redistribution conditions, and additional commercial terms. It is not Apache-2.0.

The KV-cache numbers in the research are calculations from this config using two-byte cache elements, not measured allocations.

## S10 Llama 3.3

[Official public card](https://huggingface.co/meta-llama/Llama-3.3-70B-Instruct/blob/6f6073b423013f6a7d4d9f39144961bfbfbc386b/README.md): 70B dialogue model, context, tools, and license information. Metadata identifies the `llama3.3` license.

The original config download was gated (HTTP 401). No gated weights were accessed. The file sizes below refer to public community conversion metadata, not validation of Meta's original weights.

## S11 Qwen3.5-122B

[Official card](https://huggingface.co/Qwen/Qwen3.5-122B-A10B/blob/dc4d348443bc740c68e2d77492492c11606384d5/README.md): model role, agentic/tool use, and MTP recipes. The shown SGLang/vLLM recipes use multi-GPU setups; they are **not** Mac deployment instructions. Metadata reports Apache-2.0. [MLX conversion](https://huggingface.co/mlx-community/Qwen3.5-122B-A10B-4bit/tree/e9c67b08899964be5fdd069bb1b4bc8907fe68f5) supplies the size/config evidence below; inference support remains to be tested.

## S12 gpt-oss

[Official card](https://huggingface.co/openai/gpt-oss-120b/blob/b5c939de8f754692c1647ca79fbf85e8c1e70f8a/README.md): 117B total/5.1B active parameters, Harmony requirement, Apache-2.0, agentic behavior, and MXFP4 MoE weights. The publisher's single-80GB-GPU claim is not an Apple Silicon benchmark. The MLX MXFP4-Q8 artifact below is a specific conversion, not the original checkpoint size.

## S13 Tokenizer comparison

Static comparison of the pinned original `tokenizer.json` files:

- [Qwen2.5-72B-Instruct](https://huggingface.co/Qwen/Qwen2.5-72B-Instruct/resolve/495f39366efef23836d0cfae4fbe635880d2be31/tokenizer.json)
- [Qwen2.5-0.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/resolve/7ae557604adf67be50417f59c2c2f167def9a775/tokenizer.json)
- [Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct/resolve/989aa7980e4cf806f80c7fef2b1adb7bc71aa306/tokenizer.json)

**Observed:** all three had 151643 base-vocabulary entries and 22 added-token entries. Python JSON equality comparisons returned true for `model`, `added_tokens`, `normalizer`, `pre_tokenizer`, `post_processor`, and `decoder` against the 72B target. No tokenizer code was executed. This establishes equality of those original definitions, not acceptance rate, full chat-template equivalence, conversion integrity, or a successful inference run.

## S14 Artifact metadata

### Artifact snapshots

Observed through Hugging Face model metadata with file-size information (`blobs=true`). The table links to the pinned file listings. Sizes are sums of all `.safetensors` entries in each listed repository, rounded to two decimal GB (`bytes / 1e9`); they do not measure runtime RAM.

| Artifact | Revision / pinned listing | Tensor files, GB |
|---|---|---:|
| mlx-community/Qwen3-Coder-Next-4bit | [7b9321eabb85ce79625cac3f61ea691e4ea984b5](https://huggingface.co/mlx-community/Qwen3-Coder-Next-4bit/tree/7b9321eabb85ce79625cac3f61ea691e4ea984b5) | 44.84 |
| mlx-community/Qwen3-Coder-Next-6bit | [9d12cc36cc6c386ffd04f7c8f0de6ccb29c5927e](https://huggingface.co/mlx-community/Qwen3-Coder-Next-6bit/tree/9d12cc36cc6c386ffd04f7c8f0de6ccb29c5927e) | 64.75 |
| mlx-community/Qwen3-Next-80B-A3B-Instruct-4bit | [d8a069bfa8ae87d3d468412e1034acae19b5892b](https://huggingface.co/mlx-community/Qwen3-Next-80B-A3B-Instruct-4bit/tree/d8a069bfa8ae87d3d468412e1034acae19b5892b) | 44.84 |
| mlx-community/Qwen3-Next-80B-A3B-Instruct-6bit | [1e99e59337410b1bd4620d1a056a05871f953b45](https://huggingface.co/mlx-community/Qwen3-Next-80B-A3B-Instruct-6bit/tree/1e99e59337410b1bd4620d1a056a05871f953b45) | 64.75 |
| mlx-community/Qwen2.5-72B-Instruct-4bit | [36a74b07390031bb18c9f12fb7c06699bc6273c4](https://huggingface.co/mlx-community/Qwen2.5-72B-Instruct-4bit/tree/36a74b07390031bb18c9f12fb7c06699bc6273c4) | 40.90 |
| mlx-community/Qwen2.5-72B-Instruct-6bit | [b6132e404a944a75e580cb7496fa5ab2e5c82c78](https://huggingface.co/mlx-community/Qwen2.5-72B-Instruct-6bit/tree/b6132e404a944a75e580cb7496fa5ab2e5c82c78) | 59.08 |
| mlx-community/Llama-3.3-70B-Instruct-4bit | [de2dfaf56839b7d0e834157d2401dee02726874d](https://huggingface.co/mlx-community/Llama-3.3-70B-Instruct-4bit/tree/de2dfaf56839b7d0e834157d2401dee02726874d) | 39.69 |
| mlx-community/Llama-3.3-70B-Instruct-6bit | [ec3b38b5b49fe9fd4d649d6826be82840864b120](https://huggingface.co/mlx-community/Llama-3.3-70B-Instruct-6bit/tree/ec3b38b5b49fe9fd4d649d6826be82840864b120) | 57.33 |
| mlx-community/Qwen3.5-122B-A10B-4bit | [e9c67b08899964be5fdd069bb1b4bc8907fe68f5](https://huggingface.co/mlx-community/Qwen3.5-122B-A10B-4bit/tree/e9c67b08899964be5fdd069bb1b4bc8907fe68f5) | 69.59 |
| mlx-community/gpt-oss-120b-MXFP4-Q8 | [81e5ac3ad0af6efb1298a8e8c7a10ed2990c137b](https://huggingface.co/mlx-community/gpt-oss-120b-MXFP4-Q8/tree/81e5ac3ad0af6efb1298a8e8c7a10ed2990c137b) | 63.39 |
| z-lab/Qwen3.5-122B-A10B-DFlash | [bce6f76cef2027552bed4a8a1bc9c449def48f05](https://huggingface.co/z-lab/Qwen3.5-122B-A10B-DFlash/tree/bce6f76cef2027552bed4a8a1bc9c449def48f05) | 1.55 |
| z-lab/Qwen3-Coder-Next-DFlash | [6d741db11b89d7ea80a423b109f0424817ce8f1b](https://huggingface.co/z-lab/Qwen3-Coder-Next-DFlash/tree/6d741db11b89d7ea80a423b109f0424817ce8f1b) | 0.95 |

For reproducible metadata retrieval, the revision endpoint has the form `https://huggingface.co/api/models/OWNER/NAME/revision/REVISION?blobs=true`. Sum `size` for entries in `siblings` whose `rfilename` ends in `.safetensors`. Safetensors headers, quantization metadata, scales, and mixed-precision tensors explain why parameter-count × nominal bit-width is not the actual file size.

Community conversion availability is not a provenance audit, runtime test, or proof of retained MTP weights. No weight files were downloaded or examined internally.

## S15 Recency check

The official Qwen catalogue was queried through the Hugging Face API, including `search=Coder`, `search=Next`, and a last-modified listing. It includes newer Qwen3.8 models, so the investigation did not treat 2024/2025 dense baselines as the newest available models.

[Qwen3.8-Flash-Next card](https://huggingface.co/Qwen/Qwen3.8-Flash-Next/blob/812d96e10a0dd82b69d749e68693698cf6c36daa/README.md) and [pinned metadata](https://huggingface.co/api/models/Qwen/Qwen3.8-Flash-Next/revision/812d96e10a0dd82b69d749e68693698cf6c36daa?blobs=true): 360.00 GB summed safetensors; license metadata is `other`, not Apache-2.0. The catalogue and DFlash/MTPLX documentation also identify Qwen3.8-27B. No comparative quality claim is made for either newer model.

## S16 MLX-LM source

Revision: [`2d4df8d94a80c0f9f8794e54fafee08728b04fc6`](https://github.com/ml-explore/mlx-lm/tree/2d4df8d94a80c0f9f8794e54fafee08728b04fc6).

- [README, long prompts/generations](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/README.md): rotating cache quality tradeoff, configurable prefill step, and prompt caching.
- [generate.py, lines 210–238](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/generate.py#L210-L238): KV quantization and draft-model CLI options.
- [generate.py, lines 496–556](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/generate.py#L496-L556): speculative function and non-trimmable-cache rejection.
- [server.py, lines 464–478](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/server.py#L464-L478): draft loading, vocabulary-size warning, and `is_batchable = draft_model is None`.
- [server.py, lines 1883–1885](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/server.py#L1883-L1885): explicit production-security warning. Lines 1941–1946 define the server draft option.
- [Qwen3-Next cache construction, lines 127–128](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/models/qwen3_next/model.py#L127-L128).
- [Qwen3.5 cache construction, lines 305–306](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/models/qwen3_5/model.py#L305-L306).
- [Cache base class, lines 154–192](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/models/cache.py#L154-L192), and [ArraysCache, lines 596–724](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/models/cache.py#L596-L724): static AST inspection confirmed `ArraysCache` does not override the base class's false `is_trimmable` result.

The hybrid-blocker conclusion follows from those definitions and the speculative precondition. It was not established by running a model.

## S17 vLLM Metal

Revision: [`ba485538e05f4de6674f3ff7c519f627e413dc80`](https://github.com/vllm-project/vllm-metal/tree/ba485538e05f4de6674f3ff7c519f627e413dc80).

- [README](https://github.com/vllm-project/vllm-metal/blob/ba485538e05f4de6674f3ff7c519f627e413dc80/README.md): Apple Silicon plugin and MLX compute backend.
- [Speculative decoding](https://github.com/vllm-project/vllm-metal/blob/ba485538e05f4de6674f3ff7c519f627e413dc80/docs/speculative_decoding.md), especially lines 3–75: method matrix, synchronous scheduling, hybrid GDN n-gram support, recurrent-state precision restrictions, and explicitly unsupported hybrid draft-model/MTP paths.
- [Supported models](https://docs.vllm.ai/projects/vllm-metal/en/latest/supported_models/): current public matrix; not a tested matrix from this investigation.

## S18 oMLX acceleration

At revision `e1a402cf7b8e36599a3c1689b9d12cec5da79ade`:

- [DFlash integration document](https://github.com/jundot/omlx/blob/e1a402cf7b8e36599a3c1689b9d12cec5da79ade/docs/experimental/dflash_mlx_integration.md), lines 5–44: target-family/concurrency matrix, integrated scheduler/cache, incompatible feature combinations, acceptance, and recurrent-state replay.
- [Model loading gates, lines 1348–1373](https://github.com/jundot/omlx/blob/e1a402cf7b8e36599a3c1689b9d12cec5da79ade/omlx/utils/model_loading.py#L1348-L1373): actual DFlash target model types; `qwen3_next` is absent.
- [MTP gate, lines 1454–1479](https://github.com/jundot/omlx/blob/e1a402cf7b8e36599a3c1689b9d12cec5da79ade/omlx/utils/model_loading.py#L1454-L1479): architecture eligibility and checkpoint MTP-weight checks.

A trained Coder-Next draft existing elsewhere does not override this server's model-type gate. General Qwen3.5 support is not proof that a particular 122B conversion has passed local tests.

## S19 Speculative decoding

Leviathan, Kalman, Matias, [Fast Inference from Transformers via Speculative Decoding](https://arxiv.org/abs/2211.17192), arXiv:2211.17192 (2022; revised 2023). Inspected abstract describes exact decoding through smaller-model proposals and parallel target verification. It establishes the method, not M5 performance.

## S20 Speculative sampling

Chen et al., [Accelerating Large Language Model Decoding with Speculative Sampling](https://arxiv.org/abs/2302.01318), arXiv:2302.01318 (2023). Inspected abstract explicitly reports distribution preservation within hardware numerics and 2–2.5× decode speedup for 70B Chinchilla in a distributed setup. No transfer of that numeric speedup to this Mac is assumed.

## S21 DFlash paper

[DFlash: Block Diffusion for Flash Speculative Decoding](https://arxiv.org/abs/2602.06036), arXiv:2602.06036 (2026). Inspected abstract reports over 6× lossless acceleration across its experiments and up to 2.5× higher speedup than EAGLE-3. These are author-reported results, not measurements on the owner's Mac. The HTML paper was retrieved as supplementary evidence; this report does not claim a matched Apple 70–80B benchmark from it.

## S22 DFlash implementation and drafts

Upstream revision: [`07ebd93db9f472af339b644bb70221ad8428328a`](https://github.com/z-lab/dflash/tree/07ebd93db9f472af339b644bb70221ad8428328a).

- [README](https://github.com/z-lab/dflash/blob/07ebd93db9f472af339b644bb70221ad8428328a/README.md), Supported Models and MLX sections: available trained checkpoints, explicitly supported local-backend families, and quantized MLX block-size recommendation (`<= 5`).
- [MLX implementation](https://github.com/z-lab/dflash/blob/07ebd93db9f472af339b644bb70221ad8428328a/dflash/model_mlx.py), recurrent-state rollback around lines 628–643: specialized GDN handling rather than generic cache trimming.
- [Qwen3.5-122B-A10B draft card](https://huggingface.co/z-lab/Qwen3.5-122B-A10B-DFlash/blob/bce6f76cef2027552bed4a8a1bc9c449def48f05/README.md).
- [Qwen3-Coder-Next draft card](https://huggingface.co/z-lab/Qwen3-Coder-Next-DFlash/blob/6d741db11b89d7ea80a423b109f0424817ce8f1b/README.md).

A checkpoint in the catalogue does not prove support in every local backend. No local target/draft pair was executed.

## S23 MTPLX

[Project README](https://github.com/youssofal/mtplx), Measured Speeds, Compatibility, and What MTPLX Is Not sections; [benchmark page](https://mtplx.com/benchmarks/). Moving pages, inspected on the review date.

The project reports M5 Max/128 GB measurements with cooling/workload conditions and links to source logs. It documents Apple-native MTP, model-compatibility classifications, and the need for matching trained heads. It explicitly disallows arbitrary separately supplied MTP sidecars. Its fan-control/install commands were not executed. Reported speeds are not independently reproduced or adopted as predictions here.

## S24 EAGLE-3

- [EAGLE-3: Scaling up Inference Acceleration of Large Language Models via Training-Time Test](https://arxiv.org/abs/2503.01840), arXiv:2503.01840 (2025), inspected abstract.
- [Official implementation/catalogue](https://github.com/SafeAILab/EAGLE), moving README: lists specific Llama-3.3-70B and gpt-oss-120b EAGLE-3 drafts.
- [Llama-3.3-70B draft listing](https://huggingface.co/yuhuili/EAGLE3-LLaMA3.3-Instruct-70B/tree/dd722665973a3df94fe6fb1bbd8cf85cc788e4a7), confirmed through repository metadata.

No Apple/Metal implementation was qualified for these exact target/draft combinations. A draft's license does not replace its target model's license.

## S25 Private sharing

[Tailscale: share your machines with other users](https://tailscale.com/kb/1084/sharing), sharing/access-control sections. The documentation describes individual external recipients, limited machine visibility, and application of tailnet access policies. It does not automatically confine a shared machine to one inference port; that restriction is a proposed explicit policy.

No VPN settings, access rules, API keys, or network listeners were created.
