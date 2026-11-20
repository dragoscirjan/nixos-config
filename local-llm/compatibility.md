# Model and runtime investigation

**Reviewed 20 November 2026. Capacity target: the owner's stated 128 GB Mac.** This report supersedes the baseline's Qwen-first ranking. Exact chip/GPU details do not block the capacity investigation; they remain necessary for measured performance comparisons.

## Findings first

1. **GLM-5.3-Flash has concrete local routes**, not just cloud listings: low-bit GGUF, low-bit MLX with retained MTP, and an experimental oMLX expert-offload path for larger artifacts. The owner's reported local run is consistent with local availability; its exact artifact is unknown. [E01] [E02] [E03] [E04]
2. **Ripple-65B is a priority alternative.** Current MLX-VLM source documents native Ripple loading and its official DFlash2 drafter through generation and server interfaces. This is stronger evidence than the older community conversion's custom-code instructions, but it is not a local benchmark or proof that a particular packaged application includes that source revision. [E05] [E06] [E07]
3. **Mistral Small 4, gpt-oss-120b, Mistral Medium 3.5, and Nemotron deserve evaluation before Qwen.** Their architectures and available artifacts differ substantially; no common benchmark establishes a winner on this Mac. [E08] [E09] [E10] [E11]
4. Use a common API and browser UI over existing native engines. Do not expect an API proxy to translate GGUF into MLX, implement recurrent-cache rollback, or supply missing model kernels. See [the interface report](interface.md).

## Evidence levels

- **D — documented:** a publisher/runtime explicitly describes the model or feature.
- **S — source support:** the inspected runtime contains the architecture or implementation. This does not prove a released binary contains it or that a complete request works.
- **A — artifact:** an actual conversion/manifest exists and its size was inspected. Availability alone is not compatibility.
- **U — unqualified:** the exact model/runtime/feature combination was not established. This does not mean impossible.
- **Owner report:** the owner recalls local GLM execution; no local logs, filename, engine version, or process measurements were inspected.

**There are no agent-verified inference results in this report.** Model-card and converter benchmarks remain attributed reports. Runtime support, artifact fit, acceleration support, and acceptable quality are separate questions.

## 1. GLM-5.3-Flash stays on the shortlist

### Identify the model and the route

The linked model is **GLM-5.3-Flash: 320B total, 18B active**, with a hybrid architecture and native next-token/MTP head. It is not the much larger non-Flash GLM-5.3. Its weights use `glm5_next`; the non-Flash model is a different architecture/configuration. [E01] [E03]

LM Studio's model landing page and Ollama's public library page describe cloud offerings. **Those labels do not exclude downloading a separate GGUF/MLX artifact and running it locally.** Conversely, a downloaded file does not prove that a particular chat request used it rather than a remote provider. Both possibilities must be checked at the active request/runtime boundary. [E01]

For an existing installation, record the selected model's full artifact ID or filename, quantization, loaded engine/version, loaded local file path, request endpoint, and active inference process. Local weights plus a local engine actively processing the request are stronger evidence than a catalogue screenshot. No access to the owner's Mac or unrelated personal files was attempted.

### Concrete local configurations

| Configuration | Inspected file size | Suitable tool path | Qualification |
|---|---:|---|---|
| Unsloth GGUF UD-IQ2_XXS | 101.84 GB | Current compatible llama-server; LM Studio if its selected GGUF runtime contains GLM5-Next support | **A+S**. Low-bit quality, installed runtime, context, and memory admission untested. |
| Unsloth GGUF UD-Q2_K_XL | 108.72 GB | Same GGUF route | **A+S**; less headroom than the smaller artifact. |
| Unsloth GGUF UD-IQ3_XXS | 120.37 GB | Same architecture route | Artifact exists, but near-total memory use before cache/runtime makes this a poor default resident choice. |
| Unsloth GGUF UD-IQ4_XS | 156.82 GB | Requires an explicit non-fully-resident strategy on a 128 GB host | Not a fully resident 128 GB configuration. |
| Jundot oQ2e-MTP, mixed precision | 110.30 GB | Compatible oMLX MLX/VLM path | **A+D**: retained MTP artifact; current source supports GLM5-Next. Tight memory headroom. |
| TensorFold hybrid 2-bit-MTP | 111.33 GB of safetensors files | Its card specifies oMLX/MLX/MLX-LM/MLX-VLM versions | **A+D**: card reports oMLX 0.6.3rc3 build 2475, MLX 0.32.0, mlx-lm 0.31.3, mlx-vlm 0.6.3, depth 1. This is converter-reported compatibility, not independently reproduced. |
| Jundot oQ4e-MTP | 186.40 GB | Experimental oMLX expert offload, if this exact checkpoint passes layout/admission checks | File exceeds RAM; expert streaming is a separate capacity strategy, not an ordinary load. |

Sources: [E02] [E03] [E04]. Sizes are decimal GB. The TensorFold card reports **tensor payload** separately (111.318 GB); the table's 111.33 GB includes safetensors file overhead.

### Acceleration and offload are model-specific

- **Native MTP:** current MLX-VLM contains the GLM5-Next architecture and MTP drafter; compatible oMLX conversions retain the prediction weights. A file named `MTP` is not enough by itself: the runtime must load and activate those weights. [E03] [E12]
- **DFlash:** oMLX documents a GLM5-Next VLM integration, concurrent rows, and block size at most 8. It still requires an appropriate trained drafter and qualified target revision. Native MTP and DFlash are alternative modes, not gains to multiply. [E04]
- **SSD expert offload:** current oMLX source explicitly admits `glm5_next`, dispatches a dedicated DeepSeek-V4/GLM5-Next expert adapter, and has an `mtp_resident` path for keeping GLM5-Next Lightning-MTP experts resident. This is concrete implementation evidence for a larger-model route. It is not a measured GLM-Flash latency/quality guarantee. [E04]
- **Documentation conflict:** parts of oMLX's offload guide exclude GLM5-Next from a particular adapter and describe incompatible combinations generically. The actual pinned eligibility/dispatch code identifies a dedicated adapter and model-specific native-MTP exception. Use the source-specific qualification above, not a blanket statement that all offload either supports or forbids all MTP. VLM-MTP/DFlash combinations must satisfy the runtime's actual gates. [E04]

On Apple unified memory, moving work from GPU to CPU does **not** create another independent pool of physical RAM. CPU-layer offload, memory mapping, OS paging, and deliberate SSD expert streaming are different mechanisms. Do not assume a GGUF `mmap` load reproduces oMLX's expert cache.

For the low-bit resident route, start the comparison at **one generation and a short 4K–8K context**, then measure admission, peak memory, prefill, and decode. This is a proposed measurement condition, not a fit guarantee. Do not disable memory guards or change system wired-memory limits merely to make a large artifact load. The larger offloaded route needs separate cold/warm SSD and prefill measurements; it is not the same performance configuration.

**Non-Flash GLM-5.3:** retain it as a separate, much larger experiment. The 753B listing is not a fully resident 4-bit or 2-bit candidate for 128 GB. oMLX also has a distinct `glm_moe_dsa` offload adapter; that does not make flagship and Flash artifacts interchangeable, nor establish usable latency for the flagship here. [E01] [E04]

## 2. Non-Qwen alternatives

| Model | Architecture / role | Inspected capacity route | Recommendation |
|---|---|---|---|
| **Ripple-65B-Preview** | Dense 65B; reasoning and agentic coding | MLX 4-bit 36.44 GB; conventional GGUF Q4_K_M 38.80 GB | Priority dense candidate. Compare GGUF target-only and native MLX-VLM target-only, then DFlash2. |
| **Mistral Small 4** | 119B total / 6.5B active; text+vision, tools, configurable reasoning | MLX 4-bit 67.75 GB; 6-bit 97.50 GB | Priority sparse alternative. Start 4-bit; publisher explicitly documents llama.cpp and LM Studio. |
| **gpt-oss-120b** | 117B total / 5.1B active; reasoning/tools; Harmony format required | MLX MXFP4-Q8 63.39 GB; Ollama `gpt-oss:120b` layers 65.37 GB | Priority reasoning/agent alternative. Verify tool parsing and Harmony, not just coherent text. |
| **Mistral Medium 3.5** | Dense 128B; coding/reasoning/vision | MLX 4-bit 78.00 GB | Capacity-plausible dense comparison. Dense decode cost and modified license need attention. |
| **Nemotron 3.5 Super VL** | Hybrid Mamba-2/attention/MoE; 120B total / 12B active | Ollama `nemotron-3.5-super:120b` layers 90.15 GB | Concrete native Ollama candidate. Pin its manifest; tags can change. Do not transfer CUDA MTP recipes to Metal. |
| **Nemotron 3 Super** | Earlier hybrid 120B/12B-active family | MLX 4-bit 68.00 GB; 6-bit 98.15 GB | Useful MLX alternative where the newer VL variant's exact MLX conversion is unqualified. Do not treat the two versions as identical. |
| **Llama 3.3 70B** | Dense dialogue baseline | MLX 4-bit 39.69 GB; 6-bit 57.33 GB; GGUF alternatives | Mature comparison/control, not an asserted newest coding leader. Community license applies. |
| **Gemma 4 / Muse Glimmer 30B** | Smaller controls with model-specific assistant/draft paths | Outside the requested large-model focus | Optional latency/quality controls. Do not replace the requested GLM/Ripple/large-model study with them. |

Evidence and pinned sizes: [E05] [E07] [E08] [E09] [E10] [E11] [E13], plus [baseline artifact snapshots](sources.md#artifact-snapshots). Safetensors sums and Ollama manifest-layer sums are different measurements; neither equals peak RAM.

### Ripple: update to the earlier assessment

The original community MLX conversion card says plain **mlx-lm** needs custom `ricursive.py` and `trust_remote_code`. That is still a valid warning for that loading route. However, **MLX-VLM is a different runtime**: its inspected source now implements `ricursive` natively, says checkpoint Python code need not execute, and documents the official Ripple DFlash2 draft in both generation and server paths. Absence from plain MLX-LM is therefore not absence from the MLX ecosystem. [E06] [E07]

The official BF16 draft is **8.08 GB** of safetensors files. Its publisher's recorded validation used a specific target checkpoint and eight H100s; the native MLX-VLM implementation is additional Mac-path evidence, not a reproduction of that validation. Neither proves a particular quantized target/draft produces acceptable Mac latency or exact parity. [E05] [E06]

Ripple's publisher reports **80.52 on Terminal-Bench 2.1**. Treat this as a promising publisher result, not an independently reproduced ranking against quantized Mistral/GLM models. Its advertised million-token context is not a tested serving configuration on this Mac. [E05]

## 3. Which tool can run which model?

The matrix records the strongest inspected path, **not a promise about installed application versions**. LM Studio's GGUF runtime, its MLX runtime, upstream llama.cpp, plain MLX-LM, MLX-VLM, and oMLX have independent release/version boundaries.

| Model | llama.cpp / GGUF | LM Studio | MLX-LM / MLX-VLM | oMLX | Ollama |
|---|---|---|---|---|---|
| GLM-5.3-Flash | **S+A**: `glm5-next`, low-bit artifacts | **Owner report + S** for a suitably updated GGUF runtime; public landing page is cloud | **S/D** in MLX-VLM, including MTP; not native plain MLX-LM in inspected tree | **D+A**, model-specific MTP and experimental offload paths | **D cloud listing**; exact local artifact/runtime route **U** |
| Ripple-65B | **S+A**: `ricursive`, GGUF Q4 | **S, conditional** on embedded GGUF engine; no exact packaged build qualified | **D/S** native MLX-VLM + DFlash2; plain MLX-LM community route needs reviewed custom code | Exact native Ripple routing/acceleration **U**; do not equate MLX-VLM upstream with installed oMLX | Exact native local route **U** |
| Mistral Small 4 | **D/S** publisher and `mistral4` source | **D** publisher links local LM Studio model | **A/S** MLX conversion plus Mistral3/Mistral4 implementations; use correct multimodal wrapper | Generic MLX/VLM service candidate; exact artifact/tool behavior **U** | Exact local tag/runtime not qualified |
| Mistral Medium 3.5 | Architecture-family support; exact conversion/build **U** | Exact packaged build **U** | **A/S** Mistral3/Ministral3 conversion path | Exact artifact/parser **U** | Exact local route **U** |
| gpt-oss-120b | **S** `gpt-oss`; correct Harmony required | Documented model ecosystem; exact installed engine **U** | **A/S** native gpt-oss model | Source-backed MLX service candidate; exact serving behavior **U** | **A/D** explicit `120b` local tag, not `latest` |
| Nemotron 3 Super | **S** hybrid MoE family | Conditional on matching engine and GGUF | **A/S** 120B MLX conversion and `nemotron_h` | Source-backed candidate; full configuration **U** | Local model family available; exact chosen tag must be recorded |
| Nemotron 3.5 Super VL | Text-family support is not proof of the entire VL path | Full VL/runtime combination **U** | Exact 120B VL conversion/runtime combination **U** in this investigation | Exact VL path **U** | **D/A/S** native local model plus dedicated current source/renderers |
| Llama 3.3 70B | Established Llama architecture/artifacts | Mature Llama/GGUF route; installed build still matters | **A/S** MLX conversion | MLX-family service candidate | Llama local-family route; pin size/tag |
| Qwen3-Coder-Next / Qwen3-Next 80B | Existing GGUF/model support | Publisher documents local ecosystem | **A/S** native target-only paths | Source-backed target-only candidate; do not assume generic draft support | Qualify exact variant/tag; no family-wide guarantee |
| Qwen3.5-122B | GGUF route requires matching build | Exact packaged feature set **U** | **A/S** MLX/VLM architecture | **D** trained-draft integration for supported Qwen3.5 types | Exact 122B/acceleration route **U** |
| A separately released “Qwen 4” | No official checkpoint identity established | Community label is not evidence | `qwen4_exp` exists but maps to Qwen3.8-branded checkpoints | Internal architecture support is not a release announcement | Same naming caution |

Runtime/source evidence: [E04] [E06] [E08] [E11] [E12] [E14] [E15]. Qwen baseline details remain in [the original investigation](research.md#5-acceleration-what-is-established-and-where).

**U is deliberate.** No runtime was installed just to replace an honest uncertainty with a checkmark. For all tools, test text, tools, reasoning separation, cancellation, and required vision independently. A text-only successful run does not validate multimodal support.

## 4. Acceleration compatibility

| Target / technique | Concrete evidence | What is not established |
|---|---|---|
| GLM-Flash native MTP | Matching retained-head conversions; native GLM5-Next implementation/drafter; oMLX family-specific code | Owner's installed build, activation, gain at chosen context, and concurrency |
| GLM-Flash larger weights + expert offload | Dedicated oMLX slot/positional-read adapter and eligibility checks; model-specific `mtp_resident` path | Exact Q4 checkpoint eligibility, resident fraction, SSD cold/warm latency, and combined-mode correctness on this Mac |
| Ripple + official DFlash2 | Native MLX-VLM target/verifier and drafter support; official trained checkpoint | Quantized target parity, chosen released build, nonzero-temperature behavior, and actual Mac speedup |
| Mistral Small 4 + Eagle head | Publisher supplies a matching Eagle checkpoint | A qualified Apple runtime/converted draft combination; CUDA examples do not establish one |
| Nemotron 3.5 + native MTP / specialized drafts | Publisher architecture and CUDA recipes; current native Ollama model | Which speculative path, if any, the chosen Ollama/Metal release activates and its gain |
| Llama 70B + EAGLE-3 or small Llama draft | Official trained draft catalogue; generic speculative implementations | Exact Mac build/draft conversion, special-token equivalence, and acceptance |
| Dense Qwen2.5-72B + 0.5B/1.5B | Original tokenizer definitions match; generic dense-draft paths | Converted tokenizer integrity, realized speedup, and serving concurrency; fallback only |
| Prefix caching / chunked prefill / batching | Documented in MLX serving tools | Automatic privacy isolation, universal speed gains, and gains that can be multiplied with speculation |

Sources: [E03] [E04] [E05] [E06] [E08] [E11] [E12], and [baseline speculative-method evidence](research.md#5-acceleration-what-is-established-and-where).

The default **must not be “turn on every optimization.”** Model-trained MTP, an external DFlash/Eagle drafter, sparse expert offload, cache quantization, and continuous batching can have incompatible cache/state assumptions. Preserve a target-only reference and compare complete configurations. “Lossless” refers to the implemented target distribution, not restoration of unquantized quality or proof of factual correctness.

## 5. Qwen 4 investigation and origin preference

**No separately released official Qwen 4 checkpoint was verified.** On the review date:

- Searching the official `Qwen` Hugging Face publisher for `Qwen4` returned no models.
- Searching official `QwenLM` GitHub repositories for `Qwen4` returned no repositories.
- The current official catalogue includes Qwen3.8 models.
- The pinned official **Qwen3.8-Flash-Next** config uses `qwen4_exp` / `qwen4_exp_text`. oMLX's source documentation explicitly maps that architecture to Qwen3.8-Flash-Next. Community search results containing “Qwen4” are not official release evidence. [E16]

This is an evidence limit, not proof that no announcement exists anywhere. The official blog could not be extracted by the available page reader. An official announcement or checkpoint ID would resolve a genuinely different release; it should not be inferred from an internal type name.

Qwen3-Coder-Next and Qwen3.5-122B remain technically relevant **manual fallback candidates**. Qwen3.8-Flash-Next can also be investigated with reviewed quantization/offload, but its original safetensors total is 360 GB; it is not a resident 128 GB baseline. Do not call it Qwen 4 or automatically route requests to it. [E16]

**Preference boundary:** this report applies the owner's request to avoid selecting Qwen models except as a last resort. It does not certify that other models contain no Qwen-derived training data. NVIDIA's Nemotron 3.5 card explicitly discloses synthetic data generated with Qwen and DeepSeek models. If zero Qwen-derived data is required, publisher identity alone is an insufficient filter; that would require a separate provenance standard. GLM remains a primary candidate at the owner's explicit request. [E11]

## 6. What remains unresolved

- The exact GLM file and runtime used in the owner's previous local run.
- The chosen installed versions of LM Studio, its GGUF/MLX engines, oMLX, MLX-VLM, and Ollama.
- Required context, first-token latency, answer latency, concurrency, and always-on availability.
- Quantized model quality on the owner's coding/tool workflows, not just publisher benchmark scores.
- Actual process/Metal memory, memory pressure, and swap behavior, especially GLM's near-capacity low-bit route.
- Acceleration correctness and cold/warm performance for the exact target/draft/runtime combination.

The research identifies concrete local candidates and backend routes. It does not authorize installation, imported-code execution, benchmarks, system tuning, or deployment. No speculative tokens/s estimate is presented as a measured result.

[E01]: expanded-sources.md#e01-glm-identity-and-cloud-catalogues
[E02]: expanded-sources.md#e02-glm-gguf-artifacts
[E03]: expanded-sources.md#e03-glm-mlx-artifacts
[E04]: expanded-sources.md#e04-omlx-model-specific-offload-and-mtp
[E05]: expanded-sources.md#e05-ripple-and-its-draft
[E06]: expanded-sources.md#e06-native-mlx-vlm-ripple-and-glm
[E07]: expanded-sources.md#e07-ripple-conversions
[E08]: expanded-sources.md#e08-mistral-small-4
[E09]: expanded-sources.md#e09-mistral-medium-35
[E10]: expanded-sources.md#e10-gpt-oss-local-artifacts
[E11]: expanded-sources.md#e11-nemotron
[E12]: expanded-sources.md#e12-runtime-source-matrix
[E13]: expanded-sources.md#e13-smaller-controls-and-dense-baselines
[E14]: expanded-sources.md#e14-lm-studio-version-boundary
[E15]: expanded-sources.md#e15-ollama-local-manifests
[E16]: expanded-sources.md#e16-qwen-4-verification
