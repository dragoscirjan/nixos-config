# Local LLM platform: T01 compatibility specification

**Historical contract.** The [current server scope](server-scope.md) replaces this document as the product specification. The original agreement and identifiers below remain for traceability.

**Status: owner-approved technical contract, 29 November 2026 (PR #32).** This specifies required behavior, not implemented software. Approval covers the clarified single-API contract and initial safety policy; later implementation choices, live tests and system changes remain separately gated.

- Scope authority: [initiative #15](https://github.com/dragoscirjan/nixos-config/issues/15).
- Deliverable: [T01 / #16](https://github.com/dragoscirjan/nixos-config/issues/16).
- Review alongside the [acceptance matrix](acceptance-matrix.md) and [decisions and evidence](decisions-and-evidence.md).

## 1. Outcome and boundaries

Provide one owner CLI/API over existing local inference providers. **Use one API address, select a model, and run it on the Mac without hidden substitutions.** The application that runs the model is an internal setup choice, not another API address the client must select. Comparing possible setups during qualification does not require delivering several setups for each model. The initial inference host is the owner's stated **128 GB Apple Silicon Mac**; the owner's other machines are private clients. The host name in the repository does not establish its actual chip, GPU, OS, available memory, or performance. Record those during authorized qualification without reopening the agreed capacity target.

The three required model families are GLM-5.3-Flash, Ripple-65B, and Qwen3-Coder-Next. Qwen requires explicit selection and is a last-resort option, never an automatic fallback. Each model must run on the Mac through that same API, with a tested baseline without optional acceleration. If a model cannot run acceptably, report an explicit feasibility blocker to the owner for re-scope. A blocker is not an accepted substitute.

Integrations cover LM Studio/llmster, Ollama, llama.cpp, oMLX, MLX-LM, MLX-VLM, and an attached OpenAI-compatible HTTP provider. Integration means a provider adapter with declared capabilities; it does not certify every model on that provider.

Required outcomes include lifecycle ownership, coordinated admission, accurate execution identity, private owner access, Nix integration, measured Mac baselines, and operational evidence. Friends' accounts, browser UI, public hosting, billing, training, Windows-native hosting, multi-host GPU scheduling, and universal model certification are excluded from the initial release. There is no numeric performance SLA.

The owner authorized recording this approval, clarifying the wording, updating the existing GitHub issues and publishing the documentation through PR #32. This is not permission to merge, install dependencies, download weights, execute imported code, run models, tune the system or activate configurations. Later tasks retain their own execution gates.

## 2. Architecture contract, not a framework selection

The logical flow is owner client -> authenticated controller -> selected provider adapter -> existing inference runtime. Administration is a separately authorized surface. Profiles and certification records are controller-owned data; weights and provider stores keep their existing ownership.

The controller resolves a versioned profile, checks permissions and capabilities, reserves host capacity, prepares the permitted resource, waits for verified readiness, and routes inference. It reconciles state and releases only what it owns.

T03 / #18 will qualify whether llamactl can supply the launcher/routing foundation and which adaptations are necessary. Its custom-backend documentation supports process launch, health checks, and proxying; it does not establish the required attached-provider semantics. Its ordinary instance limits also exclude explicit management starts. Every platform launch path must satisfy section 5 regardless of framework choice. See evidence L01–L02 in the decision record.

Do not mandate LiteLLM, llama-swap, Open WebUI, another gateway, or a custom inference engine. Add a component only to meet a demonstrated contract gap. Native Mac acceleration must be qualified natively, not inferred from a Linux container or CUDA recipe.

## 3. Versioned profiles and capability semantics

A profile revision is immutable. Changing an artifact, runtime, template, quantization, acceleration mode, or resource policy creates a new revision. An alias may select a revision, but each accepted request is pinned to the resolved revision; alias changes do not alter an active request.

The proposed profile record contains:

| Field group | Required meaning |
|---|---|
| Identity | Profile ID, schema version, revision, optional aliases, enabled state, certification record ID. |
| Target | Exact model publisher/repository and immutable revision or manifest digest; local file/shard checksums; quantization/conversion recipe; tokenizer and chat-template revisions. |
| Execution | Provider adapter/version, application version, underlying engine/build, platform, local endpoint reference, and provider instance identifier. Application and embedded engine versions are separate. |
| Mode | Target-only, native MTP, matching DFlash2, or separately qualified offload; draft artifact/revision and parameters where relevant. No unspecified optimization stack. |
| Ownership | One of the three modes in section 4, plus permitted provider/model resource identifiers. |
| Limits | Validated context/output limits, request/queue/startup deadlines, generation concurrency, memory reservation and safety policy. Unknown qualification values are not usable production defaults. |
| Capabilities | Per-feature support, constraints, and evidence; text chat, streaming, tools, cancellation, reasoning separation, and optional features are separate entries. |
| Storage/security | Existing model-store references, writable state/cache references, secret references, private connection policy, and local-only policy. No secret values. |

A feature state is `supported`, `unsupported`, or `unqualified`. `Supported` requires evidence for that exact certified profile; upstream documentation alone is insufficient. Unqualified features fail closed on the certified owner interface. Expose reasons and conditions rather than treating OpenAI compatibility as complete feature equivalence.

The initial contract requires text chat, streaming, tool-call round trips, correct model-specific formatting, cancellation, and explicit errors. Images, structured output/JSON Schema, Responses API, Anthropic-native protocol, embeddings, batching, and usage accuracy need their own declarations. Do not imply they are supported merely because a related runtime offers them. A chosen owner client that requires an optional protocol makes that route an explicit qualification requirement; see D03.

## 4. Ownership and adapter contract

| Mode | Platform authority | Required preservation |
|---|---|---|
| Managed provider | Start and stop the specifically recorded provider process/service; load and release its owned model allocations. | Never identify a process by name alone or stop other provider instances. |
| Attached provider | Connect, inspect where permitted, and send inference to an existing allocation. | Do not start/stop the provider or unload pre-existing models. Reject work if safe admission or identity cannot be established. |
| Managed model in attached provider | Load/release an explicitly delegated model allocation using the provider management API. | Keep the provider and every unrelated allocation running. A shared model name alone does not establish ownership. |

Before attachment, snapshot relevant resource IDs and record the explicit delegation. If a provider cannot distinguish an owned allocation from shared/pre-existing state, destructive release is unsupported; decline the managed-model mode rather than guessing. Reconnecting does not confer ownership.

The provider adapter has a versioned contract for discovery/identity, capability inspection, provider readiness, model readiness, permitted prepare/load, inference/stream, cancellation, permitted release/unload, and reconciliation. Return stable instance/allocation handles and operation outcomes. Report unsupported management operations explicitly. A new adapter must not require a client protocol change.

Adapters must distinguish downloaded models from loaded allocations and a listening HTTP server from a ready selected model. Managed process creation uses reviewed executable paths and argument arrays, not request-supplied shell commands. Normal inference never installs a runtime or downloads missing weights.

Qualification must cover:

| Integration | Boundary to establish |
|---|---|
| LM Studio/llmster | Application, embedded runtime and model-allocation identity; GUI/headless management authority; preservation of unrelated loads. Native `/api/v1/*` management and OpenAI-compatible inference are different APIs. |
| Ollama | Daemon ownership, exact local manifest, runner identity, load/unload and keep-alive policy, concurrency, and local-only enforcement. |
| llama.cpp | Owned llama-server process, exact build/flags, GGUF shards, model readiness and process termination. |
| oMLX | Service and model-pool ownership, exact MLX dependency versions, cache/memory controls, model-specific MTP/offload gates. |
| MLX-LM | Exact serving entry point/build, owned process, supported target architecture and cancellation. Do not inherit MLX-VLM support claims. |
| MLX-VLM | Exact native architecture/server build, target/draft compatibility, owned process and cancellation. |
| Attached OpenAI-compatible HTTP | Declared protocol subset, identity/provenance evidence and local-only trust boundary. Inference compatibility does not grant management authority. |

## 5. Admission, readiness and recovery

**Owner-approved initial policy:** keep one large model loaded and generate one answer at a time across platform-controlled providers. The model's draft, prediction head, runtime buffers, cache and offload residency all belong to the same budget. D02's policy portion is approved; numeric queue and resource thresholds still require safe qualification planning.

One authoritative admission mechanism must serialize all platform resource-increasing paths: explicit CLI/API load/start, inference-triggered load, model switch, service startup/preload, auto-restart, recovery, and managed-model loading in an attached provider. Do not rely solely on per-provider concurrency or launcher instance counts. Disable or constrain competing autoload policies within the platform's authorized resources.

Logical sequence:

1. Resolve the profile, authenticate/authorize, validate inputs and capability/limit constraints.
2. Serialize capacity-changing operations under the authoritative admission mechanism. Inspect current ownership and allocations; reconcile uncertainty before changing resources.
3. For a model switch, retain admission authority while draining/cancelling and releasing the previous owned allocation. Keep its reservation until release is confirmed. If release fails or remains uncertain, block the replacement. Do not reserve or load the replacement first.
4. With the previous allocation released, atomically reserve capacity for the selected model and record operation/resource handles before launch/load. Concurrent starts must not both pass an unchecked capacity observation or enter between a switch's release and replacement reservation.
5. Prepare only authorized resources and verify the exact model identity and readiness within a bounded deadline.
6. Route generation under its concurrency, context, output and lifetime limits. A second request, including one for the same already loaded model, must wait within the approved queue limit or receive an honest busy error; it must not start another active generation.
7. Whenever an allocation is released, release its reservation only after release is confirmed. On timeout, crash, or uncertain provider state, retain an unavailable/uncertain reservation and block unsafe replacement until reconciliation.

Proposed states are `inactive`, `reserved`, `starting`, `ready`, `busy`, `releasing`, and `failed/uncertain`. State changes must be inspectable and retry-safe. The exact persistence/locking mechanism is a T03/T05 design result, not prescribed here.

Account for external allocations and memory pressure without claiming control over unrelated software. If observation is unavailable or headroom is unsafe, refuse the operation; do not stop an unrelated process, disable memory guards, raise wired-memory limits, or silently substitute a smaller/cloud/Qwen model. Arbitrary manual actions outside the platform cannot be physically prevented by this controller; detect observable changes and fail closed. Record that limitation.

Crash reconciliation must verify process/allocation identity before re-adoption or cleanup. Controller/provider restarts and repeated release/cancel calls must not create duplicate allocations, free another operation's reservation, or stop pre-existing resources. Do not automatically replay an interrupted generation or partially streamed tool call.

## 6. Owner CLI/API behavior

The following is a **proposed semantic surface**, not installed commands, endpoint paths, or a chosen executable name. T04 may select framework-compatible names without weakening these behaviors.

| Operation | Required behavior |
|---|---|
| List/inspect profiles | Return revision, declared capabilities, certification status, readiness, limits and identity; distinguish configured from loaded. |
| List/inspect providers | Show ownership mode, connection state and authorized allocations without exposing credentials. |
| Prepare/load | Administrative action; acquire admission, enforce ownership, and return an operation ID/state or a bounded error. No implicit installation/download. |
| Infer | Require explicit profile selection or an owner-approved visible default. Pin the revision, enforce local-only routing and reject unsupported parameters before generation. |
| Stream | Preserve order, content/tool-call IDs and argument fragments, finish reasons, errors and reasoning separation. Do not retry after partial output automatically. |
| Cancel | Accept a request handle and propagate cancellation to the backend. Stop new output and confirm backend work has stopped within the qualified deadline. A closed client socket alone is insufficient evidence. |
| Release/unload | Administrative action; release only delegated resources, verify release, and report an explicit unsupported/conflict error when safe unload is unavailable. |
| Inspect operation | Return request/operation ID, state, resolved profile revision, actual execution identity, error and cancellation/release outcome. |

CLI operations and API operations must have the same authorization and admission checks. CLI failure exits nonzero and exposes the same stable machine-readable error code as the API. Human-readable details must not leak credentials, prompt bodies or private paths.

Provide an OpenAI-compatible model-list/chat-completions route for qualified clients, with streaming and tool round trips. Keep any richer identity/capability metadata in a documented companion inspection surface or compatible extension. Do not overload the response's `model` string with an unverified alias and call it actual execution identity.

The execution record includes the requested alias, resolved profile/revision, actual model artifact/quantization, provider application, engine build, template, acceleration/draft mode and request ID. Return or associate it with both streaming and non-streaming requests. If the provider cannot establish the required identity, mark it unqualified and reject certification.

Stable proposed error categories: `unknown_profile`, `profile_unqualified`, `unsupported_feature`, `invalid_request`, `unauthenticated`, `forbidden`, `provider_unavailable`, `not_ready`, `admission_denied`, `resource_conflict`, `deadline_exceeded`, `cancelled`, and `backend_failure`. The eventual protocol mapping must distinguish client errors, authorization failures, busy/resource limits and backend failures. Include a safe retry indication; never transparently change model, mode or provider.

The server returns model-generated tool calls as data. It does not execute code, filesystem operations, MCP tools or web searches. Client-side tool execution requires separate client authority.

## 7. Private access, secrets and data

Initial access is for the owner, not a multi-user sharing service. Use authenticated private transport from the owner's other machines; keep raw backend and management ports inaccessible to inference-only clients. Bind/listen addresses, transport choice, firewall/access policy and credential delivery require D04 before remote qualification. A bearer token is not a firewall.

Separate inference permission from model/provider/profile administration. Test both permitted and denied operations, including direct backend bypass. Fail closed when a credential is missing or invalid; do not add a public unauthenticated fallback during troubleshooting.

Keep credential values outside Git and the Nix store. Configuration contains references to separately provisioned secrets, not literals. Redact credentials, private endpoint details and personal paths from shared evidence. No prompt/response body logging by default; define metadata retention and cache/state deletion in D05. Provider-side logs and RAM/SSD caches also count. Do not claim controller settings override every provider's retention behavior without testing.

Local-only requires a certified local execution route and verified provider configuration; a localhost proxy or a cloud-labelled catalogue is not proof either way. Ordinary inference must not trigger cloud routing, automatic Qwen fallback, downloads, or unrelated integrations. Any network observation test needs its own approved, non-sensitive scope.

## 8. Nix, host consumers and storage ownership

The opt-in qualification outputs do not activate a controller or change host services. Later integration must preserve the following boundaries:

| Path | Current role and constraint |
|---|---|
| `flake.nix` | Owns inputs, package sets and module arguments. Both `x86_64-linux` and `aarch64-darwin` declare an opt-in `local-llm-qualification` shell and a `llamactl-qualification` package. These qualification outputs do not install or activate a controller on any host. |
| `modules/templates/app/ai-llm-basic.nix` | Branches on `isHomeManager`; provides koboldcpp, llama-cpp, ollama and whisper-cpp plus conditional Linux GPU packages. Its NixOS branch already enables `services.ollama`. Its Home Manager branch supplies packages, storage variables and GGUF-directory activation, not an Ollama service declaration. |
| `modules/templates/app/ai-llm.nix` | Adds LM Studio and imports the basic template when consumed as a module. |
| `modules/darwin/home.nix` | Manually consumes basic-template packages, session variables and directory activation, plus the extended template's packages. Importing the latter as a function does not recursively merge its `imports`. Preserve these explicit exports. |
| `modules/darwin/common.nix` / `homebrew.nix` | Shared by both Macs; integrates Home Manager and Homebrew. Keep platform/service choices in the proper layer; do not silently add servers or package-manager fallbacks to both hosts. |
| `hosts/darwin/mac-m5/configuration.nix` | Imports the shared Darwin configuration; comments describe future LLM-server intent, not an enabled controller. Proposed inference-host opt-in needs owner confirmation in D01. |

Current AI-template consumers, traced statically from host imports:

| Output keys | Consumption |
|---|---|
| `darwinConfigurations.mac-m1`, `darwinConfigurations.mac-m5` | Shared Darwin Home Manager path above. |
| `nixosConfigurations.tw-nixos` | Extended template imports basic template; includes existing NixOS Ollama service behavior. |
| `homeConfigurations."dragosc@tw-fedora"`, `"dragosc@tw-ubuntu"`, `"dragosc@tw-omarchy"` | Extended application template as a Home Manager module. |
| `homeConfigurations."dragosc@wsl-ubuntu"`, `"dragosc@wsl-fedora"` | Basic application template as a Home Manager module. |

The other current NixOS and standalone VM outputs do not import these AI templates. Re-map consumers before any later shared-module change. Existing client packages do not opt a host into controller/provider services.

Storage constraints:

- Preserve the NixOS service-owned Ollama store `/var/lib/ollama/models` and Home Manager's user-owned `$HOME/.ollama/models` (`OLLAMA_MODELS`). Ollama's manifest/blob store is not a generic GGUF folder.
- Preserve the configured GGUF location `$HOME/Models/gguf` (`LLAMA_CACHE`; the NixOS expression derives the user's home). LM Studio directory selection and other tools' model paths still need explicit configuration; do not infer universal sharing from an environment variable.
- Inventory existing MLX weights, drafts, provider caches, controller state and logs before assigning writable directories. Do not relocate, delete, convert or duplicate stores as part of ordinary inference.
- Keep mutable weights/cache/state and secrets out of the Nix store. Use references and documented ownership/permissions. No automatic model preloading/download during normal requests or activation.

T02 / #17 must inventory the qualification tooling and dependencies without prematurely freezing the launcher. T12 / #27 must declare approved controller/runtime dependencies, package reproducible tooling where feasible, and add explicitly opted-in service/environment integration. Existing declarations should be reused, not duplicated. Inventory external GUI applications, embedded engines and model artifacts with version/revision/checksum, acquisition method, license, owner and update policy. A declared external download is not proof of Nix reproducibility.

Later Nix changes require the applicable `VALIDATION.md` checks and affected-output evaluation, including both Macs and the Linux consumers when shared templates change. Evaluation/building do not authorize activation; unavailable platform checks remain unrun, not passed.

## 9. Certification and qualification protocol

Use separate evidence levels and certification tiers. Existing research's documented/source/artifact evidence is not certification. The [matrix](acceptance-matrix.md) defines exact candidate routes, feature scopes, checks and downstream task ownership. No combination is certified by T01.

The qualification protocol must:

1. Record the actual Mac, OS, available storage/memory, runtime/dependency versions, artifact checksums, templates and settings. Preserve the owner's earlier local GLM report without inventing its missing runtime/artifact.
2. Review runtime/model/draft/converter licenses and imported code before execution. Obtain approval for installation, downloads, model tests and resource/network observation separately.
3. Use a small versioned, non-sensitive fixture set: coding patch with known tests, multi-turn tool selection/arguments/results, chat/reasoning formatting, streaming, cancellation, invalid parameters and boundary lengths. Record expected outcomes before execution; use client-side stub tools, not unrestricted shell access.
4. Establish a target-only reference for each family before acceleration. Proposed starting conditions are one generation, a 4,096-token total context cap with at most 512 generated tokens, then an 8,192-token total cap with at most 1,024 generated tokens if admission permits. Count rendered template/tool overhead in the prompt allowance. These are test conditions for D02/D03 review, not promised usable context or delivery SLAs.
5. Separate service/model cold start, warm resident generation, cache-disabled/reused prompts and model switches. Propose three measured repetitions per fixture/configuration after an explicitly recorded warm-up; keep individual results, failures and distributions rather than a best-only score. Do not flush OS caches or change system memory settings without approval.
6. Measure readiness/load/release and first-token latency, prompt/decode timings or honest end-to-end task latency, output token counts, peak process/Metal/host memory observations, memory pressure and swap delta. Note measurement tools and blind spots; do not add overlapping memory counters or equate file GB with resident memory.
7. Set safety stops before live execution: approved headroom/pressure/swap, disk reserve, request/start/release deadlines, context/output caps and bounded queue. Missing safety thresholds block a live run. Abort on violated limits; no guard bypass or automatic retry with another model.
8. Qualify GLM native MTP and Ripple DFlash2 independently against their exact target-only configuration. Record active runtime mode, target/draft compatibility, tokenizer/stops, verification/acceptance diagnostics, quality and latency, including tool arguments, termination and cache/state behavior. Under deterministic greedy conditions, compare token sequences where supported; investigate mismatches rather than asserting exactness. For stochastic modes, record seeds/sampling and use a justified distribution/quality check, not a claim that one matching answer proves correctness. Lack of observability or adequate validation leaves acceleration unqualified. Offload and combined optimizations need their own evidence.
9. Have the owner review workload quality and measured baselines, then set context/concurrency/latency/resource targets for any later final contract. Neither publisher benchmark scores nor paper speedups supply an SLA.

## 10. T01 review gate and downstream handoff

The owner approved T01 on 29 November 2026 after reviewing the plain-language contract and initial safety rule. The reviewed starting point was PR #32 at commit `6e26bac1be27bc4ec82b1cac79dc96f0ff4d2c89`, with the single-API clarification and safety-policy approval recorded in this revision. R01–R09 map to planned checks, and later decisions retain their owners and gates. The owner subsequently merged PR #32 and #16 was closed as completed. That specification approval does not mark any runtime test passed; separately authorized #17 work is described in the qualification guide.

T02 consumes the approved scope to prepare a Nix-managed qualification environment. T03 qualifies launcher/admission/adapter architecture. T04–T08 implement profiles, CLI and lifecycle/provider integration. T09–T11 qualify model families and acceleration. T12 completes Nix integration; T13 verifies private access and cross-provider behavior; T14 completes operator evidence and handover. The corresponding issues are #17–#29. Technical approval does not authorize any of these executions automatically.

The [decision record](decisions-and-evidence.md) separates choices needed for specification approval from those due before qualification or a final contract. Specification approval is recorded; future qualification and final-release decisions remain pending.
