# ADR 0001: launcher, provider and admission boundary

**Superseded for new product work** by the [current server scope](server-scope.md). This ADR remains the design record for the existing guarded implementation.

**Status: Accepted — conditional go for the launcher boundary only.** The repository owner approved the scope below on 30 November 2026 for [#18](https://github.com/dragoscirjan/nixos-config/issues/18). This decision does not approve a production deployment or certify a model/provider tuple.

## Context and scope

The approved contract requires one model-selecting owner CLI/API, preservation of attached applications and unrelated allocations, one admitted large model and one active generation. #18 evaluates the foundation; production profiles, adapters and authoritative admission belong to subsequent tasks. #17 and #18 share the existing branch and PR #33 by explicit owner request.

The candidate is the approved checksum-pinned `llamactl v0.23.1` upstream binary. Its version is observed, but its embedded commit/build metadata is `unknown`; the inspected source revision is not substituted for binary metadata. No alternative is selected or installed by this record.

## Accepted scope and conditions

Use `llamactl` as the **process-launching and protocol-routing layer** for owned direct backends, not the model or resource controller. Place one project-owned authoritative admission/ownership boundary around all platform starts, requests, switches and recovery. Use explicit provider adapters where native load/release or identity differs from process lifecycle. Keep management authority private and prevent inference clients from bypassing that boundary.

Keep the provider applications attached and externally managed. The exclusive model load/release mode has feasibility evidence for the tested LM Studio and Ollama tuples only. Do not grant load, unload or eviction authority over a pre-existing or concurrently controlled allocation. Treat an attached inference-only path as a separate capability to qualify without model or daemon control. Unknown ownership or release blocks a replacement. This is not C1/C2 certification or authority to deploy.

## Evidence and open gates

| Gate | Current evidence | Qualification boundary |
|---|---|---|
| Custom process/routing feasibility | Native installed launcher starts assigned-port fixtures, waits for target readiness, routes and propagates unsupported protocols/cancellation. | Weightless fixtures; no numerical engine or native provider certification. |
| Startup and restart paths | Startup restoration, explicit backend restart and concurrent admin/inference-triggered starts are exercised by the expanded native probe. | Observations are scenario-specific; samples are not a universal race-proof admission guarantee. |
| Busy switching | The replacement was not running while the prior stream was held. After the probe closed the client stream, the fixture recorded server shutdown before replacement startup; a post-switch check confirmed the old PID was absent. | Shows fixture shutdown order, not natural request drain or actual GPU/MLX/Ollama weight release. |
| Crash reconciliation | Controller restart is now observed before orphan cleanup. The original orphan can remain reachable while the new catalog reports no running instance. | Harness recovery is explicit and capability-bound; it is not automatic framework reconciliation. |
| Admission | Administrative starts can exceed the configured instance cap; simultaneous generations reach one fixture. | The candidate alone does not enforce the platform policy. T05 remains required. |
| Failed provider release | CLI tests cover refusal and stale inventory. A controlled loopback fault against each real provider withheld unload while returning success. The probe left the replacement unstarted when the real allocation remained resident. | Tests the qualification guard; does not establish a spontaneous provider failure or production admission. |
| Native cancellation and release | Provider runtime logs showed the task stop before the unload request on both LM Studio and local-only Ollama. Native inventory confirmed release after each test. | Exclusive windows only. Inventory removal is not independent memory-release proof. |
| Permission and ownership | Fixture checks separate management and inference credentials and preserve an unrelated sentinel. Provider checks refuse pre-existing allocations and preserve the attached daemon. | Do not infer shared ownership. T05 must prevent every privileged start or generation path from bypassing the guard. |
| Native tuple and provenance | Six weightless M5 cases passed with the pinned launcher. The [Mac receipt](evidence/mac-m5-launcher-and-provider.md) records the LM Studio runtime version, active Ollama runner hash and tested model identities. | LM Studio artifact checksum and independent memory and quality evidence are still needed for broader qualification. |

See [launcher observations](lifecycle.md), the [Linux launcher receipt](evidence/linux-launcher-lifecycle.json), the [Mac launcher and provider observations](evidence/mac-m5-launcher-and-provider.md) and the [Mac provider procedure](provider-qualification.md). The earlier direct Gemma reply is useful preliminary engine evidence, not a launcher/provider certification.

## Alternatives considered

- **Reuse llamactl with explicit guard/adapters (selected):** the Linux and Mac launcher fixtures and exclusive native provider observations support the accepted bounds.
- **Replace it with a new control plane:** not justified by the current evidence. Reconsider only if a concrete requirement cannot be met with a bounded adapter/guard.
- **Stack llamactl, llama-swap and LiteLLM:** not the default. No demonstrated requirement here justifies the extra lifecycle and policy boundaries.

## Go/no-go criteria

A final **go** needs owner-reviewed native load/unload, retention, identity, cancellation and release evidence for the chosen provider scope; an explicit ownership contract that rejects ambiguous shared allocations; a feasible authoritative start/generation/reconciliation boundary; and a qualified Mac runtime/package path. Unsupported modes must be rejected, not silently substituted.

A **no-go or re-scope** is required if a mandatory mode cannot establish ownership/release, an unsafe bypass cannot be excluded from the managed boundary, or the required model/runtime route cannot be qualified without an unapproved replacement. Record the actual failure and ask the owner; do not switch frameworks, models or cloud routes automatically.

The conditional go selects only the bounded foundation. T05 must implement and qualify the authoritative admission, ownership and recovery guard before a production path can use it. Independent memory reclamation, required model baselines, a full standalone numerical-backend tuple, and C1/C2 remain outside this decision.

## Owner decision record

| Item | State |
|---|---|
| Mac LM Studio app and selected engine | Bundle `0.4.18+1`; runtime `llama.cpp-mac-arm64-apple-metal-advsimd` `2.28.2` |
| Mac Ollama daemon, runner and model | Server `0.31.1`; active `llama-server` SHA-256 and `gemma3:1b` digest recorded |
| Native load/release and permitted attached/delegated ownership | Exclusive observations passed. The decision excludes uncontrolled sharing and leaves attached inference-only capability to separate qualification. |
| Native failed-release/switch and cancellation evidence | Both providers stopped generation before unload; controlled missing-release faults blocked both replacements |
| Framework decision, approver and date | Conditional go for owned backend launch/routing and exclusive native model management only; repository owner, 30 November 2026 |

No merge, installation, model acquisition, host activation or publication authority is granted by this ADR.
