# ADR 0001: launcher, provider and admission boundary

**Status: Proposed — owner decision pending.** This is the explicit D07 decision record for #18, not an accepted framework selection. The owner approved Linux-first implementation and deferred native provider/final qualification to the Mac M5. The policy does not turn that deferral into passing evidence.

## Context and scope

The approved contract requires one model-selecting owner CLI/API, preservation of attached applications and unrelated allocations, one admitted large model and one active generation. #18 evaluates the foundation; production profiles, adapters and authoritative admission belong to subsequent tasks. #17 and #18 share the existing branch and PR #33 by explicit owner request.

The candidate is the approved checksum-pinned `llamactl v0.23.1` upstream binary. Its version is observed, but its embedded commit/build metadata is `unknown`; the inspected source revision is not substituted for binary metadata. No alternative is selected or installed by this record.

## Proposal for owner review

Continue with llamactl as the candidate **process-launching and protocol-routing layer**, not the complete model/resource controller. Place one project-owned authoritative admission/ownership boundary around all platform starts, requests, switches and recovery. Use explicit provider adapters where native load/release or identity differs from process lifecycle. Keep management authority private and prevent inference clients from bypassing that boundary.

This is a proposed integration direction only. Do not expose a production service, select a final framework, claim C1/C2 support or mark #18 complete on this basis. An accepted D07 entry requires the remaining evidence and the owner's explicit go/no-go below.

## Evidence and open gates

| Gate | Current evidence | Qualification boundary |
|---|---|---|
| Custom process/routing feasibility | Native installed launcher starts assigned-port fixtures, waits for target readiness, routes and propagates unsupported protocols/cancellation. | Weightless fixtures; no numerical engine or native provider certification. |
| Startup and restart paths | Startup restoration, explicit backend restart and concurrent admin/inference-triggered starts are exercised by the expanded native probe. | Observations are scenario-specific; samples are not a universal race-proof admission guarantee. |
| Busy switching | The prior stream is held while the native controller drains. Its fixture records completed server shutdown before replacement startup; an independent post-switch check confirms the old PID is absent. | Confirms owned fixture process order, not actual GPU/MLX/Ollama weight release. |
| Crash reconciliation | Controller restart is now observed before orphan cleanup. The original orphan can remain reachable while the new catalog reports no running instance. | Harness recovery is explicit and capability-bound; it is not automatic framework reconciliation. |
| Admission | Administrative starts can exceed the configured instance cap; simultaneous generations reach one fixture. | The candidate alone does not enforce the platform policy. T05 remains required. |
| Failed provider release | REST/CLI tests retain `unconfirmed` release and a verified recovery handle; stale inventory never becomes a success merely because unload returned 200. | HTTP doubles only. Real provider failed-release/switch behavior remains part of native qualification. |
| Native provider ownership/release | The M5 inventory confirmed one load and release each for LM Studio and local-only Ollama in separate cold, exclusive windows. | Inventory removal is not independent memory-release proof. Shared or concurrent attached-model ownership remains unqualified. |
| Native tuple and provenance | Six weightless M5 checks passed with the pinned launcher. The provider record includes the LM Studio app bundle version, Ollama server version, selected model keys and the Ollama model digest. | Exact engine/runner builds, LM Studio artifact checksum and independent memory and quality evidence are still needed. |

See [launcher observations](lifecycle.md), the [Linux launcher receipt](evidence/linux-launcher-lifecycle.json), the [Mac launcher and provider observations](evidence/mac-m5-launcher-and-provider.md) and the [Mac provider procedure](provider-qualification.md). The earlier direct Gemma reply is useful preliminary engine evidence, not a launcher/provider certification.

## Alternatives considered

- **Reuse llamactl with explicit guard/adapters:** supported by the bounded Linux process/routing proof; still conditional on native provider feasibility and owner approval.
- **Replace it with a new control plane:** not justified by the current evidence. Reconsider only if a concrete requirement cannot be met with a bounded adapter/guard.
- **Stack llamactl, llama-swap and LiteLLM:** not the default. No demonstrated requirement here justifies the extra lifecycle and policy boundaries.

## Go/no-go criteria

A final **go** needs owner-reviewed native load/unload, retention, identity, cancellation and release evidence for the chosen provider scope; an explicit ownership contract that rejects ambiguous shared allocations; a feasible authoritative start/generation/reconciliation boundary; and a qualified Mac runtime/package path. Unsupported modes must be rejected, not silently substituted.

A **no-go or re-scope** is required if a mandatory mode cannot establish ownership/release, an unsafe bypass cannot be excluded from the managed boundary, or the required model/runtime route cannot be qualified without an unapproved replacement. Record the actual failure and ask the owner; do not switch frameworks, models or cloud routes automatically.

Until those gates close, the decision remains **pending**. This is a no-go for claiming completed qualification or production readiness, not a claim that the Linux prototype failed.

## Owner decision record

| Item | State |
|---|---|
| Mac LM Studio/llmster app and embedded engine inventory | Installed LM Studio app bundle `0.4.18+1`; selected engine build pending |
| Mac Ollama daemon/runner and exact local-model inventory | Server `0.31.1` and exact `gemma3:1b` digest recorded; separate runner build pending |
| Native load/release and permitted attached/delegated ownership | Two exclusive load/release observations passed; shared ownership remains unqualified |
| Native failed-release/switch and cancellation evidence | Pending |
| Final framework go/no-go, conditions, approver and date | Pending explicit owner decision |

Do not change this record to Accepted or Rejected without that decision. No merge, installation, model acquisition, host activation or publication authority is granted by this ADR.
