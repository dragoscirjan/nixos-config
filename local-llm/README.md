# Local LLMs: one interface, several native engines

**Current goal:** one OpenAI-compatible server, a single YAML model catalog ([models.yaml](models.yaml)) with speculative decoding under a **110 GB VRAM budget**, a unified CLI (`local-llm/cli.py` / `nix run .#local-llm`), and **LibreChat** (Podman-first) as the browser chat UI. Start with:

- **[Run, configure, and download models](run-server.md):** start/stop commands, `models.yaml` configuration, speculative decoding pairs, and downloading/adding new models.
- **[Use LibreChat with Podman](librechat-guide.md):** Podman setup on macOS/Linux and launching the LibreChat web interface.
- **[Server scope](server-scope.md):** product boundaries and release checklist.

Quick start from the repository root (using `mise`, backed by `./local-llm.sh` — or `nix run .#local-llm -- ...`):

```sh
mise run llm:list
mise run llm:info -- ripple-fast
mise run llm:start -- gemma-3-1b --with-librechat
```

If a selected model (or its secondary speculative draft model) is not yet downloaded or prepared locally, `start` prints the exact download and preparation instructions for that model before attempting to launch any backend. The T01, qualification, and research material below records earlier decisions and evidence. It does not set current release requirements.

**Research reviewed 20 November 2026; T01 contract approved 29 November 2026.** The research itself installed no software or weights and applied no system configuration. Later owner-approved implementation and Linux test evidence are recorded in the qualification guide below.

## Start with the approved T01 contract

For the agreed owner-first initiative [#15](https://github.com/dragoscirjan/nixos-config/issues/15) and specification task [#16](https://github.com/dragoscirjan/nixos-config/issues/16), review:

1. [Technical specification](specification.md): agreed CLI/API behavior, versioned profiles, ownership, admission, access and Nix boundaries.
2. [Compatibility and acceptance matrix](acceptance-matrix.md): candidate model/application/version setups, certification tiers and R01–R09 acceptance checks.
3. [Decisions and preserved evidence](decisions-and-evidence.md): owner decisions, research precedence and later launcher/admission findings.

**The owner approved the contract and initial safety rule: one large model loaded and one answer generated at a time.** Use one API address and select a model; which application runs it is an internal setup choice. The approval record is in [PR #32](https://github.com/dragoscirjan/nixos-config/pull/32). No model/provider tuple is certified. The initial release covers GLM-5.3-Flash, Ripple-65B and explicitly selected Qwen3-Coder-Next; friends/browser work is deferred. The [D07 decision](adr-0001-launcher-boundary.md) selects llamactl only as a bounded launcher. These documents do not authorize implementation, model downloads, live qualification or activation.

The older recommendations below and in the research reports are preserved as historical alternatives. In particular, LiteLLM/Open WebUI and additional models are not mandatory components or scope of the agreed initial release. Use the decision record to distinguish agreed scope from proposals.

## Prepare the qualification environment

[#17](https://github.com/dragoscirjan/nixos-config/issues/17) adds an optional, pinned test shell and dependency report. Follow the [qualification guide](qualification.md) to inspect them without installing or starting tools. After separate approval and owner tool provisioning, one short Linux Gemma request passed and its owned server stopped; see the [smoke-test evidence](evidence/linux-gemma4-smoke.json). This is not the common CLI/API or final Mac M5 qualification. Additional acquisition and runtime work still need their own scope.

## Continue launcher and lifecycle qualification

The owner combined #17 and [#18](https://github.com/dragoscirjan/nixos-config/issues/18) in PR #33 and the existing branch. The [lifecycle guide](lifecycle.md) describes the local fixture tests, six opt-in native CLI acceptance cases and provider boundaries. The [Linux launcher evidence](evidence/linux-launcher-lifecycle.json) records 15 weightless observations and three admission/recovery limitations, including expanded concurrent-start, busy-switch and orphan-restart investigations. The [Mac M5 results](evidence/mac-m5-launcher-and-provider.md) record six passing launcher fixture cases, exclusive load/release and streaming cancellation for LM Studio and Ollama, and a controlled failure that blocked replacement for each provider. Shared ownership is not qualified. The owner gave a [conditional go for D07](adr-0001-launcher-boundary.md), not production approval.

## Validate and inspect an owner catalog

[#19](https://github.com/dragoscirjan/nixos-config/issues/19) adds a versioned catalog and an offline-first owner CLI. Follow the [owner catalog guide](owner-cli.md) to try it without a model or launcher. The optional launcher observation is read-only. Lifecycle commands fail closed until the authoritative admission guard is connected.

## Earlier research recommendation (not a selected architecture)

Keep **GLM-5.3-Flash** as a primary candidate. Use **Ripple-65B**, **Mistral Small 4**, and **gpt-oss-120b** as the main alternatives. Keep **Qwen explicitly opt-in and last resort**, not an automatic fallback.

Use existing software rather than a new inference engine:

```text
Browser users -> Open WebUI ---+
                              +-> LiteLLM Proxy -> selected native Mac backend
Agent / API clients ----------+                  LM Studio / oMLX / MLX-VLM /
                                                 llama-server / Ollama
```

**Open WebUI is the browser interface; LiteLLM is the common API.** Neither adds model support or speculative decoding to an engine that lacks it. Initially route to only the backends actually needed, and allow only one large model to remain resident. For a simpler process-managed setup without per-user policy, llama-swap is an alternative to LiteLLM, not another mandatory layer.

## Read the expanded investigation

1. [Model/tool compatibility and acceleration](compatibility.md): GLM local routes, Ripple, Mistral, Nemotron, gpt-oss, Llama, and Qwen/Qwen 4 findings; concrete artifact sizes and evidence levels.
2. [Shared API, browser interface, and private access](interface.md): gateway comparison, runtime ownership, memory scheduling, isolation, and client compatibility.
3. [Expanded evidence register](expanded-sources.md): primary sources, pinned artifacts, runtime source snapshots, and limits.

The original [baseline investigation](research.md) and [baseline sources](sources.md) retain the foundational speculative-decoding, cache, and memory analysis. Their original Qwen-first ranking is superseded by the expanded investigation.

## Leading local configurations

| Candidate | Concrete route | Inspected artifact size |
|---|---|---:|
| GLM-5.3-Flash | MLX oQ2e with retained MTP, through a compatible oMLX build | 110.30 GB |
| GLM-5.3-Flash | GGUF UD-IQ2_XXS through a qualified llama.cpp / LM Studio runtime | 101.84 GB |
| GLM-5.3-Flash | Higher-bit MLX with explicit SSD expert offload; experimental | Full artifact can exceed RAM; resident size must be measured |
| Ripple-65B | GGUF Q4_K_M, or MLX with native MLX-VLM architecture support | 38.80 GB GGUF / 36.44 GB MLX |
| Ripple-65B + DFlash2 | Native MLX-VLM documents the target/draft path | Target plus 8.08 GB BF16 draft, before runtime/cache |
| Mistral Small 4, 119B/6.5B active | GGUF or MLX; publisher documents LM Studio and llama.cpp | 67.75 GB MLX 4-bit |
| Mistral Medium 3.5, dense 128B | MLX 4-bit; qualify the exact runtime and license | 78.00 GB |
| gpt-oss-120b | Harmony-aware MLX or GGUF/Ollama runtime | 63.39 GB MLX; Ollama `120b` manifest layers 65.37 GB |
| Nemotron 3.5 Super | Native Ollama model; verify Mac release and loaded backend | `120b` manifest layers 90.15 GB |

Sizes are decimal GB of files, **not runtime memory or tested performance**. Source revisions and qualifications are in the expanded report. A capacity-plausible artifact can still fail runtime admission or leave too little cache space.

## Scope and owner preferences

- **Capacity target: Apple M5 Max with 128 GiB of unified memory.** This does not establish the memory fit or speed of any model.
- Workloads: coding/agents, chat/reasoning, personal devices, and possible private sharing with friends.
- GLM remains in scope regardless of cloud catalogue labels. The owner reports a local run; its exact downloaded artifact and runtime are not yet identified.
- Qwen-model avoidance is a selection preference, not a verified training-data provenance guarantee. Other publishers can use Qwen-generated synthetic data.
- No official Qwen 4 release was verified in the inspected official catalogues. `qwen4_exp` is an internal architecture name used by **Qwen3.8-Flash-Next**; it is not proof of a separately released Qwen 4 product.
- Compatibility research distinguishes publisher documentation, source support, artifact availability, and user reports. The later Linux smoke fixture confirms one short reply only; it does not certify quality, throughput, long context, multi-user behavior or any Mac model/provider tuple.
