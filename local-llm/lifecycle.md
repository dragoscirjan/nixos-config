# Qualify the launcher and lifecycle boundary

**Historical implementation and test evidence.** The [current server scope](server-scope.md) does not require the guarded route below. Reuse relevant backend behavior and smoke evidence without treating the old guard or qualification process as a prerequisite.

**Status: D07 conditionally approved the launcher boundary for #18. Production and model qualification remain open.** The owner combined [#17](https://github.com/dragoscirjan/nixos-config/issues/17) and [#18](https://github.com/dragoscirjan/nixos-config/issues/18) in the existing branch and [PR #33](https://github.com/dragoscirjan/nixos-config/pull/33). This does not authorize merging the PR, installing more providers or downloading more models.

The implementation adds an isolated, weightless native `llamactl` probe, public-CLI acceptance tests and prepared [Mac provider probes](provider-qualification.md). New code follows the owner-approved TDD and coding-with-rules policy. It does not implement the production controller or certify an adapter/model tuple. The separate [Linux Gemma smoke](qualification.md#observed-linux-functional-smoke-test) confirms one short direct-server reply; it is not a launcher-managed model test.

## Run the deterministic fixture tests

From the repository root, use the already available qualification Python:

```bash
python3 -B -m unittest discover -s local-llm/tests -p 'test_*.py'
```

The fixture and provider CLI tests cover readiness, unsupported errors, isolation, cleanup, and ownership. Provider cases also cover stream disconnect, deferred unload, and replacement allowed only after verified release. They use first-party loopback HTTP doubles and a launcher stub, not `llamactl`, user providers or weights. `-B` avoids writing bytecode into the checkout.

## Run the native launcher probe

**This starts processes.** Obtain execution approval first. The pinned launcher must already be installed; this command only evaluates its existing path and never builds or installs it. Configuration isolation is not an OS security sandbox, and a version string is not proof of trust. Use the approved Nix output, not an unfamiliar executable. In the inspected release, only `--version` has an early-exit path; do not assume `--help` is a safe inspection flag.

On the provisioned Linux machine, run from the repository root:

```bash
launcher="$(nix eval --raw --no-write-lock-file .#packages.x86_64-linux.llamactl-qualification.outPath)/bin/llamactl"
python3 -B local-llm/tests/lifecycle_probe.py --llamactl "$launcher"
```

The probe checks the exact `v0.23.1` release string. It then creates a private temporary home, empty `.env`, configuration, database, logs and fixture state. The child receives a restricted environment, not the user's credentials or `LLAMACTL_*` overrides. The controller and fixtures bind only loopback; management/inference credentials are generated for that run. Reserved controller/backend/sentinel port ranges do not overlap. The probe never requests model downloads or starts a real inference engine.

The recorded final status is `probe-passed-framework-decision-pending`, with 15 successful observations, three verified limitations and an empty `cleanupErrors` list. This is a successful qualification probe, not a framework go/no-go approval. For six public-CLI acceptance assertions over a fresh complete probe run, invoke `python3 -B local-llm/tests/check_lifecycle_acceptance.py --llamactl "$launcher" --case all` under the same execution approval. No secret values or prompts beyond the synthetic fixture text belong in its report. The probe defaults to a 120-second observation deadline (`--timeout-seconds`); cleanup has separate time bounds. The acceptance runner keeps an outer hard limit. If that limit is hit, cleanup is unconfirmed: consult the private recovery path printed to stderr before child processes start.

The probe closes streams, stops its own launcher and releases its owned fixture processes. A deliberately unregistered sentinel must survive launcher switching, crash and shutdown; the harness stops that sentinel only at final cleanup. Crash-orphan cleanup verifies each fixture's identity and private cleanup capability, never a process-name search or an unverified stale PID. Successful cleanup removes the private directory. If release is uncertain, the probe fails and retains the private recovery directory; do not publish its configuration or delete its ownership records merely to obtain a clean result.

On the Mac, the corresponding installed package path uses `aarch64-darwin`. The owner ran all six fixture acceptance cases on the M5 Max; see the [Mac results](evidence/mac-m5-launcher-and-provider.md). These cases use the native launcher, but not a model or numerical inference engine.

## Observed Linux results

The [evidence record](evidence/linux-launcher-lifecycle.json) identifies the approved release archive, inspected source revision and exact SHA-256 of the native harness and acceptance sources used in the recorded run. It separately identifies provider contract-test sources and their non-native boundary. The original nine-observation receipt remains in commit `f60231c6f5db5dd504ddd33a6d30937588f94d33`; the current receipt supersedes it rather than relabeling that historical run. The upstream binary reports `unknown` for its commit/build metadata; that limitation is preserved rather than replaced by the inspected source commit.

| Observation | Result and boundary |
|---|---|
| Custom backend startup | Native launcher starts the first-party Python fixture on an assigned port. The fixture is not an LLM. |
| Readiness | A listening backend returns 503 until the test releases its readiness gate. Inference waits; process existence alone is insufficient. |
| Routing | One `/v1/chat/completions` endpoint selects the registered fixture model. Unsupported `/v1/messages` is returned as 501, not translated. |
| Permissions | Missing/invalid credentials and inference keys cannot administer instances. Running-only keys do not launch a stopped instance. A no-evict key cannot start another instance at capacity. |
| Automatic switching | Idle switching works. In the busy case, inference for the replacement was pending and the replacement fixture was not running while the prior stream was held. After the probe closed the client stream, the prior fixture recorded server shutdown before replacement startup and its PID was independently absent after the switch. This does not show that the request drained naturally, when the process exited, or that model memory was released. |
| Concurrent starts | Barrier-synchronized admin starts produce two running fixtures at capacity one. Non-evicting simultaneous inference starts were also investigated: the recorded run samples a maximum of one running instance and one request receives 503. Samples are not an atomic-admission guarantee. |
| Startup restoration | A previously running instance with `auto_restart: true` starts again without a new inference request. `on_demand_start: false` alone is not a cold-start instruction in this release. |
| Explicit backend restart | The restart API produces a new owned fixture identity on the assigned port and subsequent routing succeeds. |
| Cancellation | Closing two streaming clients causes both fixture producers to stop. Native GPU-generation cancellation remains untested. |
| Shutdown | Graceful launcher shutdown stops its managed fixture and leaves the unregistered sentinel alive. |
| Recovery | The controller is restarted while its original orphan is still reachable. The restored catalog has the two names but zero running instances; only then does capability-bound harness cleanup release the orphan. This is not automatic reconciliation. |

### Verified gaps: inputs to the admission implementation

1. **Manual starts bypass `max_running_instances: 1`.** The expanded probe observes two running weightless instances after barrier-synchronized administrative starts. The documented limit is not an authoritative platform memory policy.
2. **Instance limits do not serialize generations.** Two streams reach the same fixture concurrently. The one-active-generation rule needs an additional admission boundary; do not rely on every provider having the same slot behavior.
3. **Launcher death can orphan a backend.** A killed launcher leaves a fixture reachable. Configuration persistence alone is not proof of allocation release or safe re-adoption.

The probe also confirmed a source-defined configuration detail: `idle_timeout <= 0` excludes an instance from LRU eviction. The fixture uses one minute to remain evictable; this is not a proposed production idle-timeout policy.

For [#20](https://github.com/dragoscirjan/nixos-config/issues/20), use one authoritative admission/ownership mechanism around every platform start, switch and generation path. Keep raw management authority private, prevent inference clients from bypassing that mechanism, and confirm actual provider release before freeing a reservation. Unknown state stays blocked. Preserve attached applications and unrelated allocations. This is the existing specification requirement, not a reason to stack another proxy framework by default.

## T05: Integrate the host lifecycle guard

Provision one private persistent directory on a local filesystem, owned by the controller user with no group or other access. All controller instances on the host must share this directory. Do not move it or remove the lock or reservation to clear a conflict. Retain the exact old profile pins and bindings in the catalog while reservations can still reference them.

- **Owner commands:** Pass the guard to the trusted [owner dispatcher](owner-cli.md) for `start`, `switch` and `stop`. From trusted controller code, call `RuntimeGuard.startup()` directly for recovery and optional preload, and `RuntimeGuard.restart()` directly to restart an existing reservation at the selected pin. Neither is a dispatcher command. Do not enable launcher autoload, direct launcher restart or raw management as a parallel path.
- **Inference:** Give the inference route only `generate`, not owner operations or raw provider access. Pass a cancellation signal, close the stream on disconnect, and bound downstream writes to the request deadline. Cold starts are off by default. If enabled by trusted host setup, they only load into an empty slot; inference never switches another reservation.
- **Busy host:** The guard does not queue. A concurrent operation or a different resident pin gets `resource_conflict`. A switch requested during a live stream gets the same error: finish or cancel the stream before retrying. After interruption, an explicit stop or switch can cancel only the recorded work, and cannot proceed without proof that the work ended.

### Adapter contract

Implement the `ProviderAdapter` contract in [`owner/runtime.py`](owner/runtime.py). Adapters are trusted registered code, bound to catalog provider/resource IDs. They must honor absolute monotonic deadlines, validate the exact execution identity and enforce the profile's resource budget. The target and any matching draft use the same pinned reservation. Check host headroom before load and generation, including observable external allocations. Return a refusal if a safe check cannot be made.

| Ownership | Allowed operations |
|---|---|
| Managed provider | Start and release the recorded owned instance and allocation only. |
| Attached provider | Verify an existing allocation and serve inference. Stop detaches the guard without unloading the model or stopping the provider. The remaining allocation still counts against host headroom. |
| Managed model in an attached provider | Load or unload only an explicitly delegated, distinguishable allocation. Never stop the provider or touch a pre-existing allocation. |

Revalidate ownership at each mutation. Use the recorded operation ID and verified allocation handle, not a model name or stale PID. After a lost reply with no handle, recover only if the adapter can prove the recorded operation owns the affected resources. A successful unload or cancel reply is not proof; verify absence or, for cancelled generation, verify the same allocation is idle. Unknown, stale or unreadable records block replacement. Startup reconciliation is inspection-only and never replays requests. If load cannot be safely interrupted, stop sending output and retain the reservation until it can be verified.

Validate the inference payload and count the input with the exact pinned template and tokenizer, including tools and formatting. Enforce the supplied output cap and request deadline in the provider. The guard checks the rendered input plus the requested output against the profile context cap. Reject unsupported features and parameters instead of silently rewriting them. Do not execute tool calls, download artifacts, or choose another profile.

### Verify with controlled fixtures

From the repository root, run:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_runtime_guard.py
```

All 22 guard tests passed on Python `3.13.13`. They use synthetic revisions derived from [the catalog fixture](tests/fixtures/owner-catalog-v1.json), a temporary journal, and two controlled provider bindings. The crash test exits a test-owned child and uses a file to represent surviving provider inventory. It does not launch a real provider, allocate model weights or measure memory pressure.

Fixture SHA-256: `test_runtime_guard.py` is `30ffde55a7c25ee50431886c85aaeb698e0228c8e32d630ad93a3793b6f9a3ff`; `owner-catalog-v1.json` is `27e93fa8c4a3fd2146e649c4b1ca8e2125311c977a2c9ab63295dd40735c9bfb`.

| Acceptance IDs | Expected and observed in the fixture tests |
|---|---|
| `A06/A07` | Cancellation during cold load, streaming and final idle verification stops output. A lost cancel reply does not bypass idle verification, and unconfirmed cancellation stays reserved. Oversized rendered context and output caps are rejected before generation. |
| `A10/A11/A12` | Managed, attached and delegated operations change only what their mode allows. Unrelated allocations survive stop, detach and stale-identity recovery. |
| `A14/A15` | Cross-provider owner and inference starts share one reservation. Preload and restart cannot replace a different pin. A second stream to the same pin receives `resource_conflict`. |
| `A16/A17` | A false-success unload and a release timeout both block replacement. Partial output is not replayed after a generation timeout. |
| `A18/A19` | A controller exit, lost reply after dispatch, stale identity or unreadable journal keeps capacity blocked until verified safe. If the startup deadline expires before dispatch, the unused reservation is cleared. Simulated uncertain headroom blocks start and generation without altering external allocations. |

These are fixture results. Native adapters must verify real identities, deadlines, cancellation and release. Deployment must keep raw backend endpoints private and bind the authenticated owner and inference routes to this guard. [#28](https://github.com/dragoscirjan/nixos-config/issues/28) covers integrated validation.

## Provider integration contract: documented, not live-qualified

The following native API facts were reviewed on 29 November 2026. The public pages are moving documentation, not installed-release certification. The owner then used the [provider procedure](provider-qualification.md) to confirm one exclusive load/release observation per provider on the Mac; see the [results](evidence/mac-m5-launcher-and-provider.md). The follow-up also observed native generation stop before unload and used controlled faults to verify that a real resident allocation with an `unconfirmed` release blocks replacement. No spontaneous provider failure or shared allocation is certified.

| Provider | Required boundary |
|---|---|
| Direct managed server | Own only the launched process/group and recorded allocation. Verify model readiness separately from HTTP liveness. Propagate cancellation; confirm owned process/release before admitting replacement work. The native launcher fixture covers part of this contract, not every real engine. |
| LM Studio/llmster | Inspect `GET /api/v1/models` and its `loaded_instances`; load through `POST /api/v1/models/load`, request `echo_load_config` and retain the returned `instance_id`; unload through `POST /api/v1/models/unload` using that handle. Verify the selected app, embedded engine, actual configuration and disappearance of only the delegated instance. HTTP health or a successful POST is not enough. |
| Ollama | Inspect `GET /api/ps`, including model/digest, retention and memory fields. An empty generation request can preload; `keep_alive` controls retention and `keep_alive: 0` requests unload. Reinspect the running inventory rather than treating an unload response as proof of release. Preserve the daemon and all unrelated/pre-existing models. |

**Attached ownership is not inferred from a model name.** A pre-existing ID/digest is not a new allocation owned by this platform. A before/after snapshot also does not rule out another actor racing a load. Native tests must establish unambiguous delegated ownership and release authority; otherwise reject managed-model-in-attached-provider mode and allow only the separately qualified attached-inference scope. Stopping a wrapper must not stop a shared daemon or silently leave owned weights resident.

The adapters must not download/pull a missing model, change quantization/context/expert settings or select another provider to hide failure. Source-level protocol support is not translation or real-provider capability evidence. Native local-only configuration, model identity, cancellation and resource accounting still need their exact provider tests.

## T06: Verify the served model before admission

For [#21](https://github.com/dragoscirjan/nixos-config/issues/21), run the weightless readiness check from the repository root with Python 3.13:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_managed_readiness.py
```

Observed on Python `3.13.13`: one test passed. For `A08/A09`, the test expected a healthy server reporting `wrong-model` to be rejected and a healthy server reporting `fixture-target` to be admitted. The guard returned `backend_failure` for the wrong model and blocked inference with `resource_conflict`; the matching model permitted the fixture adapter's synthetic stream. The fixture has no engine or weights. SHA-256: [`test_managed_readiness.py`](tests/test_managed_readiness.py) `14dbfe8f84e0d36b1189c55888acbd32d36e61ec1b9fe3a6b14e3928a4913c17`; [`lifecycle_fixture.py`](tests/lifecycle_fixture.py) `dabb65aeb688e0d480efbd263cfc9aa055ef45bc1d94c83a4d36875385a5e765`.

The probe requires `/health` to report `ok` and `/v1/models` to list exactly the expected served ID on the assigned loopback port. A future adapter must bind the port and expected ID to the pinned launch definition and verify ownership before probing. The reported ID does not prove which weights, configuration, or engine are running. This check is not wired into production, does not verify HTTP inference or release, and does not qualify any native runtime.

### Verify managed launch and release with a fixture

Run this test before registering a real foreground launcher driver. It uses disposable, weightless loopback servers and starts no native engine:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_managed_lifecycle.py
```

Observed on Python `3.13.13`: all three cases passed. This is partial evidence for [#21](https://github.com/dragoscirjan/nixos-config/issues/21), not native backend qualification.

| Acceptance IDs | Expected and observed |
|---|---|
| `A09/A10/A17` | A server that returns HTTP `503` while loading is not admitted on that reply. The original start waits and succeeds after the pinned served model becomes ready. |
| `A10/A16` | A stop reply that leaves the old server live does not allow replacement. `switch` and `startup` return `resource_conflict` until release is confirmed; `switch` then admits the new profile. |
| `A09/A18` | When ownership can no longer be verified after a successful HTTP probe, start reports `backend_failure`. Recovery reports `resource_conflict` because absence is not confirmed. |

Fixture SHA-256: [`test_managed_lifecycle.py`](tests/test_managed_lifecycle.py) `2d2731a7230c977d6c4b54457d1e4084d4747021046a5a9f1386ac368019e3e4`; [`lifecycle_fixture.py`](tests/lifecycle_fixture.py) `dabb65aeb688e0d480efbd263cfc9aa055ef45bc1d94c83a4d36875385a5e765`; [catalog data](tests/fixtures/owner-catalog-v1.json) `27e93fa8c4a3fd2146e649c4b1ca8e2125311c977a2c9ab63295dd40735c9bfb`.

[`ManagedForegroundAdapter`](owner/managed.py) is the `RuntimeGuard` adapter for this lifecycle. It needs a trusted driver that dispatches only approved launches, verifies the owned operation and port, revalidates ownership before stopping, and separately proves release even after a controller restart. Neither a missing inventory entry nor a successful stop reply proves release. The adapter now has the optional, guarded llama.cpp inference binding described below. Host registration, native qualification and retained engine pools remain outside this fixture evidence. Attached inference uses a separate adapter and grants no lifecycle authority.

### Verify the llamactl management driver

From the repository root, exercise the `v0.23.1` management contract with a local HTTP double and a weightless backend:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_llamactl_driver.py
```

Observed on Python `3.13.13`: all five cases passed. For `A10/A17/A18`, changing the pinned options after launch intent or during stop verification produced `backend_failure` without dispatching the affected action. Starting a `failed` instance required independent admission evidence. For `A16/A18`, neither a successful stop response with `stopped` status nor an abnormal exit with `failed` status freed the reservation while the fixture still showed an owned allocation. Recovery returned `resource_conflict` until the fixture independently confirmed release.

Fixture SHA-256: [`test_llamactl_driver.py`](tests/test_llamactl_driver.py) `9ed48ec05f21d8fab5c41d17b8388268b5ceae71a642c3b86a7039785e22fdba`; [`lifecycle_fixture.py`](tests/lifecycle_fixture.py) `dabb65aeb688e0d480efbd263cfc9aa055ef45bc1d94c83a4d36875385a5e765`; [catalog data](tests/fixtures/owner-catalog-v1.json) `27e93fa8c4a3fd2146e649c4b1ca8e2125311c977a2c9ab63295dd40735c9bfb`.

[`LlamactlForegroundDriver`](owner/llamactl_driver.py) uses the authenticated, bounded loopback management transport. It accepts a preconfigured custom instance with a fixed loopback port and explicit `docker_enabled: false`, `auto_restart: false`, `on_demand_start: false`, and `idle_timeout: 0`. Bind its approved instance name and an `options_digest` of the reviewed wire options to the exact profile pin. Do not copy a live reply into that policy without verifying the expected configuration. The driver also checks the instance ID from the catalog before start or stop.

The pinned [instance schema](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/instance/instance.go) and [handlers](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/server/handlers_instances.go) expose instance state, not the proof needed to establish process group ownership and release. A real `LocalProcessEvidence` provider must validate the executable and effective arguments, record dispatch intent durably, attest the exact owned allocation, and independently prove release across restart. The driver assumes exclusive management; its checks cannot make a separate read and POST atomic against an independent writer. The concrete Darwin evidence implementation below adds the operation fence and OS checks. It is not registered on a host, and no engine profile or native smoke test is included. Do not register this on a real host with a fixture or with HTTP state as evidence.

### Verify macOS process observations without a model

On macOS with Python 3.13 and the system `/usr/sbin/lsof`, run this opt-in check from the repository root. It starts only first-party, throwaway Python processes and loopback listeners in separate process groups. It uses no `llamactl`, native engine, weights, credentials, or system configuration changes.

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p check_host_process_evidence.py
```

Observed on arm64 macOS `26.5` (Darwin `25.5.0`) with Python `3.13.13`: both cases passed in five consecutive runs. The test read process birth time, UID, group, and executable path through macOS `libproc` and checked listener ownership with `lsof`.

| Acceptance IDs | Expected and observed |
|---|---|
| `A10/A16/A18` | The test-owned leader exited while its listener child survived. A fresh guard and fixture driver reopened the journal and blocked replacement until the group was gone and the old endpoint no longer accepted connections. The unrelated listener survived. |
| `A10/A18` | A synthetic stale record pointed at the unrelated listener but had the wrong process birth time. Stop failed closed; both the actual owned listener and the unrelated listener remained running. The test did not force PID reuse. |

Fixture SHA-256: [`check_host_process_evidence.py`](tests/check_host_process_evidence.py) `72c04885ce945692dd7d4f7da5e0cae3714379fdb490aed1f52dd3e909f23712`; [`host_process_fixture.py`](tests/host_process_fixture.py) `ea4a11367a1123aa132bfb080cbb91401bf49aaa93765e9bd368c292bec742b3`; [`process_probe.py`](owner/process_probe.py) `b80b1c4cd443ef45110480f9bb0e60188cd247434ec47d411206bbab45e7fc91`.

This is host evidence for the fixture only. It models controller reopen with fresh objects, not a crash of a live `llamactl` controller. It does not account for work that escapes the test group, pending launches, executable digests, GPU memory, or durable ownership across a host reboot. Do not register these probes as a production `LocalProcessEvidence` provider.

### Verify durable, operation-fenced process evidence

Run the new integration cases through the same `RuntimeGuard` boundary:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_process_evidence.py
```

[`DarwinLocalProcessEvidence`](owner/process_evidence.py) implements `LocalProcessEvidence` for one `PinnedLlamaServer` definition. The deterministic tests use the real guard, adapter, driver, journal and launch gate, with doubles only at the management HTTP and OS/exec boundaries. They never execute `llamactl`, `llama-server`, or a model.

The definition pins the canonical server executable and SHA-256, one local GGUF path, loopback port and context size. Its entire effective argv is fixed:

```text
<executable> --model <approved-local-GGUF> --host 127.0.0.1 --port <port> --ctx-size <context> --parallel 1 --api-key-file <private-inference-key-file>
```

There is no extra-argument, shell, alternate-model, download, or retained-pool path. `PinnedDispatcher` separately pins the canonical launcher executable, SHA-256, full argv and management port. Both the dedicated foreground launcher and server must run as the controller user and be process-group leaders owning their respective loopback listeners. After each TCP connect, fenced management checks the actual destination port and dispatcher identity before sending credentials or HTTP bytes. A fenced stop also requires the connected dispatcher to match the one recorded for that operation. A different user or a replacement dispatcher cannot receive the stop request. The entrypoint verifies that its direct parent is the exact recorded launcher, including birth time and UID.

#### Provisioning contract for later native qualification — do not run yet

No host is provisioned by this change. A later owner-approved setup must meet all of these conditions:

1. Use already-installed, immutable, reviewed executables, the pinned `llamactl v0.23.1` release and one explicitly approved local GGUF. Pin canonical executable paths, not mutable symlinks. Freeze the reviewed launcher configuration and exclude environment/configuration overrides and independent management writers. Disable automatic restart, startup restoration, on-demand starts and eviction outside the guard. Keep management and raw inference access private. Set `PinnedLlamaServer.api_key_file` to a canonical local file outside the repository and Nix store. It must contain exactly one nonempty ASCII bearer key, with an optional final LF. Use a high-entropy key distinct from management credentials. The file and its immediate parent must be private and owned by the controller user; hard links, symlinks, public access, empty/comment-only files and multiple keys are rejected before launch. Ancestors must be root/controller-owned and not writable by other users, except root-owned sticky directories. The entrypoint repeats this check before exec. A missing key binding cannot launch an unauthenticated backend. Drain and stop the service before rotating its key.
2. Provide a trusted `host_admission(deadline)` implementation for external inventory and memory headroom. There is deliberately no production default that grants admission. An instance count, free port or successful health probe does not replace that policy.
3. Create a fresh private evidence directory owned by the controller user with mode `0700`. Call `provision_evidence(directory, definition)` only for first use. It records the definition and boot session in private files with file and directory `fsync`. Even a leftover lock makes the directory non-fresh. Constructors never create or repair missing authority.
4. Configure one custom backend to execute the already-installed Python 3.13 by absolute path. Its global arguments are `-I` followed by the immutable absolute path to [`launch_entrypoint.py`](owner/launch_entrypoint.py). Its instance `backend_options.args` must contain the following array, with approved absolute paths substituted:

   ```json
   ["--directory", "<private-evidence-directory>", "--port", "{port}", "--operation", "unarmed"]
   ```

5. Keep the existing fixed-port custom-instance restrictions. Create `LlamactlBinding(..., operation_fenced=True)` using the digest of the reviewed options with the final operation value set to `unarmed`. The driver normalizes only that value when checking the digest. Every other option remains pinned. Bind this driver through `ManagedForegroundAdapter` and the shared `RuntimeGuard`, using the [authenticated client configuration below](#use-guarded-single-model-http-inference). It must use the exact backend port and the same private key file as the launch definition. The guard denies a missing or mismatched binding before contacting management. A public `/health` probe can guide the dispatcher but cannot establish authenticated model readiness.

The pinned [custom-backend schema](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/backends/custom.go) supports literal instance argument arrays and `{port}` substitution. This is source-level contract evidence, not proof that the approved binary and the new entrypoint have run together.

#### Launch and recovery behavior

Before any configuration PUT or start POST, the provider durably records the operation, definition digest, boot session and independently observed management-listener owner. The driver installs that exact operation ID in the instance arguments, rechecks all options and dispatches once. It does not retry an uncertain mutation.

The entrypoint claims only that operation under the journal lock. It records its PID, birth time, UID and private process group before `execve` of the pinned argument array. The lock stays held through exec and is not inherited by the server. Duplicate, closed, wrong-parent, wrong-port, stale-definition and other-boot claims cannot execute. The server receives a restricted environment, not inherited credentials or launcher overrides.

Admission requires independent `libproc` identity, canonical executable SHA-256, the complete `KERN_PROCARGS2` argv array, and `lsof` ownership of the assigned loopback listener by that exact group leader. Identity and argv are rechecked around the socket observation. The adapter then applies the separate served-model readiness probe. Neither the PID nor the HTTP model ID establishes ownership alone.

Release closes the operation gate durably under the same lock before confirming absence. It requires the recorded PID and the whole group to be absent and the assigned port to be unbound. A surviving child, a moved/reused PID, unavailable observations or a held launch lock prevents release. An unreachable port or `stopped`/`failed` status alone is not release evidence. Fenced recovery uses the private journal and independent OS absence proof directly; it does not require a live management API or contact a replacement dispatcher to prove the old allocation gone.

**A lost management reply is stricter.** Start and stop mutations have durable pending markers. A successful reply records handler completion, not allocation release. A timeout, controller crash before that record, or an unclaimed launch leaves rearming blocked until the old launcher's PID and group are independently absent as well. This also prevents a delayed stop request from acting on a newer allocation. The driver never stops the launcher to manufacture that proof, and never automatically retries an outstanding mutation. If the launcher has restarted, it must not receive a stop request for its predecessor's orphan.

**Owner recovery after a stop timeout:** A short caller timeout may expire before the pinned management handler finishes waiting for requests and stopping the worker. Use a release budget that covers the tested handler and shutdown timing; no timeout substitutes for proof. If the stop reply is lost, keep new allocations blocked. The owner must use the dedicated dispatcher's own supervisor to identify and retire the original dispatcher and its process group, then establish the original worker's PID/group and port absence. Do not signal a replacement or an unverified process. Run `RuntimeGuard.startup()` on a fresh controller to reconcile from the unchanged journal and independent OS observations before rearming. If those observations are unavailable or the port is still occupied, retain the reservation. Do not retry the stop, edit the journal, or bypass the gate.

Closed operation records remain in the journal so a delayed old entrypoint cannot claim a new operation. Missing, malformed, symlinked, non-private, definition-mismatched or other-boot authority fails closed. The journal is bounded to 512 operations and 1 MiB; exhaustion stops admission. Do not delete records, reset the journal, or reinitialize a used directory to recover capacity. Reboot reconciliation and authority maintenance need a separately reviewed procedure.

Observed on Python `3.13.13`: all 27 deterministic cases passed, including owned launch/release, fresh-controller reconstruction, surviving children, a moved leader, stale identity/argv/digest/listener evidence, missing/corrupt authority, pending exec, delayed old invocation, and lost start/stop replies. The startup regression holds the journal lock while the dispatcher returns its start reply. Ownership reads and reply recording wait within the caller's deadline; they do not resend a management request or weaken the independent release proof. The fixtures cover a protected HTTP stream, unsafe inference-key files, refusal to run a native-MTP profile with a target-only definition, and refusal to send requests to an unpinned port, an unverified listener, or another user's dispatcher. They also verify that a replacement dispatcher receives no stop request and that the reservation stays blocked while the worker remains. The cases confirm `A10/A16/A17/A18` behavior at this fixture boundary only. The existing two Mac process fixtures also passed in five consecutive runs. Read-only self-process checks observed the new Darwin boot-session, argv and executable-digest helpers; they did not execute the production launch path.

Source SHA-256: [`test_process_evidence.py`](tests/test_process_evidence.py) `c29a44985f82a03db5a31ee73997c853efa2e50b402d1df0aa236e2cca299fcb`; [`process_evidence.py`](owner/process_evidence.py) `81ca5578703b0f44af41cb978b1d855a4be102fbde1f11f3953c10b129dda208`; [`launch_entrypoint.py`](owner/launch_entrypoint.py) `4a4be37c618c881b733a70c683859514f6e76e99c62686eb00c864dc55827863`.

The earlier qualification baseline passed 157 local-LLM regressions and 10 libvirt unit tests. The two opt-in Mac process fixtures also passed in a fresh run; they remain separate from engine qualification. Scoped Ruff formatting/default lint and Pyright passed. Bandit reported four low-severity review points in `process_probe.py`: the subprocess import, two fixed `/usr/sbin/lsof` argument-array calls, and the explicit `execve` boundary. These were reviewed, not suppressed or described as a clean security scan. jscpd was unavailable; no duplicate detector was installed. An advisory-only `pip-audit` check of all 35 installed development distributions completed with zero reported vulnerabilities or skipped packages. It used temporary pinned requirements with `--disable-pip --no-deps`; no dependencies were resolved, installed or changed. This does not audit uninstalled native/provider dependencies or every platform in `uv.lock`. No Nix outputs changed or system configuration was applied.

#### Approved managed Ripple smoke on Darwin ARM64

One temporary, authenticated loopback dispatcher ran the installed `llamactl` qualification binary (`v0.23.1`, executable SHA-256 `674bf462a344f63125650dd87c2e8cbadb861abdf6d1790a627c2615f7eb2903`). The server was the official [llama.cpp `b12597` macOS ARM64 release](https://github.com/ggml-org/llama.cpp/releases/tag/b12597), commit `919794500475862f6768c353255469dc661cb734`, executable SHA-256 `685941b8df982e4e205fd20492f9aaa9418f2d1224ba3d311a686abd0edb0439`. The exact model was [`Ripple-65B-Preview-Q4_K_M.gguf`](https://huggingface.co/AtomicChat/Ripple-65B-Preview-GGUF/blob/df550a7178a87bbfb6ee2bdbd37603c553d536ee/Ripple-65B-Preview-Q4_K_M.gguf), SHA-256 `51de49f0833201d82e624c1273a0316dca6c281616371770213f0c6d277b8652`. The temporary profile used target-only mode, one slot and a 2,048-token context. The tests did not register a production profile or change installed software or system configuration.

- `A10/A16/A18`: `RuntimeGuard` started the owned worker and verified the expected model. Fresh controller objects recovered the allocation. In a stop-only run, the process and its group were absent while the loopback port remained in TCP `TIME_WAIT`. Fresh controllers refused release until an exclusive bind succeeded, 27.20 seconds after the stop call began. Release after completed streaming followed the same rule and reconciled at 26.26 seconds.
- `A05/A09/A22`: The text-only test refused a stream with `unsupported_feature` and kept the reservation because it could not verify idle. In a separate temporary profile with `reasoning_separation` enabled, native token counting and the managed stream reached `[DONE]`. The response used separate `content` and `reasoning_content` fields. The test recorded field names, not reasoning text. A fresh controller verified idle after completion. This is evidence for the tested llama.cpp profile, not a feature claim about the native SDK shim.
- `A17/A18`: The live dispatcher exposed a race between its start reply and the exec gate's journal lock. The regression above reproduced it through the guard before the fix. The successful live run used the deadline-bound lock fix; no management POST was replayed.

**Managed cancellation passed for this exact tuple.** In a separate run with `reasoning_separation` enabled, an independent check verified the worker's process identity, loopback listener and exact authenticated readiness. The guard yielded a nonterminal frame from a request capped at 768 output tokens. An authenticated probe of the owned single slot reported `is_processing: true` while the reservation was `busy`. The consumer then closed the guard stream. The guard ran cancellation and retained the generation reservation until its authenticated `/slots` check reported the slot idle. The close returned after 2.03 seconds with the resident allocation still reserved and `ready`. This is guard close-to-return time, not an isolated measurement of when the engine became idle.

A fresh controller recovered the allocation and completed a distinct request to SSE `[DONE]`. The harness observed exactly two distinct completion POSTs, one per request, and no replay. Stopping the owned worker initially returned `resource_conflict`: its PID and process group were absent, but the port was in `TIME_WAIT`. Fresh controllers kept the `releasing` reservation through 79 refused checks. Release was verified and reconciled 26.27 seconds after stop began, when an independent exclusive bind succeeded. The temporary dispatcher's PID and group were also absent after teardown.

**Qualification remains open.** The cancellation run did not independently measure GPU memory release or cover operating-system crash, power-loss durability, escaped helpers, or retained engine pools. The separate attached-mode run is described below. It did not exercise the unverified-idle branch on the live backend; the earlier text-only refusal remains separate evidence. The MLX and oMLX SDK routes remain unqualified; GLM was not run. Same-user mutation of the trusted launcher, journal or launch code is outside this exclusive-control contract. Do not register an unqualified tuple or mark issue #21 Done.

### Use guarded single-model HTTP inference

[`LlamaCppChat`](owner/inference.py) implements the inspected single-slot llama.cpp API at source revision `919794500475862f6768c353255469dc661cb734`. It is not a generic promise about every OpenAI-compatible server. The pinned [server contract](https://github.com/ggml-org/llama.cpp/blob/919794500475862f6768c353255469dc661cb734/tools/server/README.md) provides native rendered-token counting, slot observations and key-file authentication. Installed binaries still need their own qualification.

From the repository root, exercise the inference and attached contracts without engines or weights:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_managed_inference.py
python3.13 -B -m unittest discover -s local-llm/tests -p test_attached_inference.py
```

Observed on Python `3.13.13`: all 28 managed-inference and nine attached-inference cases passed. The managed tests cover byte-preserving SSE, tool-call/result round trips and capability gates, separate reasoning, exact profile-pin routing, repeated requests, exclusive admission, fresh-controller ownership checks, opt-in cold start, protected endpoints, connection-time port replacement, malformed input/counts/streams, cancellation and no replay after failure. The attached tests cover authenticated inference, stale identity/argv/digest/listener/boot refusal, external busy work, unknown cancellation, safe detach, optional attach-on-inference and generation pressure without eviction.

After an operator has qualified a native tuple and supplied its trusted bindings, the managed adapter composition is:

```python
inference = LlamaCppChat(
    definition.port,
    approved_served_model_id,
    bearer_token_file=definition.api_key_file,
)
adapter = ManagedForegroundAdapter(
    driver,
    {profile_pin: approved_served_model_id},
    inference={profile_pin: inference},
    generation_admission=trusted_generation_admission,
)
```

This is a binding reference, not an installer or a provisioned production configuration. The driver, definition, profile pin, served ID and headroom policy must already be reviewed together. `trusted_generation_admission(profile, owned_server, deadline)` must independently check actual generation headroom and external allocations; its default is denial. Never derive the approved served ID or executable pin from an arbitrary HTTP reply.

- **Preflight:** Bind and recheck the owned endpoint before native `POST /v1/chat/completions/input_tokens`. Count the rendered template and tools, never raw string length or an estimate. Reject an unknown counting API. Bound JSON, messages, output and response size. Accept the selected profile pin as the logical model selector and route only to its bound native served ID. Pass exactly the enforced `max_tokens`; reject other model IDs, conflicting caps, non-streaming requests, unsupported parameters and uncertified features.
- **Cold start:** `RuntimeGuard` disables inference autoload by default. Explicit opt-in can first admit and warm the approved model in an empty reservation so its native renderer exists. An invalid rendered context may therefore leave that approved model warm, but no chat generation is dispatched. Inference cannot evict or switch another pin.
- **Streaming:** Forward validated SSE frames unchanged. Require one integer-indexed choice, stable completion/model identity, a finish frame followed by `[DONE]`, and bounded framing/aggregate bytes under the request deadline. Tool-call and native `reasoning_content` deltas require the selected profile's unconditional capability evidence. Tool-call/result history is preserved without execution and passes through the same gate. Unknown delta fields, malformed tool fragments and truncated HTTP bodies fail closed. The pinned server does not enforce named `tool_choice`, so this binding rejects that selector before provider dispatch rather than silently using `auto`. Tool execution, other protocols, multimodal bodies and arbitrary sampling parameters are not implemented by this binding.
- **Cancellation:** Close only the exact active connection. A free slot is insufficient when the request may still be queued. Confirm a consumed request plus independent single-slot idle observations; a reconstructed controller cannot invent lost receipt proof. Uncertain work stays reserved until exact idleness or independent allocation absence is proved. Socket reads remain bounded by the request deadline; these fixtures do not establish native cancellation latency or GPU release.
- **Endpoint binding:** Managed and attached inference recheck process/listener identity after each new TCP connection and before HTTP headers or body bytes. The deterministic replacement-at-connect cases confirm that an unverified endpoint receives no HTTP request. The qualified deployment must retain exclusive control of its fixed listener; this is not an OS sandbox or proof about escaped helpers.
- **Credentials:** [`credentials.py`](owner/credentials.py) reads only the configured private inference file. Its contents enter `Authorization` headers for readiness, count, slots and generation, never argv, prompts, journals or error messages. Management uses its separate credential. No redirects, caller-selected endpoint or credential override is supported.

#### Attach without provider or model authority

[`AttachedHTTPAdapter`](owner/attached.py) supports the same explicitly qualified, single-model native API bundle. Generic OpenAI compatibility alone is insufficient: this variant requires the inspected native counting and slot APIs and a model already resident in a fixed server, not a catalog that triggers load or eviction.

The operator supplies `AttachedProcessBinding(profile_pin, process_identity, exact_argv, executable_sha256, port, boot_session)` and `DarwinAttachedEvidence`, plus explicit host and generation admission callbacks. The process must be the configured group leader and own the loopback listener. Birth, UID, executable digest, complete argv, boot and listener evidence are independently rechecked. The resulting allocation handle remains stable when reattaching the unchanged external service.

Owner start attaches; owner stop detaches only. The adapter exposes no provider start/stop or model load/unload authority. It does not convert an idle HTTP reply into allocation ownership. Unknown generation work blocks detach until verified; independent PID/group/port absence can reconcile a reservation without changing any external service. After a reboot, recovery requires a known, stable boot session, repeated PID/group absence and a free port; a boot mismatch alone does not release the reservation. Detaching does not free the external model's memory, which the shared host admission policy must continue to count. Delegated LM Studio/Ollama lifecycle and retained pools need their own adapters and evidence.

**Live attached Ripple passed for one fixed loopback worker.** The test launcher, not `RuntimeGuard`, started the same pinned `b12597` executable and Ripple GGUF described above. The temporary attached profile used target-only mode, one slot, a 2,048-token context and `reasoning_separation`. The harness verified the boot session, process birth, PID, group, UID, executable digest, full argv, listener and exact authenticated model. An anonymous completion probe was denied. The guard attached with measured host and generation admission, a fresh controller recovered the allocation, and native counting and streaming reached SSE `[DONE]`.

A fresh controller detached and cleared only the guard reservation. Inference through that guard then returned `not_ready`. An independent client verified the unchanged process, listener and served model and completed a distinct authenticated request. Only after that proof did the separate launcher stop its own worker and verify PID, process-group and port absence. This did not test attached cancellation, concurrent external clients, delegated load/unload, retained pools or GPU memory release. No production profile was registered.

Source SHA-256: [`inference.py`](owner/inference.py) `45ce43f3fbad61a6014a44369da51b302b54b218baaaec9d9dc5b4f6badcffbd`; [`attached.py`](owner/attached.py) `e1605f9f7e5d27f8661dc9118614d1db58664458befd6d5600bd6e2ed87ab39c`; [`credentials.py`](owner/credentials.py) `3e30ccdb07ad304bab50b455f8bce8c3477d998bb30dda7fab3d46045e5b384d`; [`test_managed_inference.py`](tests/test_managed_inference.py) `da94081dc62675d0d51c60b67bccb7c425cf9da4c36a97547f895da477da1b94`; [`test_attached_inference.py`](tests/test_attached_inference.py) `f2a7b7fac86d6bba1051a6b7dc23da0ec2aa550cb19af4e3a041f213a8598be2`.

#### Remaining MLX API gap

Do not reuse the llama.cpp readiness/count/idle assumptions for MLX:

- At pinned [MLX-LM source](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/server.py), `/health` reports whether the generation thread is alive. `/v1/models` scans cached model catalogs and adds the configured model; neither establishes that preload finished. There is no equivalent native rendered-input-token and single-slot observation contract in this server.
- Pinned [MLX-VLM health](https://github.com/Blaizzy/mlx-vlm/blob/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/server/app.py) reports `healthy` with explicit loaded-model and readiness fields. Its server is a package, not the former `mlx_vlm/server.py` file. Its generation, cancellation and token-count semantics require a separate binding.
- Pinned [oMLX health](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/omlx/server.py) distinguishes pending pinned preload, but healthy status can coexist with a pool that has no loaded model. Pool identity and retained allocations need explicit evidence.

The owner selected a bounded native-state/token shim under the accepted [D07 boundary](adr-0001-launcher-boundary.md#go-no-go-criteria). It keeps `RuntimeGuard` and `llamactl`, and delegates numerical execution to the pinned SDKs. This approval covers fixture implementation, not runtime installation, model downloads, native execution or deployment. The stock-server limitations above remain relevant; OpenAI-compatible routes are not evidence of equivalent work-state semantics.

#### Verify the approved SDK shim without native packages

Run this deterministic suite from the repository root:

```bash
python3.13 -B -m unittest discover -s local-llm/tests -p test_native_bridge.py
```

Observed on Python `3.13.13`: all 16 cases passed. Tests enter through `RuntimeGuard` and substitute only the external SDK, launcher/OS ownership, or network boundary. They load no native package or model weights. The suite covers exact count and stream framing, delayed request bytes after cancellation, fresh-controller stop/reconciliation, failed completion barriers, private SDK failures even when the error reply also fails, all three SDK bindings, refusal of CPU-only/default-CPU runtimes before model loading, native context overflow, unknown oMLX scheduler ownership before numerical dispatch, refusal of its missing-template-method plain-prompt fallback, and separately selected installed-version LM/VLM contracts.

[`NativeBridge`](owner/native_bridge.py) exposes a private, authenticated loopback service for one allocation and target. Before dispatch, [`FencedNativeChat`](owner/fenced_chat.py) arms an immutable generation ID with the exact request-body SHA-256. Cancellation closes an armed lease or tombstones an unknown ID so delayed request bytes cannot start work. The HTTP boundary permits at most eight request workers and applies an absolute per-connection wire deadline.

**Native lease budget and recovery.** Each worker allocation has a 512-entry ledger. Each armed generation and each cancellation for a previously unknown ID uses one entry. Closed entries remain for the worker's lifetime so an old generation cannot rearm or replay on that allocation. The guard checks capacity before recording a generation and returns `admission_denied` when the ledger is full. Reopening the controller does not replenish it.

To restore capacity, stop the exhausted owned worker with `RuntimeGuard.stop(profile_pin)`. If release is still pending, use a fresh controller's `startup()` to reconcile; do not start a replacement until the guard verifies release and reports no allocation. Then use `start(profile_pin)` to create a fresh worker allocation with an empty ledger and a different handle. The weightless foreground fixture verifies both the refusal and the recovery. Do not clear the ledger in place or reset the separate durable launch journal.

Cancellation acknowledgement is not idle evidence. A running native call may remain blocked; the reservation stays charged until its generator is closed and the native completion barrier succeeds. The exact lease must be `closed` and the worker independently reported idle. A failed SSE write does not invalidate a successful native stream close and completion barrier. A failed close, failed synchronization or unknown SDK outcome retains capacity and does not trigger replay or an implicit process stop. Reconstruction can recover verified process ownership for cancellation without treating that identity as idle proof. Warm model memory remains charged until the separate owned-process release proof succeeds.

The SDK bindings have distinct rendering and work contracts:

- [`MLXLMEngine`](owner/native_mlx.py) verifies the active tokenizer renderer is the pinned Jinja template, not an SDK override, and passes the resulting token IDs directly to native `stream_generate`, with `draft_model=None`. It closes the exact generator and synchronizes the SDK's actual generation stream, not just a default GPU stream.
- [`MLXVLMEngine`](owner/native_mlx.py) uses the native VLM message formatter and an explicitly pinned processor or tokenizer template. It rejects the plain-prompt fallback. It counts the effective prepared `input_ids` and preserves those exact IDs, mask and extra tensors into native dispatch. This binding is target-only text; image, audio, video and diffusion inputs are unsupported.
- [`OMLXEngine`](owner/native_omlx.py) owns one `BatchedEngine`, not the server's multi-model pool. It requires the native template method to be callable rather than admitting the SDK's plain-prompt fallback. It supplies the native `_request_id`, uses native `tokenize_chat` output unchanged, and interprets finish reasons only on finished native rows. Before and after generation it checks known request IDs, collectors and deferred scheduler work, then synchronizes the scheduler's actual stream on that engine's own single-worker executor. A vanished collector or a healthy pool alone cannot establish idle. Unknown SDK requests prevent dispatch; they are not adopted, cancelled or stopped.

The owner separately approved adapter code and weightless fixtures for the installed SDK contracts. [`LMStudioMLXLMEngine` and `LMStudioMLXVLMEngine`](owner/native_vendor.py) are explicit variants, not automatic fallback paths. These variants describe SDK calls for a later owned shim process; they neither attach to nor control LM Studio's server or pools. The LM variant omits the unsupported `stream` keyword while retaining synchronization of that SDK's native module generation stream. The VLM variant uses native `prepare_inputs`, preserves the installed dispatcher's special-token rule, and forwards the exact resulting IDs, mask and extra tensors through its native prepared-input branch. Its fixtures cover the four named Gemma families and the non-Gemma rule. No estimator, replacement numerical engine, vendor wrapper invocation or extra public model-selection interface was added. The six recorded SDK source fingerprints identify the reviewed contract, not the complete runtime closure or execution approval.

All reference and installed-version bindings require a canonical local model directory, offline hub/transformer settings, disabled remote model code, a pinned chat-template SHA-256, and an explicit trusted `runtime_verified()` callback before native imports. They reject missing Metal support or a default CPU device instead of selecting a fallback. The [T02 packaging record](qualification.md) notes that the locked MLX build disables Metal; that environment alone cannot qualify this route. Token counting returns the actual positive native count even above the context cap, so the guard can return `invalid_request` without dispatch. Generation independently checks the hard native context cap again.

The shim currently supports only its fixed target-only text request subset. Tools, separated reasoning, media, arbitrary sampling parameters, retained pools, drafts and offload are not implemented by this route. Do not infer support from the broader SDK or llama.cpp adapter. No numerical engine, speculative algorithm or alternate public model-selection interface was added.

#### Verify the fenced native foreground route

Run this source-only suite with the development interpreter. It starts only weightless fixtures:

```bash
python3.13 -B -m unittest discover -s local-llm/tests -p test_native_foreground.py
```

Observed on Python `3.13.13`: all 16 cases passed. The fixture uses exact synthetic interpreter, stdlib, SDK, worker and model fingerprints, a reference MLX-LM SDK double, and a `llamactl` `v0.23.1` management HTTP double. It exercises the real admission policy, operation gate, journal, readiness handshake, bridge, client and `RuntimeGuard`. OS trust/process/memory samples and SDK numerics are external fixture boundaries. No installed interpreter, SDK, model, or `llamactl` executable runs in this suite.

[`native_service.py`](owner/native_service.py) composes one `PinnedNativeWorker` with `DarwinLocalProcessEvidence`, `LlamactlForegroundDriver`, `FencedNativeChat` and `ManagedForegroundAdapter`. Register it with `RuntimeGuard` only after exact tuple qualification, keyed by the approved provider/resource. Its custom backend settings call the trusted `launch_entrypoint.py` gate with `-I -S -B`; the instance options bind the fixed model ID, port and evidence directory. `llamactl` has no authentication header on its health check, so `/owner/live` returns only an empty `204` after load. The guard checks the authenticated `/owner/ready` allocation handle and model ID after verifying the exact process and listener. Readiness is not a management status, model-list label, or proof of release.

The gate verifies the runtime *before* executing its interpreter, then records the group and `exec`s the worker for exactly one operation. The [worker entrypoint](owner/native_entrypoint.py) independently verifies that operation's dispatcher, group, full argv, boot, port and definition digest. It then reads the private inference credential, chooses the explicit SDK contract and loads only the pinned local model; it does not bind before successful load and synchronization. It starts with a fixed, minimal offline environment and a restricted import path; it discards SDK stdout/stderr and disallows core dumps. Structured native errors carry only known codes and retryability, not arbitrary diagnostics. An explicit stop can address an exact recorded group that is stuck before opening its listener; it cannot send inference credentials to it. Release still requires independent process, group and port absence. Lost management replies additionally require the old dispatcher's disappearance, not a replay or a response from its replacement.

[`native_admission.py`](owner/native_admission.py) requires a fresh, normal-pressure Darwin unified-memory sample. It uses free physical pages after subtracting speculative pages and does not credit inactive, purgeable or swapped memory. Cold start charges the full pinned peak plus a positive system reserve. Warm use requires the full budget plus a positive generation margin on top of current physical use, checked before native counting and again before generation. The resident model is not subtracted. Physical use includes external residents; headroom is a conservative observation, not an OS reservation against racing external allocators. Use a dedicated managed inference slot, exclude external mutation and competing inference allocators, and retain the independent reservation and inventory checks. Missing samples or unproven headroom deny new work, not release.

##### Approval record for a later native test — do not deploy yet

- Select exactly one contract: `reference/mlx-lm`, `reference/mlx-vlm`, `lmstudio-vendor33/mlx-lm` or `lmstudio-vendor33/mlx-vlm`. None provide vision, tools, separated reasoning, draft/offload modes, or multi-model pools. There is deliberately no native oMLX launch definition.
- Supply independently reviewed [`NativeRuntime` and `PinnedTree`](owner/native_runtime.py) records, not digests learned from the candidate at launch. Pin the ARM64 macOS build, exact CPython 3.11 patch version and Mach-O digest, and the complete read-only Python prefix, SDK site directory and first-party worker tree. Supply a separate fingerprint for the canonical, data-only, local safetensors model tree and pin the template, VLM template target when applicable, profile and limits. Each inventory hashes paths, modes, file sizes and contents; additions, removals and changed members reject the record. The six vendor sources are additional checks, not substitutes for this inventory.
- Use canonical, root-controlled mount paths on read-only volumes, not a user-mountable path under `/Volumes`. User-writable application assets do not qualify. Symlinks, hard links and nested mounts within approved trees are rejected. The verifier checks supported thin ARM64 Mach-O dependency commands against exact approved files and the pinned macOS dyld shared cache. Missing or ambiguous load paths and unsupported image formats fail closed. The worker restricts Python import roots and checks observed native images after load, at readiness/idle probes and during preparation/streaming. This is a trust boundary for reviewed code and the host OS, not a sandbox for malicious native code or an untrusted administrator. No approval record is generated by discovery or tests.
- Provision the existing private state and journal through their explicit first-use interface. Protect the gate's interpreter, source and inherited dispatcher environment. Use the dedicated dispatcher with the exact launcher pin, canonical config and full argv, no remote/docker/automatic/independent mutation paths, and no exposed inference proxy. Review `native_backend_settings`, `native_instance_backend` and the full wire options before provisioning; do not copy live replies into policy. Approve both memory margins and the model budget for the exact tuple. Missing or incompatible prerequisites are blockers, not grounds to weaken verification.

Source SHA-256: [`native_entrypoint.py`](owner/native_entrypoint.py) `0803058f2e432905bfa725d01a2ec0a702edb00110af1b0df9ea903555c96299`; [`native_runtime.py`](owner/native_runtime.py) `d5b196d334fa022f853e20d3bd020bf321dea4bb6a91b08df9d89e3c6539ac7a`; [`native_admission.py`](owner/native_admission.py) `b754bfc10e8a919134d15749d3414f97a4cb72f46db9e506db1e3324ef83d408`; [`native_service.py`](owner/native_service.py) `521495090faa30e9680c0d3e7722c44a0b7639431f94810892f10a4b3588845d`; [`test_native_foreground.py`](tests/test_native_foreground.py) `635c4e88461e9b9adcf288a3b665ba4c4af39f6b8d6436c38863c46fcd08c969`.

Shared source SHA-256: [`launch_identity.py`](owner/launch_identity.py) `c8cc4d6ec4e974d26bed751f3f0ba355011510f9a1dea994bbe79390929f03c3`; [`launcher.py`](owner/launcher.py) `7b1afa84aa1131b72246f512a219d79db36515ecb2fec52d3e8ffe5e633a138f`; [`llamactl_driver.py`](owner/llamactl_driver.py) `b3e556a53aa000ccaa40610e382a61051f82b661a8fef25a793af671b50f8e09`; [`managed.py`](owner/managed.py) `b52838b815b8f2cf68eeb8cfb4bba5aae638a898f8c467beb80e9a6b63fe8f91`; [`profiles.py`](owner/profiles.py) `851a26a7a544296a097b9dd0bc8f48585e7e5c65985c56c2402c4671f350a811`; [`runtime.py`](owner/runtime.py) `d8500dab05327efd20fdb2fd66af3c1c548cdba8e917c53ac3ff4d0c74c8497c`.

No immutable installed tuple or host registration is supplied. Native SDK compatibility, real GPU completion and release, cancellation latency, and absence of escaped helpers still require separately approved qualification. No MLX/oMLX server, native SDK or real model was executed or certified by this change.

**Metadata-only external-runtime inventory.** With owner approval, static inspection found LM Studio MLX bundle `1.11.0` and its declared vendor packages `app-mlx-generate-mac26-arm64@33` and `cpython3.11-mac-arm64@10`. The app environment declares Python `3.11.9`, `mlx-lm 0.31.3`, `mlx-vlm 0.6.5`, and `mlx`/`mlx-metal 0.32.0`. These are package/configuration claims, not an executed interpreter-version or Metal-availability check. The vendor roots are user-owned and user-writable; no immutable dependency-closure record has been approved.

All six inspected SDK source files differ from the selected reference commits. In particular, the installed VLM dispatch module lacks the mandatory `_prepare_generation_inputs` helper, and the LM streaming signature differs. The inspected LM/VLM distributions have no `direct_url.json` commit records. Matching version labels therefore do not authorize reuse of the reference binding. The isolated gate and worker's first-party import closure parses with Python 3.11 grammar. The controller remains on development Python 3.13; this is not Python 3.11 runtime compatibility qualification. No oMLX SDK was found in the inspected standard environment prefixes or declared vendor packages; this does not establish absence from every custom location. No vendor wrapper, interpreter, post-install script or SDK was executed, and no application assets were copied or modified. The owner approved explicit installed-version adapter code and kept native oMLX blocked. The installed-version adapters pass weightless guard-level fixtures, not a production integration test. Production deployment still requires an approved immutable closure and local model, operator-reviewed bindings and exact native smoke results. Application assets were not copied, modified or qualified.

**GLM preflight remains blocked.** A read-only inventory of the installed `lmstudio-community/GLM-4.7-Flash-MLX-8bit` found seven local safetensors shards totaling 31,820,995,332 bytes (29.64 GiB). The index references those exact shard names. The model declares `glm4_moe_lite` and 8-bit quantization without `auto_map`. The installed `@33` SDK has a module for that model type and matches all six reviewed vendor source files. This is metadata and selected-source evidence, not a model or runtime closure fingerprint. The interpreter, SDK and model directories are user-writable on writable volumes. None qualifies for the read-only-root contract. Review an exact immutable runtime and model record under [#42](https://github.com/dragoscirjan/nixos-config/issues/42) before a guarded GLM test. The [weightless staging runbook](native-runtime-staging.md) records the copied runtime layout and static link result; mounted attestation is still pending. No vendor code or model was executed during this inventory. In a separate direct test outside the guard, LM Studio `0.4.18+1` mapped to the expected checkpoint but timed out without selecting an engine or making the model resident. No inference ran; this result does not qualify the guarded route.

Source SHA-256: [`native_bridge.py`](owner/native_bridge.py) `5ea8432cf7b882b73434dcbc48134635621b3ee8332a5b5ef531758ab925e37a`; [`fenced_chat.py`](owner/fenced_chat.py) `0fb11bdd61d71a47d8091e8148b496e2055a8c3385f89383d28053bd59a07044`; [`native_mlx.py`](owner/native_mlx.py) `d082a30be8f1351f42516e1f0ae1c535ec15cbc2179a675bbf8c17cd9e7fd6bd`; [`native_omlx.py`](owner/native_omlx.py) `fa1627a0b3512a1539bece8a5f17e2b05c3d552f118698c9f42c9f541481fc39`; [`native_vendor.py`](owner/native_vendor.py) `8715670586fa6b3c12db61da1d7784801543fdfe0904f0e675fabaf99f654d9d`; [`test_native_bridge.py`](tests/test_native_bridge.py) `927803c4a497e133064eedd299b189423506197ff1bb2a29fcc638c30329a03e`.

#### Issue #21 acceptance coverage (no boxes checked)

| Assigned checks | Source/fixture result | Not yet established |
|---|---|---|
| `A03`, `A04`, `A13` | One guard request interface for the managed foreground and attached fixtures. Reference and vendor MLX contracts are selected explicitly. oMLX is a single-engine fixture only. | Pinned owner-client interoperability and live conformance. Native oMLX remains blocked unless an installed prefix is qualified or the owner approves a scope exclusion. |
| `A05`, `A06`, `A08`, `A09` | Expected: exact native counts and terminal SSE; no replay, fallback or false-ready state. Observed: count and barrier precede completion; cancellation/disconnect retains capacity until proof; wrong dependencies and unsupported capabilities prevent work. Structured errors retain code/retryability. Existing llama.cpp fixtures cover gated tools and reasoning separately. | Native streaming/cancellation timing, actual model identity and route, network/isolation observations. Native tools, vision and reasoning separation are unsupported here. |
| `A10`, `A11`, `A12` | Managed operation can start, stop and independently prove release across controller objects; stopped/idle labels are not release. Attached fixtures and one live Ripple run detach without stopping/unloading; delegated model operations are rejected in these routes. | Independent Metal memory release, attached cancellation, and broader attached conformance remain unverified. No delegated model or retained pool ownership claim. |
| `A15`, `A16`, `A17`, `A18` | Shared guard and Darwin policy deny cold or warm work without measured headroom; warm usage stays charged, independent release gates replacement, and lost start/stop replies retain capacity without replay. | Characterize real host headroom, native latency, escaped helpers and fresh-controller recovery with approved execution. |
| `A22`, `A23` | Private credentials and sanitized structured errors; exact closure, model and platform binding. Missing members, unknown linkage and an outside loaded image fail closed in fixtures. | Immutable installed approval record, native dependency security audit, native execution and provenance evidence. |

## D07 decision and limits

The owner gave a [conditional go for D07](adr-0001-launcher-boundary.md): `llamactl` for launching and routing owned backends, tested exclusive provider management only, and no ownership of shared or ambiguous allocations. The Linux and Mac observations show why explicit provider adapters and authoritative admission/reconciliation are still necessary before production. Do not stack launchers or build a replacement numerical engine without a demonstrated requirement.

| Check contribution | Evidence now | Still required |
|---|---|---|
| A03 / A06 | Custom fixture boundary, unsupported pass-through, and provider-side cancellation for the two tested native tuples. | Production adapter protocol/feature coverage and other runtimes are not established. |
| A10 | Owned fixture lifecycle plus unrelated sentinel preservation. | Real-provider worker ownership and independent memory-release evidence. |
| A11 / A12 | Provider contracts, HTTP-double tests and one native cold/exclusive load/release observation per provider. | Shared or concurrent ownership and the full attached/delegated-mode contract; inventory snapshots alone are insufficient. |
| A14 / A15 / A16 / A18 | Concurrent starts and streams, fixture switching and recovery, and controlled failures that block native-backed replacement. | T05 has guard-level fixture coverage above. Native adapter and integrated validation remain open. |
| A21 / A23 | Candidate permission checks, pinned release provenance, and active engine/runner identities for the native observations. | The owner accepted the bounded scope. The production permission matrix and complete artifact provenance remain open. |

No global acceptance check or C1/C2 tuple is marked passed by these partial contributions. Final quality, memory, long-context, performance and native Mac qualification remain open.

## Validation limits

The PR #41 review follow-up passed 189 local-LLM tests, two opt-in macOS process fixtures and 10 libvirt tests. These checks cover source and fixture changes only. They did not rerun native Ripple or start any native MLX/oMLX worker.

The expanded Linux harness revision passed 34 deterministic tests, six native public-CLI acceptance checks, Python syntax checks, the available Ruff formatter/default lint rules and 15 native weightless observations. New behavior was added in observed RED/GREEN slices through the owner-approved qualification CLI, fixture HTTP and provider REST seams; the receipt records those development failures separately from passing final observations. The source hashes identify the final revision, not a native provider or Mac certification. There is no existing CI workflow; these qualification commands remain explicit opt-ins rather than automatic provider starts.

An additional Ruff security scan reported six `S603`, one `S310`, one `S104` and one `S105` review point. Subprocesses use argument arrays with the approved installed launcher or fixed first-party Python entry points; launcher children retain restricted environments. The URL opener permits only explicit loopback HTTP/HTTPS origins, disables proxies and rejects redirects. `S104` is the negative wildcard-environment test, not a wildcard bind; `S105` is a dummy test credential. These findings were reviewed, not suppressed or described as a clean security scan. Pyright, Bandit and jscpd were unavailable and were not installed. No complete security/dependency audit is claimed.

## Sources

- Pinned SDK work/rendering contracts: [MLX-LM generation](https://github.com/ml-explore/mlx-lm/blob/2d4df8d94a80c0f9f8794e54fafee08728b04fc6/mlx_lm/generate.py), [MLX-VLM dispatch](https://github.com/Blaizzy/mlx-vlm/blob/22592742ba2b9c56acd37982e0dacd5f61b662ee/mlx_vlm/generate/dispatch.py), [oMLX batched engine](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/omlx/engine/batched.py), [oMLX work executor](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/omlx/engine_core.py), [oMLX deferred scheduler work](https://github.com/jundot/omlx/blob/9d0f474bcb698d123c9eafdae683d613a58ebcd2/omlx/scheduler.py).
- [llamactl custom backends](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/custom-backends.md), [configuration](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/configuration.md), [authentication](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/authentication.md), [startup restoration](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/manager/manager.go), [LRU implementation](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/manager/lifecycle.go), [process-group signals](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/instance/process_group_unix.go).
- [LM Studio model inventory](https://lmstudio.ai/docs/developer/rest/list), [load](https://lmstudio.ai/docs/developer/rest/load), [unload](https://lmstudio.ai/docs/developer/rest/unload).
- [Ollama running models](https://docs.ollama.com/api/ps), [generation/retention API](https://docs.ollama.com/api/generate), [preload/unload FAQ](https://docs.ollama.com/faq#how-do-i-keep-a-model-loaded-in-memory-or-make-it-unload-immediately).
