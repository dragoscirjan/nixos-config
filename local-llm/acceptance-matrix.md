# Local LLM platform: compatibility and acceptance matrix

**Historical acceptance matrix.** Use the [current server release checklist](server-scope.md#accept-the-first-release-slice) for new work. The original check IDs and results remain for traceability, not as release gates.

**Status: owner-approved acceptance contract, 29 November 2026 (PR #32). Full runtime acceptance remains unqualified; preliminary Linux observations do not certify Mac tuples.** Read with the [specification](specification.md) and [decisions and evidence](decisions-and-evidence.md). Scope comes from [#15](https://github.com/dragoscirjan/nixos-config/issues/15); this is the approved T01 / [#16](https://github.com/dragoscirjan/nixos-config/issues/16) acceptance contract.

## 1. Evidence and certification

Research evidence retains its original meanings: **D** documented, **S** inspected source support, **A** artifact metadata, **U** unqualified, and **owner report** not independently reproduced. These labels are not passing test results.

Approved certification criteria (no model or integration is certified yet):

| Tier | Evidence needed | What it does not establish |
|---|---|---|
| E0: research candidate | Attributed source/artifact evidence and explicit gaps. | No working adapter or local model run. Every current candidate is at most E0. |
| C1: adapter verified | Versioned adapter contract, ownership/error/admission tests, and authorized live lifecycle/inference evidence for the provider's declared scope. | No blanket support for other models, provider modes, or versions. Mock-only results are insufficient. |
| C2: local target certified | C1 plus exact target-only tuple passes required feature, quality, local-only and resource checks on the actual Mac. | No acceleration, offload, long-context or concurrency claim beyond measured limits. |
| C3: additional mode certified | C2 target reference plus independent correctness/quality/resource/performance evidence for an exact MTP, DFlash2 or offload configuration. | No universal speedup or permission to stack modes. Record offload as a capacity mode, not automatically an acceleration. |

A certified tuple contains profile revision, target and tokenizer/template revisions, quantization/converter, provider application and embedded engine/build, runtime dependencies, OS/hardware, ownership mode, context/output/concurrency/resource limits, and optional draft/mode parameters. Record result IDs and fixture/harness revisions. Updates require impact review and applicable requalification; a moving model tag or application name is not a tuple.

Capability results within each tuple are independently `supported`, `unsupported`, or `unqualified`, with constraints and check IDs. Unqualified required capabilities block C2. A documented optional limitation can be accepted only with explicit errors and an owner-approved scope; do not silently waive required streaming, tools, cancellation or identity.

## 2. Model/provider coverage

This grid compares possible internal model/application setups, **not separate client API addresses or certified support**. The required result is one API address from which the owner selects a model. Multiple working setups for the same model are not required. All cells remain unqualified; `candidate` means a setup is worth investigating, not proof that it loads.

| Required integration | GLM-5.3-Flash | Ripple-65B | Qwen3-Coder-Next |
|---|---|---|---|
| llama.cpp | Candidate: GGUF and source architecture, GLM-01. | Candidate: GGUF and source architecture, RIP-01. | Target-only family path; exact GGUF tuple still to select, QWN-02. |
| LM Studio/llmster | Owner local-run report plus conditional GGUF path, GLM-02; packaged engine unknown. | Conditional GGUF path, RIP-02; packaged engine unknown. | Documented ecosystem path; exact artifact/engine unknown, QWN-02. |
| Ollama | Public cloud listing is not a certified local route; exact local tuple unknown. | Exact local tuple unknown. | Qualify the exact Coder-Next local tag/import, manifest and runner, QWN-03; not an arbitrary Qwen variant. |
| oMLX | Source/artifact-backed target/MTP and experimental offload candidates, GLM-03/04/05. | Exact exposed native Ripple route unknown; upstream MLX-VLM alone is insufficient. | Source-backed target-only candidate, QWN-01; installed dependency tuple unknown. |
| MLX-LM | No native GLM5-Next route identified in the inspected snapshot; do not enable on that assumption. | No native Ricursive route identified in the inspected snapshot; community custom-code route requires separate review. | Native target-only candidate, QWN-01. |
| MLX-VLM | Native architecture candidate, GLM-06; exact conversion/server tuple untested. | Native target-only and matching DFlash2 candidates, RIP-03/04. | Native target-family candidate, QWN-01; exact serving tuple untested. |
| Attached OpenAI-compatible HTTP | Possible route only through a proven local backing provider; identity and feature scope must be established. | Same; not another numerical engine or an automatic certification. | Same, with explicit Qwen selection; no hidden fallback. |

Provider adapter integration remains required even where one model combination is unsupported. Explicitly reject unimplemented combinations. Do not add unrelated models to the initial release to hide a required family's feasibility blocker.

### Candidate setup/version/artifact register

These are recorded research snapshots, not selected installed versions or minimum supported releases. Full source links and revision details remain in [expanded sources](expanded-sources.md) and [baseline sources](sources.md). All rows have **certification pending**.

| Setup ID | Target / quantization / artifact revision | Provider/runtime snapshot or version boundary | Qualification scope |
|---|---|---|---|
| GLM-01 | Unsloth GLM-5.3-Flash GGUF UD-IQ2_XXS, `a38483c8cd5df544f53d70fb281afe97369d5ab6`; 101.84 GB files. | llama.cpp `29b52d398b294509746ec0a3f28948a3107c0213` has architecture evidence; packaged build/flags pending. | Target-only baseline candidate; low-bit quality and memory fit untested. |
| GLM-02 | Same exact GGUF candidate as GLM-01, not a cloud catalogue entry. | LM Studio/llmster application and selected GGUF engine versions pending; upstream source is not the packaged engine. | Alternative baseline setup; identify the earlier owner run if possible. |
| GLM-03 | Jundot oQ2e-MTP, `1ded42263305c0389534aa9a0f8905d373ef1e19`; 110.30 GB files. | oMLX source `9d0f474bcb698d123c9eafdae683d613a58ebcd2`; selected app/MLX dependencies pending. | First prove the target-only reference with MTP disabled. Tight headroom; fit not promised. |
| GLM-04 | Same target as GLM-03; retained native MTP head and mode pinned separately. | Exact oMLX/MLX dependency tuple and activated head/settings pending. | Additional native-MTP profile only after GLM-03 passes. No assumed speed gain. |
| GLM-05 | Jundot oQ4e-MTP, `3b7a583188e4cacf1cfa61de7f075fbb18664dd9`; 186.40 GB files. | Same oMLX source snapshot, checkpoint eligibility and dedicated adapter require qualification. | Optional experimental expert-offload capacity route; not required to establish the first target-only baseline. Separate approval/storage budget. |
| GLM-06 | Selected compatible low-bit MLX artifact; GLM-03 is a candidate, not proven interchangeable. | MLX-VLM `22592742ba2b9c56acd37982e0dacd5f61b662ee` has native GLM/MTP source; installed server/dependencies pending. | Alternative native route; target-only before any MTP certification. |
| RIP-01 | AtomicChat conventional `Ripple-65B-Preview-Q4_K_M.gguf`, `df550a7178a87bbfb6ee2bdbd37603c553d536ee`; 38.80 GB. | llama.cpp snapshot above; exact packaged build pending. | Target-only dense comparison; no substitution of `AD-` variants. |
| RIP-02 | Same exact conventional GGUF as RIP-01. | LM Studio/llmster embedded engine and application versions pending. | Alternative baseline setup, conditional on packaged architecture support. |
| RIP-03 | frogggias Ripple MLX 4-bit, `4a33b33f043f41a51ae7236edd440d64cfa7cc94`; 36.44 GB. | MLX-VLM snapshot above has native Ricursive implementation; installed dependency tuple pending. | Target-only through reviewed native loading, not automatic checkpoint Python execution. |
| RIP-04 | Exact RIP-03 target plus official DFlash2 draft `35609b3be3dd08a822b3ba1257c1ea5dd6f87632`; draft files 8.08 GB. | Native MLX-VLM verifier/drafter snapshot above; target/draft revision and conversion compatibility remain unproven. | Independent DFlash2 correctness and latency comparison; publisher H100 results do not certify this target. |
| QWN-01 | mlx-community Qwen3-Coder-Next 4-bit, `7b9321eabb85ce79625cac3f61ea691e4ea984b5`; 44.84 GB. | MLX-LM `2d4df8d94a80c0f9f8794e54fafee08728b04fc6`, MLX-VLM or oMLX snapshots above; qualify each separately. | Explicit-selection target-only baseline. 6-bit is a separate candidate revision, not an automatic upgrade. |
| QWN-02 | Exact Coder-Next GGUF revision/quantization/checksums pending selection. | llama.cpp or LM Studio exact engine/application tuple pending. | Alternative only after artifact provenance and native support are established. |
| QWN-03 | Exact local Coder-Next Ollama manifest/quantization pending; the research's gpt-oss/Nemotron manifests are not substitutes. | Ollama source snapshot `5187f59581d5a3d502f8d89550f12314063c3a96` is research context, not a qualified Coder-Next runner release. | Explicit local-only target route, including daemon lifecycle and cloud-disable tests. |

File sizes are decimal GB, not resident memory. Inventory exact shards and checksums before use. No download or installed runtime is implied by this table. The source snapshot may be replaced after review, with the change and resulting tests recorded.

### Per-tuple feature record

Every candidate needs a completed record for: text chat; streaming/finish reasons; tool-call arguments/IDs and multi-turn results; reasoning/template/stops; backend cancellation; actual execution identity; local-only routing; readiness/load/unload authority; admission/recovery; and qualified resource/context limits. All are currently **unqualified**, not `supported`.

Record images, structured output, Responses API, Anthropic protocol, accurate usage and batching separately when required. State an explicit rejection for every unimplemented feature; do not present empty cells as implied support.

## 3. Requirement traceability

| Requirement from #15 | Specification section | Planned checks | Primary downstream task issues |
|---|---|---|---|
| R01: one owner CLI/API and private cross-machine access | 3, 6, 7 | A01, A02, A04, A20, A21 | T04 #19; T13 #28 |
| R02: three local model-family baselines, explicit Qwen | 1, 3, 9 | A02, A08, A09, A25, A26 | T09 #24; T10 #25; T11 #26 |
| R03: named lifecycle adapters and extension contract | 2, 4 | A03, A10, A11, A12, A13 | T03 #18; T06 #21; T07 #22; T08 #23 |
| R04: ownership/readiness/cancellation/admission/recovery | 4, 5, 6 | A06, A07, A10–A19 | T03 #18; T05 #20; T06–T08 #21–#23 |
| R05: owner authentication/private inference-admin separation | 6, 7 | A20, A21, A22 | T04 #19; T13 #28 |
| R06: Nix dependencies/packages/services/platform validation | 8 | A23, A24 | T02 #17; T12 #27 |
| R07: versioned identity/capabilities/errors/no silent fallback | 3, 6, 7 | A01–A09, A17, A22 | T04 #19; T08 #23; T13 #28 |
| R08: actual Mac quality/resource/performance evidence | 9 | A25, A26, A27 | T09–T11 #24–#26; T13 #28 |
| R09: tests/provenance/operator docs/contract evidence | 8, 9, 10 | A00, A23–A28 | T01 #16; T02 #17; T12–T14 #27–#29 |

R10 (friends/browser UI) is deferred to #30 and does not block initial-release acceptance.

### Acceptance checks in the existing issues

The issues below track their task's contribution to the checks; a shared check ID does not require every task to repeat the full end-to-end test. #28 verifies integrated behavior, and #29 consolidates the evidence. Existing dependencies and execution-approval boundaries remain in force. All task checklists stay unchecked until evidence exists.

| Issue | Acceptance checks in task scope |
|---|---|
| [#17](https://github.com/dragoscirjan/nixos-config/issues/17) | A23, A24 |
| [#18](https://github.com/dragoscirjan/nixos-config/issues/18) | A03, A06, A10, A11, A12, A14, A15, A16, A18, A21, A23 |
| [#19](https://github.com/dragoscirjan/nixos-config/issues/19) | A01, A02, A03, A04, A05, A07, A08, A09, A21, A22 |
| [#20](https://github.com/dragoscirjan/nixos-config/issues/20) | A06, A07, A10, A11, A12, A14, A15, A16, A17, A18, A19 |
| [#21](https://github.com/dragoscirjan/nixos-config/issues/21) | A03, A04, A05, A06, A08, A09, A10, A11, A12, A13, A15, A16, A17, A18, A22, A23 |
| [#22](https://github.com/dragoscirjan/nixos-config/issues/22) | A03, A05, A06, A09, A10, A11, A12, A13, A16, A17, A18, A22, A23 |
| [#23](https://github.com/dragoscirjan/nixos-config/issues/23) | A03, A05, A06, A08, A09, A10, A11, A12, A13, A15, A16, A17, A18, A22, A23 |
| [#24](https://github.com/dragoscirjan/nixos-config/issues/24) | A02, A05, A06, A08, A09, A25, A26, A27 |
| [#25](https://github.com/dragoscirjan/nixos-config/issues/25) | A02, A05, A06, A08, A09, A25, A26, A27 |
| [#26](https://github.com/dragoscirjan/nixos-config/issues/26) | A02, A05, A06, A08, A09, A25, A27 |
| [#27](https://github.com/dragoscirjan/nixos-config/issues/27) | A07, A20, A21, A22, A23, A24 |
| [#28](https://github.com/dragoscirjan/nixos-config/issues/28) | A01, A02, A03, A04, A05, A06, A07, A08, A09, A10, A11, A12, A13, A14, A15, A16, A17, A18, A19, A20, A21, A22, A25, A26, A27 |
| [#29](https://github.com/dragoscirjan/nixos-config/issues/29) | A23, A24, A25, A26, A27, A28 |

## 4. Planned acceptance checks

**A00: owner approval recorded on 29 November 2026. A01–A28: not fully qualified.** Preliminary Linux contributions are scoped in the [environment guide](qualification.md) and [lifecycle guide](lifecycle.md); they do not complete this acceptance matrix. Document-only checks are recorded separately in the decision record. A procedure here is not a passing test. Each live check needs the separately approved environment, exact tuple, safe fixtures and measurement limits. Preserve failures as well as successful results. Do not stop unrelated resources or exercise dangerous memory pressure merely to demonstrate a negative case; use safe fault injection where possible and identify its limits.

### Specification and client behavior

| Check | Setup and action | Required observable result/evidence |
|---|---|---|
| A00: specification approval | Review this package against #15/#16; inspect all R01–R09 mappings and unresolved decisions. | Owner identifies the approved revision and exceptions. Drafting/checking alone does not complete T01. |
| A01: immutable profile identity | Resolve an alias, begin a request, then change the alias; try editing an existing revision. | Active request keeps its exact tuple; a changed profile gets a new revision; inspect output identifies actual provider/engine/model/quantization/mode. |
| A02: explicit selection | List/inspect profiles through CLI/API; select each certified family, including Qwen explicitly; request an unknown/disabled profile. | Equivalent selection/status semantics and stable errors; no hidden default or substitution. CLI failures exit nonzero. |
| A03: capability/extension contract | Run adapter contract tests; add a fixture adapter through the documented extension boundary; ask for unsupported/unqualified features. | Clients remain unchanged; declared feature constraints and stable errors are honored. Fixture tests alone do not confer C1. |
| A04: owner-client interoperability | Use chosen owner clients with pinned versions against the common route, streaming and non-streaming. | Model listing/chat and required client protocols work without bypassing policy; record client config without secrets. |
| A05: stream/tools/template | Use fragmented argument JSON, multi-turn tool results, reasoning/stop cases and backend errors during streaming. | Correct ordering/IDs/arguments/finish reasons, valid complete tool calls, no duplicated output or leaked reasoning, and explicit mid-stream errors. Stub tools execute only on the authorized test client. |
| A06: cancellation | Cancel during queueing, load and generation; disconnect the streaming client; repeat cancellation. | Bounded propagation, no subsequent generation/output, backend stop evidence and safe reservation state; socket closure alone is not proof. Record when load cannot be safely interrupted. |
| A07: limits/deadlines | Submit boundary/oversized rendered contexts, output caps, unsupported parameters, expired requests and a full bounded queue. | Explicit pre-generation rejection where possible; bounded work/queue, useful retry state, and no silent truncation or discarded semantic parameters. |
| A08: no fallback/local-only | Make the chosen local route unavailable and try a cloud-labelled/remote proxy route and an implicit Qwen fallback. | Fail clearly; no substitute/cloud generation or downloads. Evidence establishes the actual local execution route, not merely a localhost URL. Network observation needs separate approval. |
| A09: identity uncertainty | Hide/mismatch the embedded engine or actual target identity in a safe test provider. | The tuple remains unqualified or fails closed; an alias/application label does not masquerade as verified identity. |

### Provider ownership and admission

| Check | Setup and action | Required observable result/evidence |
|---|---|---|
| A10: managed provider | Start a recorded owned instance alongside an unrelated fixture instance; load/infer/release/stop. | Only the owned provider/allocation changes; lifecycle handles and release confirmation are captured. Cover applicable llama.cpp, MLX, oMLX, Ollama and llmster modes separately. |
| A11: attached provider | Attach to a running provider with a pre-existing allocation; infer, cancel and detach; request forbidden stop/unload. | Provider and unrelated allocation stay intact. Forbidden management has an explicit error; uncertain identity/admission rejects work. |
| A12: model in attached provider | Explicitly delegate a new distinguishable model allocation while another remains loaded; load/infer/unload it. | Only the delegated allocation is released. Pre-existing/shared ownership cannot be claimed by name; ambiguous providers reject this mode. |
| A13: adapter live coverage | Exercise declared operations/features for each of the seven named integrations with an approved supported tuple. | Live results plus contract tests establish C1 scope; exact unsupported modes/combinations are documented. No blanket model certification. |
| A14: simultaneous starts and requests | Race two platform starts/switches across different provider families, including explicit admin and inference paths. Also send two inference requests to the same already loaded model; exercise cross-provider request paths with controlled fixtures. | At most one large model allocation and one active generation are admitted. The second request waits within approved queue/deadline limits or receives an explicit busy error; no second generation starts. Reservations include startup and drafts. |
| A15: alternate start paths | Exercise startup autoload, manual platform CLI/API load, inference-triggered load, restart and recovery. | Every resource-increasing platform path uses the same authoritative admission mechanism. Framework API/UI bypass is prevented within the managed boundary or excluded from exposure. |
| A16: switch/release | Keep old model busy, request switch, then inject unload timeout/failure. | Defined drain/cancel behavior; replacement waits for confirmed release. Unknown release keeps admission blocked, not optimistically free. |
| A17: failures/retries | Inject provider crash, readiness timeout and interruption after partial stream/tool output. | Honest error; bounded cleanup; no automatic replay, silent fallback or duplicate tool/generation action. |
| A18: reconciliation | Restart controller/provider during reservation/load/generation/release; simulate stale IDs safely. | Recorded ownership is checked before re-adoption/cleanup; no duplicate load, unrelated stop or premature reservation release. |
| A19: external pressure | Introduce safe observable external allocation/pressure or fault-injected observation uncertainty. | Refusal/reconciliation under the agreed safety policy; unrelated resources untouched, no system-limit tuning. Distinguish simulations from actual Mac measurements. |

### Access, packaging and qualification

| Check | Setup and action | Required observable result/evidence |
|---|---|---|
| A20: private cross-machine access | Connect from an approved owner client and an unauthorized network/identity within approved test scope. | Authorized private inference works; unauthorized entry is denied. Raw backend and admin routes are not an inference-client bypass. |
| A21: permission separation | Use missing/invalid, inference-only and administrative credentials against each protected operation. | Correct deny/allow results at operation boundaries; no implicit admin authority from network access alone. |
| A22: secrets/data/tool isolation | Inspect safe config/log fixtures and runtime retention settings; produce tool calls and errors. | No secret values in Git/Nix store or shared evidence; no default prompt-body logging or server-side tool execution. Document provider/cache retention limits and approved deletion behavior. |
| A23: inventory/reproducibility | Compare dependency/artifact inventory with approved Nix declarations and external application/runtime/model records. | Pinned reproducible tooling where feasible; external artifacts labelled honestly; no duplicate package/store ownership or implicit download/preload. |
| A24: host opt-in/platform checks | Inspect imports and opted-in host; run applicable `VALIDATION.md` evaluations for changed outputs and shared consumers. | Only selected services enabled; existing packages/storage preserved. List each checked/unrun Darwin/NixOS/Home Manager output; eval/build is not activation. |
| A25: target-only baselines | Execute the approved fixture/context/repetition protocol on the actual Mac for each family. | Each model family has a C2-tested baseline running on the Mac through the same API, or an owner-visible feasibility blocker requiring re-scope. Multiple working internal setups per model are not required. Record quality, timings, limits, failures and memory observations; no invented SLA. |
| A26: additional mode correctness | Compare GLM MTP and Ripple DFlash2 to their exact target-only references; offload separately if approved. | Actual active mode and compatible target/draft proven; token/distribution/quality checks justified; latency/resource outcomes recorded, including regressions. No paper speedup substituted for measurement. |
| A27: safety/baseline approval | Verify measurement tools/limits before runs; exercise approved safe abort cases and review results. | Owner approves workload quality and eventual resource/context/performance thresholds. Unsafe/missing limits block execution; failures do not trigger guard bypass. |
| A28: operational handover | Within separately approved scope, follow documented reinstall/start/stop/recovery/rollback and credential/cache operations. | Versioned non-sensitive evidence, operator walkthrough results and known gaps; no promise of data rollback from Nix rollback alone. T14 handover is reviewed by owner. |

## 5. Evidence record and completion gates

Each result must name its check ID, requirement IDs, task issue, operator/approval scope, timestamp, fixture/harness revision, complete tuple, expected/actual outcome, measurements, safe artifact links and limitations. Keep private logs/credentials out of the public repository; store only reviewed/redacted evidence or references with clear access requirements. A missing result is not a pass.

T01's own checks are documentary: scope consistency, source/link integrity, complete R01–R09 mapping, inclusion of all required families/providers/ownership modes, no false certification, and explicit decision ownership. No runtime tests or Nix evaluations are necessary for these Markdown-only changes. `VALIDATION.md` still requires diff review and whitespace checks.

Before live qualification, close the applicable decisions D01–D07 and approve execution scope. Before final release/contract, close D08–D09, review measured baselines and all required acceptance evidence, and obtain owner sign-off. Future thresholds cannot be backfilled as if already agreed at T01.
