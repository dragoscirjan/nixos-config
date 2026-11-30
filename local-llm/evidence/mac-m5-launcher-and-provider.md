# Mac M5 launcher and provider observations

**Result:** All six native launcher fixture checks passed. LM Studio and Ollama each confirmed exclusive model load/release and streaming cancellation. A controlled missing-unload fault against each provider blocked the replacement. This is feasibility evidence for [#18](https://github.com/dragoscirjan/nixos-config/issues/18), not approval of [D07](../adr-0001-launcher-boundary.md) or C1/C2 certification.

The owner ran the original launcher and load/release checks from `faa3d434c07fcb13d30a98d5c448403144bd2811`. The streaming and controlled-fault follow-up used the qualification changes based on `828b240`. The target was an Apple M5 Max with 128 GiB of unified memory, running macOS 26.5 (`aarch64-darwin`). The owner supplied the command output; the system and installed-package metadata were checked separately on the same Mac.

## Native launcher, without model weights

The owner built the pinned `packages.aarch64-darwin.llamactl-qualification` package (`llamactl` v0.23.1) and ran [`check_lifecycle_acceptance.py`](../tests/check_lifecycle_acceptance.py) with `--case all`. The six cases passed in 7.628 seconds: startup autoload, owned backend restart, busy drain before switching, restart before orphan cleanup, concurrent administrative starts, and concurrent inference-triggered starts.

The concurrent administrative-start test passed by observing the configured capacity bypass. This result does not establish safe admission. The checks ran with loopback fixture backends, not inference engines or model weights.

## Native provider load and release

The owner ran the documented [provider probe](../provider-qualification.md) against each local provider in a separate exclusive window. Both reports returned `status: api-observation-passed-native-qualification-pending`, `releaseState: confirmed`, and `ownedAllocationReleased: true`.

| Provider | Model and context | Observed release | Version evidence and limits |
|---|---|---|---|
| LM Studio | `essentialai/rnj-1`; installed API metadata reported GGUF `Q8_0`, 8,839,561,735 bytes. Requested and effective context: 512 tokens. | The returned instance handle `essentialai/rnj-1` matched the selected model. The probe confirmed its disappearance from the inventory after unload. | The installed application bundle reported `0.4.18+1`. The engine was identified in the streaming follow-up below. The exact artifact checksum was not captured. |
| Ollama | `gemma3:1b`; installed and observed digest `97558784bdc9175075a72655bf360b15da17df6b3b9e5182af9f8c0c8e58ba7c`. Requested and provider-reported context: 512 tokens. | The running inventory reported expiry after a 60-second retention request. The probe requested immediate unload and confirmed that the digest disappeared. It did not wait for natural expiry. | The server reported `0.31.1`. The installed Ollama executable was Darwin arm64; the active runner was identified and hashed in the follow-up below. The reported 867,864,411 VRAM bytes are provider telemetry, not an independent measurement. |

## Native streaming cancellation

The follow-up used the [same model selections](#native-provider-load-and-release), 512-token context and a 256-token output limit, with at least 16 GiB of host headroom before each run. The probe read the first non-final text, closed the connection, and waited two seconds before requesting unload. Provider logs were captured separately in each exclusive window. Both inventory checks returned zero resident models after unload. The probe deliberately reports `providerStopped: not-observed` because the client cannot make that assertion; the provider logs below establish the stop.

| Provider | Provider-side observations before unload | Active engine identity |
|---|---|---|
| Ollama | Runner logged `cancel task`, the same task's slot logged `stop processing`, and the runner logged that all slots were idle. | Ollama `0.31.1`; the active Darwin arm64 `llama-server` executable was identified during the follow-up fault trial and hashed to `b88046d372049c26bb0fc96582e4c8b996c8e84f94a0c6b508a11ccdcfc2739d`. |
| LM Studio | The server logged `Client disconnected. Stopping generation`. The runtime logged `stop processing` and `cancel task` for the same task before unload. | LM Studio `0.4.18+1`; runtime log identified `llama.cpp-mac-arm64-apple-metal-advsimd` version `2.28.2`. This is runtime identity, not independent evidence of GPU placement. |

## Controlled failure to confirm release

For each provider, a temporary loopback fault injector forwarded the approved primary load and read-only inventory requests to the real provider. It returned a synthetic successful acknowledgement for the first unload without sending that unload to the provider. A synthetic replacement entry existed only in the test inventory; forwarding any attempt to load it was not permitted.

Each trial made one real load and intercepted one unload. The native inventory still showed the owned allocation when the probe reached its deadline. The probe exited 1 with `releaseState: unconfirmed` and the proposed replacement still `not-loaded`. No replacement or other unexpected mutation reached either provider. The test then directly unloaded the exact verified owned allocation and confirmed empty native inventory while the API was still reachable. Only the separate, test-owned Ollama daemon was stopped; the attached LM Studio app was left running.

These are controlled faults against real allocations, not evidence that either provider spontaneously lied about an actual unload. They verify the qualification probe's replacement guard, not a production controller. Existing fixture tests cover an explicit unload refusal, a stale inventory after a successful acknowledgement and a successful switch only after verified release.

## Validation

On the Mac, `mise run validate` passed: Ruff and Bash checks, 39 local-LLM tests, 10 libvirt tests, 16 developer-workflow tests, and offline no-build flake evaluation. The automatic tests use fixtures, not native providers. The native observations above were run separately with explicit approval.

## What remains

- The owner [approved the bounded D07 scope](../adr-0001-launcher-boundary.md). Before production, T05 must enforce admission, ownership and recovery. These runs do not grant shared or concurrent model ownership.
- The full standalone numerical-backend, C1/C2, independent memory-reclamation and model-family baseline checks are not established by this receipt. The LM Studio GGUF checksum was not independently captured.
