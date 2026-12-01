# Qualify the launcher and lifecycle boundary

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

Fixture SHA-256: `test_runtime_guard.py` is `6b43cd1d1ea04fbd66f9be06ee5a51ceabade72d066dc2fbd991c34650b9d5b5`; `owner-catalog-v1.json` is `27e93fa8c4a3fd2146e649c4b1ca8e2125311c977a2c9ab63295dd40735c9bfb`.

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

[`ManagedForegroundAdapter`](owner/managed.py) is the `RuntimeGuard` adapter for this lifecycle. It needs a trusted driver that dispatches only approved launches, verifies the owned operation and port, revalidates ownership before stopping, and separately proves release even after a controller restart. Neither a missing inventory entry nor a successful stop reply proves release. The adapter does not wire a real launcher or support inference, attached ownership, or a retained engine pool. Those paths must not be enabled without their own implementation and evidence.

### Verify the llamactl management driver

From the repository root, exercise the `v0.23.1` management contract with a local HTTP double and a weightless backend:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_llamactl_driver.py
```

Observed on Python `3.13.13`: all five cases passed. For `A10/A17/A18`, changing the pinned options after launch intent or during stop verification produced `backend_failure` without dispatching the affected action. Starting a `failed` instance required independent admission evidence. For `A16/A18`, neither a successful stop response with `stopped` status nor an abnormal exit with `failed` status freed the reservation while the fixture still showed an owned allocation. Recovery returned `resource_conflict` until the fixture independently confirmed release.

Fixture SHA-256: [`test_llamactl_driver.py`](tests/test_llamactl_driver.py) `600a33658dced52241ca05297bdc295567b1f24f7b6533477ba2bfe010dda560`; [`lifecycle_fixture.py`](tests/lifecycle_fixture.py) `dabb65aeb688e0d480efbd263cfc9aa055ef45bc1d94c83a4d36875385a5e765`; [catalog data](tests/fixtures/owner-catalog-v1.json) `27e93fa8c4a3fd2146e649c4b1ca8e2125311c977a2c9ab63295dd40735c9bfb`.

[`LlamactlForegroundDriver`](owner/llamactl_driver.py) uses the authenticated, bounded loopback management transport. It accepts a preconfigured custom instance with a fixed loopback port and explicit `docker_enabled: false`, `auto_restart: false`, `on_demand_start: false`, and `idle_timeout: 0`. Bind its approved instance name and an `options_digest` of the reviewed wire options to the exact profile pin. Do not copy a live reply into that policy without verifying the expected configuration. The driver also checks the instance ID from the catalog before start or stop.

The pinned [instance schema](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/instance/instance.go) and [handlers](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/server/handlers_instances.go) expose instance state, not the proof needed to establish process group ownership and release. A real `LocalProcessEvidence` provider must validate the executable and effective arguments, record dispatch intent durably, attest the exact owned allocation, and independently prove release across restart. The driver assumes exclusive management; its checks cannot make a separate read and POST atomic against an independent writer. No production evidence provider, engine profile, or native smoke test is included here. Do not register this on a real host with a fixture or with HTTP state as evidence.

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

Fixture SHA-256: [`check_host_process_evidence.py`](tests/check_host_process_evidence.py) `72c04885ce945692dd7d4f7da5e0cae3714379fdb490aed1f52dd3e909f23712`; [`host_process_fixture.py`](tests/host_process_fixture.py) `ea4a11367a1123aa132bfb080cbb91401bf49aaa93765e9bd368c292bec742b3`; [`process_probe.py`](owner/process_probe.py) `d5ae85435a583cc91a2a7bef62ec08a16008332347b8dd32038d4aa88207d47b`.

This is host evidence for the fixture only. It models controller reopen with fresh objects, not a crash of a live `llamactl` controller. It does not account for work that escapes the test group, pending launches, executable digests, GPU memory, or durable ownership across a host reboot. Do not register these probes as a production `LocalProcessEvidence` provider.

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

The expanded Linux harness revision passed 34 deterministic tests, six native public-CLI acceptance checks, Python syntax checks, the available Ruff formatter/default lint rules and 15 native weightless observations. New behavior was added in observed RED/GREEN slices through the owner-approved qualification CLI, fixture HTTP and provider REST seams; the receipt records those development failures separately from passing final observations. The source hashes identify the final revision, not a native provider or Mac certification. There is no existing CI workflow; these qualification commands remain explicit opt-ins rather than automatic provider starts.

An additional Ruff security scan reported six `S603`, one `S310`, one `S104` and one `S105` review point. Subprocesses use argument arrays with the approved installed launcher or fixed first-party Python entry points; launcher children retain restricted environments. The URL opener permits only explicit loopback HTTP/HTTPS origins, disables proxies and rejects redirects. `S104` is the negative wildcard-environment test, not a wildcard bind; `S105` is a dummy test credential. These findings were reviewed, not suppressed or described as a clean security scan. Pyright, Bandit and jscpd were unavailable and were not installed. No complete security/dependency audit is claimed.

## Sources

- [llamactl custom backends](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/custom-backends.md), [configuration](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/configuration.md), [authentication](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/authentication.md), [startup restoration](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/manager/manager.go), [LRU implementation](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/manager/lifecycle.go), [process-group signals](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/instance/process_group_unix.go).
- [LM Studio model inventory](https://lmstudio.ai/docs/developer/rest/list), [load](https://lmstudio.ai/docs/developer/rest/load), [unload](https://lmstudio.ai/docs/developer/rest/unload).
- [Ollama running models](https://docs.ollama.com/api/ps), [generation/retention API](https://docs.ollama.com/api/generate), [preload/unload FAQ](https://docs.ollama.com/faq#how-do-i-keep-a-model-loaded-in-memory-or-make-it-unload-immediately).
