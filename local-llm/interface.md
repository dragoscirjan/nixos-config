# One interface over the inference tools

**Historical proposal.** The [current server scope](server-scope.md) requires one client-facing server that manages its backends. It does not require LiteLLM, Open WebUI, or a separately deployed gateway and policy layer.

**Recommendation:** use **LiteLLM Proxy for a stable API**, with **Open WebUI as an optional browser interface**. Retain native Mac inference backends and expose only the model configurations that have been qualified. This is a proposed architecture, not an installed configuration. [E17] [E19]

## 1. Separate the responsibilities

| Layer | Responsibility | Not its responsibility |
|---|---|---|
| Native engine: llama.cpp, MLX-LM, MLX-VLM | Model execution, kernels, quantization, cache/state handling, supported speculative algorithm | Browser accounts or cross-provider policy |
| Serving application: LM Studio/llmster, oMLX, Ollama, MLX-VLM server | Its own model loading, inference API, parser/template behavior, local lifecycle | Global memory arbitration across every other application |
| API gateway: LiteLLM | Stable model aliases, selected backend routing, supported key/limit/accounting controls | Adding a missing architecture, converting weights, making speculation universally compatible |
| Browser UI: Open WebUI | Chat interface, accounts and UI-level model access | Guaranteeing every external API client follows the same policy |
| Private network/HTTPS boundary | Restrict who can reach the service and protect transport | Inference memory management or tool execution authorization |

The point is to standardize **access**, not force all models through one numerical engine. GLM can use oMLX while Ripple uses native MLX-VLM or llama-server; clients can still address one gateway. [E04] [E06] [E17]

## 2. Recommended topology

```text
Owner's agent/API clients -----+
                              |
Friends' browser -> Open WebUI +-> authenticated local-only gateway
                              |       LiteLLM Proxy
                              |             |
                              |       explicit model alias
                              |             |
                              +---- selected Mac backend ----+
                                    |      |       |         |
                                  oMLX   MLX-VLM llama-server LM Studio/Ollama
```

This diagram shows alternatives, not five services that must all run. Keep one primary backend active initially; enable a second only for a model/feature the first cannot provide.

The gateway/UI can run on the Mac or a privately connected NixOS machine. Inference should run natively on macOS for the inspected Metal/MLX routes. Moving the gateway elsewhere does not add GPU memory to the Mac. Do not move the inference engine into a Linux Docker container on macOS and assume it preserves native GPU acceleration; Ollama's FAQ explicitly documents the Docker Desktop limitation. [E20]

## 3. Wrapper options and tradeoffs

| Choice | What it actually unifies | Strengths | Limits / best use |
|---|---|---|---|
| **LiteLLM Proxy** | OpenAI-compatible and supported native provider APIs | Stable aliases; routing across already-running applications; documented virtual keys and limits | More dependencies and policy state. Database-backed key management is an additional service to operate. Does not globally unload models in unrelated applications. Best fit for mixed existing tools plus friends/API clients. [E17] |
| **llama-swap** | OpenAI-compatible servers, with configured process startup/shutdown | Single binary/config; on-demand process switching, TTL, aliases; well suited to headless llama-server/MLX services it owns | Requires a model `cmd`; it is not a universal controller of an already-running desktop application's loaded weights. All its API keys have equivalent permissions; no per-key rate limits, users, or roles. Best simpler alternative when lifecycle control matters more than per-user policy. [E18] |
| **Open WebUI alone** | Browser access to configured providers | Simplest shared browser interface; documented OpenAI-compatible connections | A UI connection list is not necessarily the stable API contract wanted by every external agent. API access, identity mapping, and browser account rules must be considered separately. Useful if browser chat is the only requirement. [E19] |
| **LM Studio / llmster alone** | Its own local runtimes/models behind its API | Minimal service count; desktop exploration and documented headless operation | Not an established general router over arbitrary separate Ollama/oMLX instances. Good initial one-application route, not the complete multi-tool wrapper. [E14] |
| **oMLX alone** | Its MLX-LM/VLM serving engines and supported model pool | Native Mac service, model pool, caching, batching, model-specific acceleration | Not an interchangeable GGUF server or controller for arbitrary LM Studio/Ollama processes. Good primary Mac backend. [E04] |
| **Custom proxy** | Whatever is implemented and maintained | Can be tailored | Unnecessary initially. Streaming, cancellation, errors, authorization, reasoning/tool formats, and retries are easy places to lose behavior. No custom implementation is proposed. |

**Decision:** choose LiteLLM when preserving the existing independent tools and introducing individual API access. Choose llama-swap instead when the final setup mostly consists of explicitly managed headless model processes and equivalent-key authentication is sufficient. Do not initially stack LiteLLM, llama-swap, several reverse proxies, and every model engine.

A later LiteLLM-to-llama-swap combination is defensible only if both per-user policy and process-level memory ownership prove necessary. That is a conditional option, not the baseline design.

## 4. Model naming and selection policy

Illustrative aliases, **not existing endpoints or runnable configuration**:

| Alias | Intended backend configuration |
|---|---|
| `glm-flash-q2-mtp` | Exact pinned GLM-Flash low-bit MLX artifact, compatible oMLX build, native MTP verified active |
| `glm-flash-q4-offload` | Separately qualified larger MLX artifact and explicit expert-residency/offload mode |
| `ripple-q4` | Pinned Ripple Q4 target-only reference |
| `ripple-q4-dflash2` | Native MLX-VLM build and matching Ripple draft, after correctness/latency qualification |
| `mistral-small4-q4` | Chosen Mistral Small 4 conversion, parser, and reasoning settings |
| `gpt-oss-120b` | Explicit 120B tag/artifact and correct Harmony handling |
| `nemotron-super` | Explicit pinned Nemotron version; do not silently switch 3 to 3.5 or text to VL |
| `qwen-last-resort` | Owner-approved Qwen configuration, disabled from default fallback policy |

Keep engine flags and acceleration settings in the backend configuration. A generic OpenAI request cannot make an unsupported engine activate MTP. Do not switch targets, quantizations, reasoning behavior, or prompt templates midway through a conversation without making the change visible.

**No automatic cloud or Qwen fallback.** A local-only alias should fail clearly if its backend is unavailable. Do not turn an out-of-memory event into an unannounced request to a remote provider or a model the owner preferred to avoid. This is a proposed policy that must be verified in the eventual gateway configuration.

## 5. Memory and lifecycle ownership

A routing gateway does not solve the central 128 GB constraint. Two applications can each believe that their own large model fits and collectively exhaust memory.

For a mixed-tool setup:

- Begin with **one resident large target** and one active generation. A matching draft/head belongs in that target's memory budget.
- Choose one operator/controller responsible for loading and unloading. Do not run competing preload/autoload policies in LM Studio, Ollama, and oMLX.
- Before changing runtime families, ensure the previous application's weights are actually released, not just removed from a UI selection.
- Bound queues, input context, output/reasoning tokens, and request lifetime. Preserve cancellation all the way to the engine.
- Measure model switching separately from warm requests; do not advertise hot-model latency after a cold swap.
- For GLM offload, account for full disk storage, resident expert cache, page cache, temporary buffers, and SSD cold/warm reads. Do not budget only the nominal resident fraction times total file size.

llama-swap can own configured child-process lifecycles. oMLX can manage its own engine pool. Neither gives automatic authority over an independently launched desktop app's allocations. LiteLLM's quotas are request controls, not physical memory reservations. [E04] [E17] [E18]

## 6. API interoperability that must be qualified

Minimum common contract:

1. Model listing and stable aliases.
2. Chat completions with streaming and correct finish reasons.
3. Tool-call names, argument JSON, IDs, and multi-turn tool-result handling.
4. Correct model-specific chat template, stop tokens, and separation of reasoning from answer text.
5. Cancellation, timeout, backpressure, and predictable busy/error responses.

Qualify Responses API, JSON Schema/structured output, images, usage accounting, and concurrent requests separately. OpenAI compatibility is not complete feature equivalence. An Anthropic-native agent also needs a verified compatible route; an OpenAI-only gateway base URL does not automatically satisfy its protocol. Use an agent's explicit OpenAI provider mode where supported, or separately qualify the required Anthropic route. [E14] [E17] [E18]

Runtime-specific template arguments such as reasoning effort must survive the gateway mapping. Do not silently drop an unfamiliar argument and claim the accelerated/reasoning mode was tested. Disable retries that could duplicate streamed output or interact unsafely with client-side tool execution until their behavior is qualified.

## 7. Friends, privacy, and origin preference

Keep inference and administration behind private access. The proposed boundary is a restricted VPN/HTTPS entry with individual credentials and inference-only model access. Tailscale can share one machine with outside users, but explicit access policies must still confine ports/services. Do not expose raw engine or admin ports publicly. [E20]

Open WebUI accounts and LiteLLM keys are **different identities**. A UI configured with one shared gateway key does not automatically yield per-user gateway quotas. Decide whether the UI owns user-level enforcement, whether supported user identity mapping is configured, or whether users receive individual gateway credentials. Verify the chosen route rather than claiming end-to-end identity propagation by default. [E17] [E19]

Required design constraints, not deployed controls:

- No prompt/body logging by default; explicit retention/deletion for stored chats, responses, and RAM/SSD prefix caches.
- Separate administration from inference, and do not grant friends a model-management/main admin key.
- Disable server-side filesystem/code execution, MCP tools, web search, and unrelated integrations by default. Model-generated tool calls are data until a separately authorized client executes them.
- Keep provider keys, API keys, and private connection details outside Git. Review and pin runtime/model/custom-code provenance before execution.
- Preserve the local-only policy even when another application's UI offers cloud models. Hosted region or a vendor's zero-retention claim is not equivalent to local inference.
- Qwen-last-resort selection does not certify other models' training provenance; see the [origin-preference qualification](compatibility.md#5-qwen-4-investigation-and-origin-preference).
- Review software/model licenses before redistributing bundles or offering access. Do not assume every UI/gateway, draft, and target shares one license. No release security audit or legal determination was performed here.

## 8. Delivery boundary

This report selects an interface architecture and identifies the checks that would establish it works. It does **not** add a proxy configuration, database, launch agent, API keys, VPN rule, model download, or Nix module. It does not publish an endpoint or promise availability.

The next implementation decision is which **single initial backend/model configuration** to qualify: GLM-Flash low-bit oMLX, Ripple native MLX-VLM/GGUF, or a more memory-forgiving Mistral/gpt-oss baseline. Additional backends should be added only for concrete model/feature needs. Actual installation, imported-code review/execution, tests, and deployment require a separately approved scope.

[E04]: expanded-sources.md#e04-omlx-model-specific-offload-and-mtp
[E06]: expanded-sources.md#e06-native-mlx-vlm-ripple-and-glm
[E14]: expanded-sources.md#e14-lm-studio-version-boundary
[E17]: expanded-sources.md#e17-litellm-gateway
[E18]: expanded-sources.md#e18-llama-swap
[E19]: expanded-sources.md#e19-open-webui
[E20]: expanded-sources.md#e20-network-privacy-and-native-mac-boundary
