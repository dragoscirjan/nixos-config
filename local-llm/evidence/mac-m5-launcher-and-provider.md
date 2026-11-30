# Mac M5 launcher and provider observations

**Result:** All six native launcher fixture checks passed. LM Studio and Ollama each passed one exclusive model load/release observation. This is partial evidence for [#18](https://github.com/dragoscirjan/nixos-config/issues/18), not approval of [D07](../adr-0001-launcher-boundary.md) or C1/C2 certification.

The owner ran the checks from `faa3d434c07fcb13d30a98d5c448403144bd2811`. The target was an Apple M5 Max with 128 GiB of unified memory, running macOS 26.5 (`aarch64-darwin`). The owner supplied the command output; the system and installed-package metadata were checked separately on the same Mac.

## Native launcher, without model weights

The owner built the pinned `packages.aarch64-darwin.llamactl-qualification` package (`llamactl` v0.23.1) and ran [`check_lifecycle_acceptance.py`](../tests/check_lifecycle_acceptance.py) with `--case all`. The six cases passed in 7.628 seconds: startup autoload, owned backend restart, busy drain before switching, restart before orphan cleanup, concurrent administrative starts, and concurrent inference-triggered starts.

The concurrent administrative-start test passed by observing the configured capacity bypass. This result does not establish safe admission. The checks ran with loopback fixture backends, not inference engines or model weights.

## Native provider load and release

The owner ran the documented [provider probe](../provider-qualification.md) against each local provider in a separate exclusive window. Both reports returned `status: api-observation-passed-native-qualification-pending`, `releaseState: confirmed`, and `ownedAllocationReleased: true`.

| Provider | Model and context | Observed release | Version evidence and limits |
|---|---|---|---|
| LM Studio | `essentialai/rnj-1`; installed API metadata reported GGUF `Q8_0`, 8,839,561,735 bytes. Requested and effective context: 512 tokens. | The returned instance handle `essentialai/rnj-1` matched the selected model. The probe confirmed its disappearance from the inventory after unload. | The installed application bundle reported `0.4.18+1`. The selected inference engine build and exact artifact checksum were not captured. |
| Ollama | `gemma3:1b`; installed and observed digest `97558784bdc9175075a72655bf360b15da17df6b3b9e5182af9f8c0c8e58ba7c`. Requested and provider-reported context: 512 tokens. | The running inventory reported expiry after a 60-second retention request. The probe requested immediate unload and confirmed that the digest disappeared. It did not wait for natural expiry. | The server reported `0.31.1`. The installed Ollama executable was Darwin arm64; the active runner build was not captured separately. The reported 867,864,411 VRAM bytes are provider telemetry, not an independent measurement. |

## What remains

- Verify real inference cancellation with provider-side evidence that generation stops. Closing the client connection alone is insufficient.
- Test that a failed or uncertain native release blocks a replacement load. Do not infer shared-model ownership or support for concurrent external clients from these exclusive tests.
- Capture the exact engine and runner builds, model provenance, and independent memory evidence needed for the intended provider scope. These fixtures are not the required model-family baselines.
- Keep D07 proposed until the owner reviews the remaining evidence and records the decision.
