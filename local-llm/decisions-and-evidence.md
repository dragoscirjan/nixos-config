# Local LLM platform: T01 decisions and preserved evidence

**Historical decision record.** The [server scope reset](server-scope.md) supersedes these decisions where they conflict. Keep this record and its evidence; do not use it as the active product backlog.

**Status: owner-approved technical contract, 29 November 2026 (PR #32).** Supports the [specification](specification.md) and [acceptance matrix](acceptance-matrix.md) for [#16](https://github.com/dragoscirjan/nixos-config/issues/16). This is a technical decision/evidence record, not a final legal contract or implementation approval.

## 1. Authority and current state

[#15](https://github.com/dragoscirjan/nixos-config/issues/15) records the agreed initiative: owner-first CLI/API, three model families, named provider integrations, mandatory Nix integration, measured functional acceptance without a numeric SLA, and deferred friends/browser scope. It originally left technical specification and implementation unapproved; the later specification approval is recorded below. Implementation remains unapproved.

For the initial T01 draft the owner authorized documentation work, selected branch `docs/local-llm-t01-spec`, and selected `local-llm/` for the documents. That initial authorization did not approve the specification or grant implementation/execution/publication authority.

The owner subsequently requested a pull request for easier review, authorizing the documentation commit, branch push and creation of [PR #32](https://github.com/dragoscirjan/nixos-config/pull/32).

On 29 November 2026, the owner replied **“Approved :) Let me know when to merge :)”** after being asked to approve the contract with clearer wording, the one-large-model/one-generation starting policy, and acceptance-check updates to the existing GitHub issues. The reviewed PR baseline was commit `6e26bac1be27bc4ec82b1cac79dc96f0ff4d2c89`; this revision records that approval and the clarified requirement: **one API address, select a model, run it on the Mac, no hidden substitutions**. The serving application is an internal setup choice; multiple working setups per model are not required.

This is owner approval recorded from the working conversation, not a claim that a GitHub review was submitted. It authorizes these documentation/issue updates and their publication. It does not authorize merging, starting #17, installing dependencies, downloading/running models, delegation or system activation.

Repository inspection started from commit `1fec7cd1e5fd6c9fef92ee3a7f0402307a31d57c`. The initial working tree was clean. The six existing `local-llm/` reports are tracked in this checkout. The issue's earlier description of uncommitted research is historical; do not manufacture GitHub URLs for new unpublished files. Use relative links here and confirm publication separately.

T01 introduces only three specification documents and navigation/context in the research README. It changes no software, configuration, dependency declarations, model files, credentials or service state.

## 2. Confirmed scope; do not reopen by default

| Topic | Confirmed boundary |
|---|---|
| Host capacity | Owner-stated 128 GB Apple Silicon Mac. Exact chip/GPU/runtime remain qualification inputs, not a reason to replace the capacity target. |
| Model families | GLM-5.3-Flash; Ripple-65B as the dense comparison, including investigation of matching DFlash2; Qwen3-Coder-Next explicitly selected as a last resort. |
| Integrations | LM Studio/llmster, Ollama, llama.cpp, oMLX, MLX-LM, MLX-VLM, and attached OpenAI-compatible HTTP. Extensibility is not universal combination certification. |
| Ownership | Managed provider, attached provider, and managed model in attached provider; never stop unrelated resources. |
| Safety | One authoritative admission/ownership mechanism across platform paths; accurate identity, explicit unsupported errors, no automatic cloud/Qwen fallback. |
| Delivery | Private owner CLI/API first; Nix integration required. Friends/browser work is deferred under #30. |
| Acceptance | Functional checks plus actual Mac quality/resource/performance baselines. No numeric SLA or universal acceleration promise. |
| Framework | llamactl remains a candidate through T03. No mandatory stack of gateways and no new numerical inference engine. |

Other models and browser/gateway alternatives in the research remain useful context, not additions to the agreed initial-release acceptance scope. Qwen-selection preference does not certify the absence of Qwen-derived synthetic training data in other publishers' models.

## 3. Decision register

**Owner means the repository/platform owner.** Future task executors prepare evidence and recommendations; the owner makes scope, security, resource, quality and execution-approval decisions. No executor or subagent is assigned by this record.

### T01 decisions approved on 29 November 2026

- **D00 — approve the technical contract.** **Approved**, with the single-API wording clarified above and future decisions retained at their stated gates. Evidence: A00 and the owner approval record in section 1. This is not implementation approval.
- **D02 (policy portion) — initial admission policy.** **Approved:** keep one large model loaded, including its draft/head/cache/runtime budget, and generate one answer at a time across platform-controlled providers. Numeric memory/pressure/swap/deadline/queue limits remain pending before live qualification.

### Decisions due before the affected implementation or live qualification

| ID | Decision and recommended starting point | Owner and gate | Status / blocked work |
|---|---|---|---|
| D01 | Confirm actual qualification machine and whether `mac-m5` is the intended inference-service opt-in. Record actual hardware/OS/storage; preserve existing stores and keep `mac-m1` a client unless separately selected. | Owner; host identity before T02 native qualification, service opt-in before T12 activation planning. | Pending. A repository host label is not hardware evidence or activation permission. |
| D02 (limits portion) | Approve safe headroom, pressure/swap and disk stops, deadlines, bounded queue, and observation tools. Start conservatively with one generation; never disable guards to fit GLM. | Owner approves task executor's proposed limits before any live load/resource experiment. | Pending. Missing safety limits block live qualification. |
| D03 | Name representative owner clients and protocol needs; select a small public/sanitized coding/tool fixture set and quality criteria. Proposed initial total context/output caps: 4,096/512, then 8,192/1,024 if safe; three measured repetitions after recorded warm-up. | Owner; client protocol choices before T04 interface freeze, workload/test conditions before T09–T11. | Pending. These numbers are test conditions, not an SLA. Include template/tool overhead and the actual tokenizer. |
| D04 | Select private transport/access policy, bind addresses, inference/admin credential separation and secret provisioning. Prefer an existing approved private-access mechanism; do not add public ingress or a multi-user identity service by assumption. | Owner; before T13 remote-access tests and before any network exposure. | Pending. No private topology, credential value or public endpoint is recorded here. |
| D05 | Approve metadata retention and provider/cache handling. Proposed default: no prompt/response-body logs, redacted operational metadata, no server-side tools. Determine cache isolation, permissions and deletion scope before enabling persistent sensitive data. | Owner; before testing with personal data or accepting operational retention behavior. | Pending. Provider defaults must be inspected; do not delete existing stores as a test shortcut. |
| D06 | Select exact runtime/application/engine and model/converter/tokenizer/draft tuples; review licenses and any imported code. Prefer native model setups without optional acceleration for the first baseline. Inventory downloads and disk costs before requesting acquisition approval. Identify the owner's previous GLM artifact/runtime if available. | Owner approves selections and execution scope; task executor records provenance before installation/download/execution. | Pending. Source pins in the matrix are research candidates, not approved installs or weights. Missing earlier GLM details do not erase the owner report or block writing T01. |
| D07 | Qualify llamactl and a minimal adapter/admission architecture. Prove all platform start paths and attached-resource semantics. Adapt or reject the candidate if gaps cannot be closed without a justified component. | Owner reviews T03 findings after T02; no framework commitment required to approve T01 invariants. | Pending; the formal [D07 ADR](adr-0001-launcher-boundary.md) is Proposed. The expanded [Linux lifecycle proof](lifecycle.md) records routing, concurrent starts, busy switching, restart-with-orphan and three admission/recovery gaps. [Mac provider probes](provider-qualification.md) are prepared, not executed; native evidence and owner go/no-go remain open. Do not treat `max_running_instances: 1` as a complete cross-provider memory policy. |

### Decisions due before release or a final contract

| ID | Decision | Owner and gate | Status |
|---|---|---|---|
| D08 | Review actual Mac quality/latency/context/concurrency/resource baselines. Set final acceptance thresholds, supported versions/features, known limits and any feasibility re-scope. Acceleration/offload are separate profiles, not multiplied paper gains. | Owner, using T09–T13 results before final acceptance/contract. | Pending; no numeric SLA agreed. A blocked required family needs explicit owner re-scope, not silent substitution. |
| D09 | Accept operator handover, reinstall/start/stop/recovery/rollback evidence, external-artifact inventory and remaining risks. Obtain any needed legal/license review separately and authorize publication/application independently. | Owner at T14 and before any final contract or release action. | Pending. T01 is not a final legal contract. |

Approving T01 can retain future decisions with these owners and gates; it cannot imply that their recommendations or execution scopes are approved. A change to an already agreed requirement must be explicit and traced back to #15.

## 4. Preserved research and precedence

The research reviewed on 20 November 2026 is retained without rewriting its historical findings:

| Local source | Preserved purpose and qualification |
|---|---|
| [Baseline investigation](research.md) | Initial model/runtime/memory/speculation analysis. Its Qwen-first ranking is superseded by later owner scope, not adopted as a default. |
| [Baseline sources](sources.md) | Primary references, artifact snapshots, tokenizer comparisons and speculative-method limits. Includes pinned Qwen3-Coder-Next and 4-/6-bit conversions. |
| [Compatibility investigation](compatibility.md) | GLM local execution, Ripple native support and alternative-model comparisons; D/S/A/U distinctions. No local inference results. |
| [Expanded evidence register](expanded-sources.md) | Pinned models/runtime source, artifact sizes, source/documentation conflicts, licenses and evidence limits. |
| [Earlier interface investigation](interface.md) | Gateway/browser alternatives and lifecycle/API warnings. Its LiteLLM/Open WebUI preference is historical research, not the agreed launcher architecture. |

Precedence for this task: explicit owner decisions and #15/#16 scope -> this approved T01 contract -> research alternatives. Neither research recommendations nor specification approval grant implementation authority. Preserve primary-source conflicts and uncertainty instead of turning source recognition into certified compatibility.

The existing registers preserve these critical model references:

- GLM identity and local artifacts: [official model](https://huggingface.co/zai-org/GLM-5.3-Flash), [pinned low-bit GGUF](https://huggingface.co/unsloth/GLM-5.3-Flash-GGUF/tree/a38483c8cd5df544f53d70fb281afe97369d5ab6), [retained-MTP MLX](https://huggingface.co/Jundot/GLM-5.3-Flash-oQ2e-mtp/tree/1ded42263305c0389534aa9a0f8905d373ef1e19). See E01–E04 for pins and the oMLX offload documentation/source disagreement.
- Ripple identity/draft: [pinned official card](https://huggingface.co/ricursiveAI/Ripple-65B-Preview/blob/d58dbcf43344e27494a40cec6727e180450f4a6b/README.md), [matching official DFlash2](https://huggingface.co/ricursiveAI/Ripple-65B-Preview-DFlash2/tree/35609b3be3dd08a822b3ba1257c1ea5dd6f87632), [native MLX-VLM source](https://github.com/Blaizzy/mlx-vlm/blob/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/models/ricursive/README.md). Publisher multi-H100 evidence is not quantized-Mac correctness evidence.
- Qwen identity: [pinned Qwen3-Coder-Next card](https://huggingface.co/Qwen/Qwen3-Coder-Next/blob/a7fbcb5c0e12d62a448eaa0e260346bf5dcc0feb/README.md), [pinned 4-bit MLX conversion](https://huggingface.co/mlx-community/Qwen3-Coder-Next-4bit/tree/7b9321eabb85ce79625cac3f61ea691e4ea984b5). This is the named fallback family, not an arbitrary Qwen variant or a purported Qwen 4 release.

Existing model/source pins were carried forward from those registers, not all re-fetched on the T01 draft date. Their file-size observations are not memory measurements or audited quantization-quality results. The owner's local GLM run remains an owner report with unidentified artifact/runtime; it is neither dismissed as cloud-only nor called agent-verified.

## 5. Later launcher and admission findings

The following primary documentation was retrieved read-only on 28 November 2026. No commands from it were executed. GitHub links are pinned; vendor documentation is moving and must be version-qualified before implementation.

### L01 — llamactl custom backends

Source: [custom-backends.md at `d5080d98973dccee289e6166810c755cce39e6b8`](https://github.com/lordmathis/llamactl/blob/d5080d98973dccee289e6166810c755cce39e6b8/docs/custom-backends.md).

Preserved findings:

- Named `backends.custom` entries define a launched command; instances reference that entry and supply arguments.
- The managed server must listen on a TCP port, expose inference under `/v1/`, and provide a health endpoint that returns 2xx when ready. Arguments must carry the `{port}` placeholder; `{model}` is optional when a model is set.
- The launcher proxies `POST /v1/*` routes, which permits OpenAI-/Anthropic-style paths when the backend itself implements them. Proxying does not implement missing protocol semantics.
- Health checks gate instance readiness. An exact loaded-model identity check still needs qualification.
- First-start download/setup may exceed the start timeout. The platform must avoid implicit downloads during ordinary inference; documentation's suggested manual pre-warming is not execution approval.

Conclusion: credible launcher/process-routing candidate. This documentation does **not** prove attached desktop-provider ownership, per-model management inside attached providers, all client features, or cross-provider memory admission. These remain T03/adapter checks.

### L02 — llamactl instance-limit scope and bypass

Source: [managing-instances.md, “What the Limits Cover,” at the same revision](https://github.com/lordmathis/llamactl/blob/d5080d98973dccee289e6166810c755cce39e6b8/docs/managing-instances.md#what-the-limits-cover).

The source explicitly states:

> The limits apply to starts llamactl performs on its own: on-demand starts and startup auto-start. Explicit starts via the management API or Web UI skip them.

It also describes group/global instance counts with LRU eviction and says group limits apply to local instances; remote nodes manage their own resources independently. Inference API keys use the on-demand path, but administrative starts are a distinct case.

Conclusion: `max_running_instances` or a one-large-group setting alone does not satisfy the agreed admission requirement. Counts are not measured memory reservations, and framework-local limits do not govern independent LM Studio/Ollama/oMLX allocations. T03 must establish one authoritative mechanism for every platform start/load/restart path, constrain bypass surfaces, preserve attached ownership and test concurrent requests. Do not freeze an unverified workaround in T01.

### L03 — LM Studio management differs from inference

Source: [LM Studio REST API](https://lmstudio.ai/docs/developer/rest), moving documentation retrieved on the draft date.

The page documents native v1 REST API introduction with LM Studio 0.4.0, including model list/load/unload/download operations under `/api/v1/*`, and separate OpenAI-/Anthropic-compatible inference routes. Its feature comparison distinguishes custom tools and model-load/context controls by endpoint.

Conclusion: model management is not just another chat request, and authentication/lifecycle capabilities require endpoint- and version-specific qualification. The documentation's version statement is not a minimum qualified GLM/Ripple engine release. Inventory the app and selected embedded engine separately; do not activate download/MCP features merely because they exist.

### L04 — Ollama local-only and concurrency controls

Source: [Ollama FAQ](https://docs.ollama.com/faq), moving documentation retrieved on the draft date; earlier research context is E20/S05.

The FAQ documents loaded-model inspection, stop/unload behavior, keep-alive settings, local-only/cloud-disable configuration and request/model concurrency. It explains that parallel requests increase context-related memory requirements and that its own scheduler may queue/unload models according to capacity.

Conclusion: an adapter must qualify the exact daemon/runner/manifest, local-only configuration, load/release and concurrency behavior. Ollama's scheduler does not reserve capacity against independent providers. Model-family cloud listings do not prove or disprove a separate local artifact; verify active execution identity. Docker Desktop on macOS is not evidence of native Mac GPU acceleration.

### L05 — repository integration evidence

Inspected `flake.nix`, the two AI templates, `modules/darwin/home.nix`, `modules/darwin/common.nix`, `modules/darwin/homebrew.nix`, `hosts/darwin/mac-m5/configuration.nix`, and host import references at the starting commit.

Findings are mapped in specification section 8: eight AI-template-consuming outputs across Darwin/NixOS/standalone Home Manager; manual Darwin field consumption; existing NixOS Ollama service; separate user/service Ollama stores and GGUF directory; shared Homebrew ownership; no controller opt-in yet. This is static inspection, not a successful Nix evaluation or native service test.

## 6. Review and validation record

T01 owner approval (A00): **approved on 29 November 2026**, as recorded in section 1. All runtime acceptance checks A01–A28: **not run**. No tuple has been certified and no Mac performance result is reported.

Document-only validation observed on 28 November 2026:

- Passed `git diff --check`, new-file whitespace checks, final-newline checks and Markdown table-column checks.
- Passed 23 relative-link target checks; all nine requirement rows, 29 unique acceptance-check IDs and ten decision IDs are present.
- Confirmed all three model families, the seven integration categories and three ownership modes are covered. Reviewed draft/status boundaries, preserved sources and task-owned additions/README changes.
- Confirmed only four Markdown paths changed, no staged changes and no runtime/configuration/dependency changes. A basic private-path/credential-pattern check found no matches; this is not a security audit.
- Re-fetched the four later documentation sources L01–L04. Older model/runtime pins were preserved from the existing research, not exhaustively revalidated; no claim of complete external-link checking is made.

For the separately authorized PR publication, `nix flake check --no-build --no-write-lock-file` passed on the Linux runner with no lock-file change. Nix reported that incompatible `aarch64-darwin` checks were omitted. This does not constitute explicit evaluation of every custom Home Manager/Darwin output or native Mac validation.

The repository has no documentation build configured; `npm test` is a failing placeholder and was not run. Builds, native model tests, shell/Python application suites, duplicate-code and dependency audits were not run because no executable code, Nix configuration or dependency changed. No runtime acceptance check has passed by implication.

Follow-up validation on 29 November 2026 passed the documentation checks again, including all 23 relative links, complete R01–R09/A00–A28/D00–D09 identifiers, and agreement between the matrix and the task-scoped assignments for all 28 runtime checks in #17–#29. The Linux no-build/no-write-lock flake check passed again; Darwin/native-model validation remains unrun. Two verified PR review gaps were corrected: A14 now tests simultaneous requests to an already loaded model, and the switch sequence confirms old-model release before reserving/loading its replacement. These are contract/check corrections, not runtime test results.

Approval summary, 29 November 2026:

1. D00 is approved with one client-facing API address and no requirement to deliver multiple model/application setups per model.
2. D02's one-large-model/one-generation policy is approved; its numeric safety/queue limits remain pending.
3. Acceptance checks are assigned to the existing task issues; see the issue mapping in the acceptance matrix. Implementation and live qualification still require separate authorization.
4. The required families/integrations remain in scope without promising every combination, a selected framework or a numeric SLA.

The owner subsequently merged PR #32 and authorized starting #17 on 29 November 2026; #16 was then closed as completed. That later work has its own scope and evidence in the [qualification guide](qualification.md). The T01 approval itself did not authorize installation, model execution or system activation.
