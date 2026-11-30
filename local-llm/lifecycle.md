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

### T05 fixture-only start and recovery

Run the guard tests from the repository root with Python 3.13:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_runtime_guard.py
```

The tests use two synthetic profile pins, a controlled provider and a temporary state directory. They exercise one admitted managed start across two guard instances (A14), and a reopened guard that blocks another start after a lost reply until the adapter verifies absence (A16–A18, partial). An unreadable reservation also blocks another start. No launcher or weights are loaded.

The guard needs one private, persistent, local state directory shared by all controller instances on a host. Do not remove the lock or reservation to clear a conflict. An adapter may report absence only when it has verified that the recorded operation has no remaining allocation or pending work. Reconciliation does not stop or adopt processes, or replay a request.

The CLI and inference routes do not use this guard yet. Generation, cancellation, stop/switch, attached ownership modes and native provider recovery are not covered by this slice.

## Provider integration contract: documented, not live-qualified

The following native API facts were reviewed on 29 November 2026. The public pages are moving documentation, not installed-release certification. The owner then used the [provider procedure](provider-qualification.md) to confirm one exclusive load/release observation per provider on the Mac; see the [results](evidence/mac-m5-launcher-and-provider.md). The follow-up also observed native generation stop before unload and used controlled faults to verify that a real resident allocation with an `unconfirmed` release blocks replacement. No spontaneous provider failure or shared allocation is certified.

| Provider | Required boundary |
|---|---|
| Direct managed server | Own only the launched process/group and recorded allocation. Verify model readiness separately from HTTP liveness. Propagate cancellation; confirm owned process/release before admitting replacement work. The native launcher fixture covers part of this contract, not every real engine. |
| LM Studio/llmster | Inspect `GET /api/v1/models` and its `loaded_instances`; load through `POST /api/v1/models/load`, request `echo_load_config` and retain the returned `instance_id`; unload through `POST /api/v1/models/unload` using that handle. Verify the selected app, embedded engine, actual configuration and disappearance of only the delegated instance. HTTP health or a successful POST is not enough. |
| Ollama | Inspect `GET /api/ps`, including model/digest, retention and memory fields. An empty generation request can preload; `keep_alive` controls retention and `keep_alive: 0` requests unload. Reinspect the running inventory rather than treating an unload response as proof of release. Preserve the daemon and all unrelated/pre-existing models. |

**Attached ownership is not inferred from a model name.** A pre-existing ID/digest is not a new allocation owned by this platform. A before/after snapshot also does not rule out another actor racing a load. Native tests must establish unambiguous delegated ownership and release authority; otherwise reject managed-model-in-attached-provider mode and allow only the separately qualified attached-inference scope. Stopping a wrapper must not stop a shared daemon or silently leave owned weights resident.

The adapters must not download/pull a missing model, change quantization/context/expert settings or select another provider to hide failure. Source-level protocol support is not translation or real-provider capability evidence. Native local-only configuration, model identity, cancellation and resource accounting still need their exact provider tests.

## D07 decision and limits

The owner gave a [conditional go for D07](adr-0001-launcher-boundary.md): `llamactl` for launching and routing owned backends, tested exclusive provider management only, and no ownership of shared or ambiguous allocations. The Linux and Mac observations show why explicit provider adapters and authoritative admission/reconciliation are still necessary before production. Do not stack launchers or build a replacement numerical engine without a demonstrated requirement.

| Check contribution | Evidence now | Still required |
|---|---|---|
| A03 / A06 | Custom fixture boundary, unsupported pass-through, and provider-side cancellation for the two tested native tuples. | Production adapter protocol/feature coverage and other runtimes are not established. |
| A10 | Owned fixture lifecycle plus unrelated sentinel preservation. | Real-provider worker ownership and independent memory-release evidence. |
| A11 / A12 | Provider contracts, HTTP-double tests and one native cold/exclusive load/release observation per provider. | Shared or concurrent ownership and the full attached/delegated-mode contract; inventory snapshots alone are insufficient. |
| A14 / A15 / A16 / A18 | Concurrent starts and streams, fixture switching and recovery, and controlled failures that block native-backed replacement. | Authoritative cross-provider admission and automatic reconciliation remain later implementation work. |
| A21 / A23 | Candidate permission checks, pinned release provenance, and active engine/runner identities for the native observations. | The owner accepted the bounded scope. The production permission matrix and complete artifact provenance remain open. |

No global acceptance check or C1/C2 tuple is marked passed by these partial contributions. Final quality, memory, long-context, performance and native Mac qualification remain open.

## Validation limits

The expanded Linux harness revision passed 34 deterministic tests, six native public-CLI acceptance checks, Python syntax checks, the available Ruff formatter/default lint rules and 15 native weightless observations. New behavior was added in observed RED/GREEN slices through the owner-approved qualification CLI, fixture HTTP and provider REST seams; the receipt records those development failures separately from passing final observations. The source hashes identify the final revision, not a native provider or Mac certification. There is no existing CI workflow; these qualification commands remain explicit opt-ins rather than automatic provider starts.

An additional Ruff security scan reported six `S603`, one `S310`, one `S104` and one `S105` review point. Subprocesses use argument arrays with the approved installed launcher or fixed first-party Python entry points; launcher children retain restricted environments. The URL opener permits only explicit loopback HTTP/HTTPS origins, disables proxies and rejects redirects. `S104` is the negative wildcard-environment test, not a wildcard bind; `S105` is a dummy test credential. These findings were reviewed, not suppressed or described as a clean security scan. Pyright, Bandit and jscpd were unavailable and were not installed. No complete security/dependency audit is claimed.

## Sources

- [llamactl custom backends](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/custom-backends.md), [configuration](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/configuration.md), [authentication](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/authentication.md), [startup restoration](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/manager/manager.go), [LRU implementation](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/manager/lifecycle.go), [process-group signals](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/instance/process_group_unix.go).
- [LM Studio model inventory](https://lmstudio.ai/docs/developer/rest/list), [load](https://lmstudio.ai/docs/developer/rest/load), [unload](https://lmstudio.ai/docs/developer/rest/unload).
- [Ollama running models](https://docs.ollama.com/api/ps), [generation/retention API](https://docs.ollama.com/api/generate), [preload/unload FAQ](https://docs.ollama.com/faq#how-do-i-keep-a-model-loaded-in-memory-or-make-it-unload-immediately).
