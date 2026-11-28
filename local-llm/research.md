# Baseline investigation: methods and initial shortlist

> **Updated recommendation:** read [the expanded model/tool investigation](compatibility.md) and [interface comparison](interface.md) first. This baseline preserves the initial evidence and method analysis. Its Qwen-first ranking is superseded: GLM remains a primary candidate and Qwen is an explicit last resort. The current capacity target is the owner's stated 128 GB; unresolved chip naming does not block the research.

**Evidence reviewed: 20 November 2026. Status: research, not an implemented service.** Source labels link to the [evidence register](sources.md), including inspected code revisions and model artifacts.

## 1. Answer

**Use one API boundary, with replaceable native inference backends.** Do not build an engine that merges LM Studio, Ollama, llama.cpp, and MLX. Their existing APIs already provide a useful common boundary, although feature coverage differs. A gateway can normalize model names, authentication, and routing; it cannot make every backend support the same acceleration, tokenizer, quantization, or tool-call behavior. [S02] [S03] [S04] [S05]

**Recommended candidates, not a measured winner:**

- **Coding:** Qwen3-Coder-Next, an 80B-total/3B-active sparse model, initially at 4-bit and then compared with 6-bit.
- **Chat:** Qwen3-Next-80B-A3B-Instruct; keep its Thinking variant as a separate evaluation rather than silently switching behavior.
- **Requested dense-model experiment:** Qwen2.5-72B-Instruct with a 0.5B or 1.5B Qwen2.5 draft. This is a concrete tokenizer-compatible pair, not an assumed cross-family pairing.
- **Larger accelerated alternative:** Qwen3.5-122B-A10B 4-bit with its specifically trained DFlash draft.
- **Reasoning alternative:** gpt-oss-120b with correct Harmony handling. [S07] [S08] [S09] [S10] [S11] [S12] [S13]

**Serving recommendation:** evaluate oMLX as the MLX-first shared service and llama.cpp as the GGUF/reference backend. LM Studio is the lower-friction alternative for desktop exploration and headless serving. Introduce LiteLLM only when multiple backends or per-friend access controls warrant another service. These are design recommendations inferred from the documented capabilities, not a throughput ranking. [S02] [S03] [S04] [S06]

## 2. Hardware and investigation boundary

The supplied hardware selection, **M5 Pro / 128 GB**, conflicts with Apple's specifications: M5 Pro configurations reach 64 GB; 128 GB is listed for M5 Max. The chip and GPU configuration remain unresolved. All 128 GB fit recommendations below are conditional; there are no measured M5 Pro or M5 Max results from this investigation. [S01]

The intended workloads are coding/agents and general chat/reasoning, accessed from the owner's machines and potentially friends over private access. Context length, acceptable latency, sustained load, and simultaneous users are not yet specified. For comparisons, **8K/16K context and one active generation** are proposed starting conditions, not user-approved service guarantees.

This was a bounded primary-source investigation, not an exhaustive literature review. It inspected official documentation, model cards and metadata, pinned runtime source, and original speculative-decoding papers. It did not install software, execute imported code, download tensor files, run model inference, benchmark the Mac, or deploy anything. Broad web search returned no useful results; alternative search providers required unavailable API credentials. Direct primary-source retrieval remained available.

## 3. Models and memory

### Prioritized comparison

| Candidate | Why include it | Starting artifact / tensor files | Acceleration position |
|---|---|---|---|
| **Qwen3-Coder-Next** | Exact ~80B class, specifically aimed at coding/agents; 80B total, 3B active | MLX 4-bit **44.84 GB**; 6-bit **64.75 GB** | Establish target-only baseline. A trained DFlash checkpoint exists, but that does not establish support in the selected serving engine. |
| **Qwen3-Next-80B-A3B-Instruct** | General-purpose sparse 80B/3B-active comparison | MLX 4-bit **44.84 GB**; 6-bit **64.75 GB** | Do not attach an arbitrary small Qwen model through generic mlx-lm speculation; see the cache restriction below. |
| **Qwen2.5-72B-Instruct** | Dense 72B baseline and concrete conventional-draft experiment | MLX 4-bit **40.90 GB**; 6-bit **59.08 GB** | Compare no draft, Qwen2.5-0.5B-Instruct, and Qwen2.5-1.5B-Instruct. |
| **Llama-3.3-70B-Instruct** | Alternative dense 70B dialogue baseline | MLX 4-bit **39.69 GB**; 6-bit **57.33 GB** | Conventional Llama drafts require tokenizer/special-token validation. A model-specific EAGLE-3 draft exists, but Mac backend qualification is unresolved. |
| **Qwen3.5-122B-A10B** | Above the requested size, but a relevant sparse model that can fit a 128 GB comparison | MLX 4-bit **69.59 GB** | Matching DFlash draft is **1.55 GB** in its inspected safetensors artifact; oMLX documents Qwen3.5-family integration. Validate the exact conversion and runtime together. |
| **gpt-oss-120b** | 117B total/5.1B active reasoning/agent alternative | MLX MXFP4-Q8 **63.39 GB** | Establish correct Harmony/tool handling first. Do not assume gpt-oss-20b is a drop-in speculative draft. |

Model roles and architecture claims come from the publishers' cards. File sizes come from inspected repository metadata, not estimated parameter counts. See [S07]–[S14] and the [artifact table](sources.md#artifact-snapshots).

**Size definition:** decimal GB, summed `.safetensors` file sizes in the listed repositories/revisions. These are not process-memory measurements or total download-directory sizes. They exclude tokenizer files, runtime allocations, KV/recurrent caches, temporary buffers, and additional drafts. MLX bit labels do not describe interchangeable GGUF quantizations. [S14]

### What “fits” means

For a confirmed 128 GB machine, a single 4-bit candidate above is a plausible capacity fit by tensor size; that is not proof that an arbitrary context or concurrent workload fits. Start with one resident large model. Keep coding/chat/reasoning aliases available for selection without requiring all their weights to remain loaded.

For actual 64 GB hardware, the roughly 40–45 GB tensor-file candidates leave substantially less room for macOS, applications, caches, and drafts. The roughly 63–70 GB alternatives are not sensible default resident choices. Even the 6-bit 80B artifact is larger than 64 GB before runtime overhead. These are capacity inferences from [S14], not tested memory budgets.

**Dense context costs matter.** Qwen2.5-72B's inspected config has 80 layers, 8 KV heads, and head dimension `8192 / 64 = 128`. A conventional full FP16 KV cache therefore needs:

```text
2 (K and V) × 80 layers × 8 KV heads × 128 dimensions × 2 bytes
= 327,680 bytes per cached token

8,192 tokens  ->  2.5 GiB
32,768 tokens -> 10.0 GiB
131,072 tokens -> 40.0 GiB
```

This is a calculated cache payload for one sequence, not total process RAM. Independent concurrent sequences add cache demand; shared-prefix implementations may reuse some blocks. Hybrid/recurrent models have different cache structures, so do not apply this dense formula to them. Qwen2.5's default config is 32,768 positions; the model card describes YaRN for longer contexts. “Supports 128K” is not an out-of-the-box performance or capacity guarantee. [S09] [S14] [S16]

### Quality, recency, and licensing

Do not rank models by total parameter count. Sparse 80B/3B-active models do not perform the same work per token as dense 70B models; active parameter count is not itself a speed or quality benchmark. Quantization, prompt length, kernels, acceptance, and task quality still need measurement.

The dated dense models remain useful baselines, not a claim that they are the newest or best coding models. Include a current smaller model such as Qwen3.8-27B as an optional quality/latency control, not a replacement for the requested large-model study. The current Qwen3.8-Flash-Next original artifact is much larger (**360 GB of safetensors**) and uses a different license label; it is not a default 128 GB recommendation without a separately reviewed conversion. [S15]

Qwen3-Coder-Next, Qwen3-Next, Qwen3.5-122B, and gpt-oss publish Apache-2.0 licenses. **Qwen2.5-72B uses a custom Qwen license; Llama 3.3 uses its own community license.** Do not inherit the license of a small draft or a conversion tool onto the target weights. Review both serving and redistribution terms before sharing artifacts or a service; this report is not a legal determination. [S07] [S08] [S09] [S10] [S11] [S12] [S14]

## 4. One interface, several optional engines

The following is a **proposed boundary**, not existing configuration:

```text
Owner's machines / friends' clients
              |
       private VPN + restricted HTTPS entry
              |
     stable API and per-user authentication
       [LiteLLM Proxy when justified]
              |
        one chosen backend per model alias
          /          |           \
   oMLX / MLX   llama-server   LM Studio or Ollama
   native Mac    native Mac    optional alternatives
```

A gateway can live on the Mac or another private machine; the GPU inference process should remain native on macOS. Ollama's FAQ explicitly says Docker Desktop on macOS lacks the GPU passthrough needed for its GPU acceleration. Do not put the inference engine in a Linux container and assume it retains the native Metal/MLX path. [S05]

### Runtime comparison

| Runtime / layer | Inspected capability | Role and constraint |
|---|---|---|
| **oMLX** | OpenAI/Anthropic-facing server, multi-model engine pool, continuous batching, RAM/SSD prefix cache, authentication; integrated DFlash support for specific model types | Primary MLX-service candidate. Its DFlash integration is documented under `experimental/`; model-type gates and concurrent-row support differ. No claim that it accelerates every listed model. [S06] [S18] |
| **llama.cpp / llama-server** | OpenAI-style endpoints; explicit draft, n-gram, MTP, EAGLE-3, and DFlash-related modes in the inspected server documentation | GGUF and conventional-draft reference. A mode being listed is not proof that every architecture, quantization, and Metal kernel combination works. Pin and qualify a build. [S03] |
| **LM Studio / llmster** | OpenAI-compatible endpoints, headless daemon, API-token support, documented draft-model UI | Simplest alternative for exploration and a single service. Confirm engine/model-specific speculation support instead of assuming the desktop control covers both MLX and GGUF equally. Tokens require LM Studio 0.4.0 or newer. [S02] |
| **Ollama** | OpenAI compatibility, queues/concurrency controls, documented MLX preview | Optional convenience backend. Its MLX announcement concerns a specific Qwen3.5-35B-A3B preview and cannot establish 70–80B speculative support. Do not describe current Ollama as exclusively a llama.cpp wrapper. [S05] |
| **mlx-lm directly** | CLI/server draft-model option, quantized KV options, prompt caching | Research/reference path. The server explicitly warns it is not recommended for production because it implements only basic security checks. Draft mode disables its ordinary batchable path. Do not expose it directly to friends. [S16] |
| **vLLM Metal** | Actual Apple Silicon plugin with documented draft-model, n-gram, and Gemma4 MTP paths | Worth comparison if vLLM serving semantics are wanted. Inspected hybrid GDN support is n-gram-only; hybrid draft-model/MTP remain unsupported there. Do not copy CUDA vLLM MTP recipes onto a Mac. [S17] |
| **LiteLLM Proxy** | Routes OpenAI-compatible backends; virtual keys and model/user limit controls | Gateway, not inference acceleration. Add only for real multi-backend or per-user needs; the documented database-backed key-management route adds operational state. Confirm which controls require which edition before selecting them. [S04] |

The standard client contract should be deliberately small: model listing, chat completions, streaming, and required tool calls. Separately qualify Responses API, JSON Schema, reasoning fields, cancellation, usage accounting, and error behavior. “OpenAI-compatible” is not a guarantee of complete API equivalence. Use stable logical names such as `local-code` and `local-chat`; do not switch their underlying templates or models in the middle of a conversation. These are proposed interoperability requirements, not tested integrations.

**Avoid building a custom gateway or loading four large backends at startup.** The simplest single-runtime configuration can expose its API directly behind private access; a gateway becomes useful when runtime switching or per-user policy is actually needed. Keep model weights outside the Git repository. GGUF and MLX conversions should be treated as separate reviewed artifacts, not one file format usable everywhere. [S03] [S14] [S16]

## 5. Acceleration: what is established, and where

### Conventional speculative decoding

A smaller model proposes tokens; the target verifies a block. Exact speculative sampling can preserve the **target model's distribution**, subject to numerical implementation. Chen et al. demonstrated **2–2.5× decoding speedup with a 70B Chinchilla model in a distributed setup**. That is evidence that the technique works for large models, not a predicted Mac speedup. Leviathan et al. provide the foundational exact-sampling method. [S19] [S20]

For this project, **Qwen2.5-72B + 0.5B/1.5B** is the clearest conventional-draft experiment. The inspected original tokenizer JSON definitions match for the vocabulary/model, added tokens, normalizer, pre-tokenizer, post-processor, and decoder. The converted deployment artifacts must still be checked; this static comparison did not measure draft acceptance or prove a working runtime configuration. [S13]

Compare draft lengths such as 2, 4, and 8 under the same target quantization, context, sampler, and output limits. A larger draft can improve acceptance but cost more than it saves. LM Studio's documentation explicitly warns speculation can make generation slower. Sparse models with low active compute may have less room to amortize an external draft; that is a hypothesis to test, not an observed result here. [S02]

### The important hybrid-model blocker

**Generic mlx-lm `--draft-model` is not a universal Qwen accelerator.** At the inspected revision:

1. `speculative_generate_step` requires a trimmable target cache and raises otherwise.
2. Qwen3-Next and Qwen3.5 create `ArraysCache` entries for linear-attention layers.
3. `ArraysCache` inherits `_BaseCache.is_trimmable() == False` without overriding it.

Therefore the generic path rejects those hybrid target caches. This is a static source-derived conclusion, not a reproduced runtime failure. A specialized backend must implement rollback/replay of recurrent state; merely choosing a same-vocabulary draft does not solve it. The same source marks draft serving as non-batchable. [S16]

### Model-specific speculation and other acceleration

| Technique | Evidence actually inspected | Recommendation / limit |
|---|---|---|
| **MTP: model-trained next-token heads** | Qwen model cards discuss MTP; MTPLX documents Apple-native MTP and matching-head provenance requirements; oMLX checks for compatible architecture and actual MTP tensors. [S08] [S11] [S18] [S23] | Promising when the exact converted artifact retains its matching heads. An original model advertising MTP does not prove a community conversion contains them. Do not attach an arbitrary sidecar. |
| **DFlash: trained block drafter** | Original paper reports over 6× lossless acceleration across its tested models/tasks; matching Coder-Next and 122B checkpoints exist. Current upstream provides MLX support for explicitly listed families. [S21] [S22] | Strong specialized candidate, not a guaranteed 6× Mac speedup. Qwen3.5-122B + its matching draft is a concrete large-model comparison. Upstream warns quantized MLX verification becomes less efficient at larger widths and recommends block size at most 5. |
| **oMLX DFlash integration** | Its pinned document describes recurrent-state replay, sampling acceptance, normal scheduler/cache integration, and per-family concurrency rules. DFlash is mutually exclusive with Lightning/VLM MTP and expert offload there. [S18] | Use either DFlash or native MTP as separately measured configurations, not stacked promised gains. The inspected gate does **not** list `qwen3_next`; do not enable Coder-Next DFlash in oMLX just because a trained draft exists. |
| **EAGLE-3: trained feature-level drafter** | Original research and official catalogue; catalogue includes Llama-3.3-70B and gpt-oss-120b-specific drafts. llama-server lists an EAGLE-3 mode. [S03] [S24] | Relevant follow-up for dense 70B. Exact converted draft, backend, and Metal performance remain unqualified. It is not equivalent to pairing any small chat model. |
| **N-gram / prompt lookup** | llama-server documents several n-gram modes; vLLM Metal documents text-only hybrid GDN n-gram verification and restrictions. [S03] [S17] | Low-extra-weight candidate for repeated code and edit patterns. Measure against both free-form chat and coding; no general speedup claim. |
| **Prefix caching and chunked prefill** | mlx-lm and oMLX document these mechanisms. [S06] [S16] | First-line candidates for repeated system prompts and long agent contexts. Measure time to first token separately from decode; prefix caching is not a decode-speed multiplier. |
| **Continuous batching / queues** | oMLX and Ollama document concurrent request handling. [S05] [S06] | Relevant to friends sharing one Mac. Optimize aggregate throughput and fairness, not just one stream's tokens/s. Inspect interaction with speculation: generic mlx-lm draft mode is not batchable. |
| **Weight/KV quantization** | Model artifacts and mlx-lm cache flags; vLLM Metal documents restrictions on low-precision recurrent state under hybrid speculation. [S14] [S16] [S17] | Treat weight precision, attention KV precision, and recurrent-state precision separately. Compare quality and memory; do not assume all precision combinations are supported. |
| **Rotating/window-limited cache** | mlx-lm explicitly documents the memory/quality tradeoff. [S16] | Not a free equivalent to full-context inference. Do not advertise it as retaining the original context behavior. |

“Lossless” speculation means preserving the chosen target distribution, not undoing quantization error, improving factual correctness, or preserving the exact output text under every random seed. Greedy parity and nonzero-temperature behavior need separate checks. Likewise, speedups for speculation, prefix caching, batching, and kernels must not simply be multiplied together.

### What public Apple evidence does and does not prove

MTPLX publishes M5 Max/128 GB measurements with workload and cooling conditions and links to logs. That is relevant evidence that Apple-native MTP has been implemented and measured, but it is **maintainer-reported**, not independently reproduced here. Its currently highlighted model/configuration results are not matched 70–80B dense-plus-small-draft tests. No speed figure from that project is adopted as a prediction for this Mac. [S23]

Ollama's MLX announcement compares a 35B sparse model with different quantizations across versions. It is evidence of an Apple-native backend, not a controlled benchmark for the requested 70–80B models or proof that speculative decoding caused the improvement. [S05]

## 6. Private access and sharing

**Proposed default:** keep backend ports loopback-only; expose one authenticated HTTPS entry over a private VPN. Tailscale supports sharing one machine with individual outside users without exposing the entire tailnet. Apply an explicit access policy permitting only the inference entry port; machine sharing alone is not an inference-only authorization policy. Do not use public Funnel/port forwarding as the default. [S25]

For friends, require individual revocable credentials where supported, finite output/context limits, bounded queue/concurrency, and visible cancellation/timeouts. If per-user quotas are required, choose and verify the gateway's actual available controls instead of claiming a backend-wide key provides them. Keep admin endpoints inaccessible to inference-only clients. oMLX documents that unauthenticated-inference mode also exposes capabilities such as MCP tools and web search; leave that mode off. [S04] [S06]

Operational recommendations, not deployed controls:

- Keep secrets in runtime-managed storage outside Git; never in example model URLs, logs, or shared configuration.
- Do not enable server-side code execution, filesystem tools, MCP tools, or web search merely to serve model-generated tool calls. Tool-call output is data; execution needs a separately authorized client/tool boundary.
- Disable prompt/body logging by default for shared use. Treat RAM/SSD prefix caches and stored responses as potentially sensitive. Decide retention, deletion, ownership, and cache isolation before inviting friends.
- Separate inference access from administration. Use per-user identity plus private network policy, not a shared LAN address as authentication.
- Start with one active large-model generation and a bounded waiting queue until concurrent-load measurements justify more. A friend's long request must not create unbounded memory pressure.
- Account for laptop sleep, power, heat, and availability; this is a shared workstation, not a demonstrated always-on server.

## 7. Evidence still needed before implementation

The next useful observations are:

1. Exact chip, GPU cores, installed memory, macOS version, and whether the Mac will be a dedicated server.
2. Typical agent prompt length, desired output length, acceptable first-token/answer latency, and realistic simultaneous users.
3. Matched target-only versus accelerated measurements using fixed model/runtime revisions, quantization, sampler, context, and representative prompts.
4. Separate cold model load, cold prefill, warm prefix reuse, decode throughput, total answer time, peak memory, memory pressure/swap, draft acceptance, and queue latency.
5. Coding/agent quality: successful tool calls, valid arguments, completed edits/tests, and reasoning-token budget. A fast stream with failed tool calls is not a useful win.
6. One-user and several-user workloads with cancellations and long contexts; greedy parity, sampled behavior, and cache isolation checks for the selected acceleration path.

There is no measured “best model,” tokens/s guarantee, accepted concurrency target, or validated remote service yet. This folder deliberately stops at evidence-backed recommendations; implementation and benchmark execution need a separate approved scope.

[S01]: sources.md#s01-hardware
[S02]: sources.md#s02-lm-studio
[S03]: sources.md#s03-llamacpp
[S04]: sources.md#s04-litellm
[S05]: sources.md#s05-ollama
[S06]: sources.md#s06-omlx
[S07]: sources.md#s07-qwen3-coder-next
[S08]: sources.md#s08-qwen3-next
[S09]: sources.md#s09-qwen25-72b
[S10]: sources.md#s10-llama-33
[S11]: sources.md#s11-qwen35-122b
[S12]: sources.md#s12-gpt-oss
[S13]: sources.md#s13-tokenizer-comparison
[S14]: sources.md#s14-artifact-metadata
[S15]: sources.md#s15-recency-check
[S16]: sources.md#s16-mlx-lm-source
[S17]: sources.md#s17-vllm-metal
[S18]: sources.md#s18-omlx-acceleration
[S19]: sources.md#s19-speculative-decoding
[S20]: sources.md#s20-speculative-sampling
[S21]: sources.md#s21-dflash-paper
[S22]: sources.md#s22-dflash-implementation-and-drafts
[S23]: sources.md#s23-mtplx
[S24]: sources.md#s24-eagle-3
[S25]: sources.md#s25-private-sharing
