# Qualify the launcher and lifecycle boundary

**Status: #18 implementation in progress; framework decision D07 and final Mac M5 qualification remain pending.** The owner combined [#17](https://github.com/dragoscirjan/nixos-config/issues/17) and [#18](https://github.com/dragoscirjan/nixos-config/issues/18) in the existing branch and [PR #33](https://github.com/dragoscirjan/nixos-config/pull/33). This does not authorize merging the PR, installing more providers or downloading more models.

The implementation adds an isolated, weightless native `llamactl` probe and fixture regression tests. It does not implement the production controller or certify an adapter/model tuple. The separate [Linux Gemma smoke](qualification.md#observed-linux-functional-smoke-test) confirms one short direct-server reply; it is not a launcher-managed model test.

## Run the deterministic fixture tests

From the repository root, use the already available qualification Python:

```bash
python3 -B -m unittest discover -s local-llm/tests -p 'test_lifecycle.py'
```

Expected result: 16 passing tests. These tests check readiness, explicit unsupported errors, bounded/malformed input, cleanup-capability protection, state-path containment, API response formats, secret redaction, environment isolation and retention of recovery records when release is uncertain. They use tiny loopback servers but do not start `llamactl`, touch user providers or load weights. `-B` avoids writing bytecode into the checkout.

## Run the native launcher probe

**This starts processes.** Obtain execution approval first. The pinned launcher must already be installed; this command only evaluates its existing path and never builds or installs it. Configuration isolation is not an OS security sandbox, and a version string is not proof of trust. Use the approved Nix output, not an unfamiliar executable. In the inspected release, only `--version` has an early-exit path; do not assume `--help` is a safe inspection flag.

On the provisioned Linux machine, run from the repository root:

```bash
launcher="$(nix eval --raw --no-write-lock-file .#packages.x86_64-linux.llamactl-qualification.outPath)/bin/llamactl"
python3 -B local-llm/tests/lifecycle_probe.py --llamactl "$launcher"
```

The probe checks the exact `v0.23.1` release string. It then creates a private temporary home, empty `.env`, configuration, database, logs and fixture state. The child receives a restricted environment, not the user's credentials or `LLAMACTL_*` overrides. The controller and fixtures bind only loopback; management/inference credentials are generated for that run. Reserved controller/backend/sentinel port ranges do not overlap. The probe never requests model downloads or starts a real inference engine.

Expected final status is `probe-passed-framework-decision-pending`, nine successful observations, three verified limitations and an empty `cleanupErrors` list. This is a successful qualification probe, not a framework go/no-go approval. No secret values or prompts beyond the synthetic fixture text belong in its report.

The probe closes streams, stops its own launcher and releases its owned fixture processes. A deliberately unregistered sentinel must survive launcher switching, crash and shutdown; the harness stops that sentinel only at final cleanup. Crash-orphan cleanup verifies each fixture's identity and private cleanup capability, never a process-name search or an unverified stale PID. Successful cleanup removes the private directory. If release is uncertain, the probe fails and retains the private recovery directory; do not publish its configuration or delete its ownership records merely to obtain a clean result.

Native Mac execution remains pending. The corresponding installed package path uses `aarch64-darwin`, but Linux results and Darwin Nix evaluation do not establish that the Mac binary or providers work.

## Observed Linux results

The [evidence record](evidence/linux-launcher-lifecycle.json) identifies the approved release archive, inspected source revision and exact SHA-256 of the three harness files used for the final run. The upstream binary reports `unknown` for its commit/build metadata; that limitation is preserved rather than replaced by the inspected source commit.

| Observation | Result and boundary |
|---|---|
| Custom backend startup | Native launcher starts the first-party Python fixture on an assigned port. The fixture is not an LLM. |
| Readiness | A listening backend returns 503 until the test releases its readiness gate. Inference waits; process existence alone is insufficient. |
| Routing | One `/v1/chat/completions` endpoint selects the registered fixture model. Unsupported `/v1/messages` is returned as 501, not translated. |
| Permissions | Missing/invalid credentials and inference keys cannot administer instances. Running-only keys do not launch a stopped instance. A no-evict key cannot start another instance at capacity. |
| Automatic switching | A permitted on-demand request stops the prior owned fixture before the next reply. No real provider weight-release claim follows. |
| Cancellation | Closing two streaming clients causes both fixture producers to stop. Native GPU-generation cancellation remains untested. |
| Shutdown | Graceful launcher shutdown stops its managed fixture and leaves the unregistered sentinel alive. |
| Recovery | Configuration persists after restart, but the harness first releases the observed crash orphan. This is not automatic safe reconciliation. |

### Verified gaps: inputs to the admission implementation

1. **Manual starts bypass `max_running_instances: 1`.** The probe observes two weightless instances running after an administrative start. The documented limit is not an authoritative platform memory policy.
2. **Instance limits do not serialize generations.** Two streams reach the same fixture concurrently. The one-active-generation rule needs an additional admission boundary; do not rely on every provider having the same slot behavior.
3. **Launcher death can orphan a backend.** A killed launcher leaves a fixture reachable. Configuration persistence alone is not proof of allocation release or safe re-adoption.

The probe also confirmed a source-defined configuration detail: `idle_timeout <= 0` excludes an instance from LRU eviction. The fixture uses one minute to remain evictable; this is not a proposed production idle-timeout policy.

For [#20](https://github.com/dragoscirjan/nixos-config/issues/20), use one authoritative admission/ownership mechanism around every platform start, switch and generation path. Keep raw management authority private, prevent inference clients from bypassing that mechanism, and confirm actual provider release before freeing a reservation. Unknown state stays blocked. Preserve attached applications and unrelated allocations. This is the existing specification requirement, not a reason to stack another proxy framework by default.

## Provider integration contract: documented, not live-qualified

The following native API facts were reviewed on 29 November 2026. The public pages are moving documentation, not installed-release certification. No live LM Studio/llmster or Ollama model lifecycle test was performed by this probe.

| Provider | Required boundary |
|---|---|
| Direct managed server | Own only the launched process/group and recorded allocation. Verify model readiness separately from HTTP liveness. Propagate cancellation; confirm owned process/release before admitting replacement work. The native launcher fixture covers part of this contract, not every real engine. |
| LM Studio/llmster | Inspect `GET /api/v1/models` and its `loaded_instances`; load through `POST /api/v1/models/load`, request `echo_load_config` and retain the returned `instance_id`; unload through `POST /api/v1/models/unload` using that handle. Verify the selected app, embedded engine, actual configuration and disappearance of only the delegated instance. HTTP health or a successful POST is not enough. |
| Ollama | Inspect `GET /api/ps`, including model/digest, retention and memory fields. An empty generation request can preload; `keep_alive` controls retention and `keep_alive: 0` requests unload. Reinspect the running inventory rather than treating an unload response as proof of release. Preserve the daemon and all unrelated/pre-existing models. |

**Attached ownership is not inferred from a model name.** A pre-existing ID/digest is not a new allocation owned by this platform. A before/after snapshot also does not rule out another actor racing a load. Native tests must establish unambiguous delegated ownership and release authority; otherwise reject managed-model-in-attached-provider mode and allow only the separately qualified attached-inference scope. Stopping a wrapper must not stop a shared daemon or silently leave owned weights resident.

The adapters must not download/pull a missing model, change quantization/context/expert settings or select another provider to hide failure. Source-level protocol support is not translation or real-provider capability evidence. Native local-only configuration, model identity, cancellation and resource accounting still need their exact provider tests.

## D07 architecture recommendation, pending owner decision

Continue evaluating the existing `llamactl` custom-backend/process-routing boundary. Do not build a replacement numerical engine or stack llamactl, llama-swap and LiteLLM without a demonstrated requirement.

The Linux proof supports that candidate's basic managed-process and routing feasibility. It also demonstrates why a small explicit adapter boundary and authoritative admission/reconciliation remain necessary. **No final framework is selected by this PR evidence.** D07 needs owner review of the remaining real-provider and Mac findings; the production CLI/profile implementation must not claim those capabilities early.

| Check contribution | Evidence now | Still required |
|---|---|---|
| A03 / A06 | Custom fixture boundary, unsupported pass-through, downstream disconnect. | Real adapter protocols, features and numerical cancellation. |
| A10 | Owned fixture lifecycle plus unrelated sentinel preservation. | Exact real-provider/allocation release and worker ownership. |
| A11 / A12 | Documented provider API and ownership constraints. | Native attached/delegated-model proofs; not certified by mocks or snapshots. |
| A14 / A15 / A16 / A18 | Manual bypass, concurrent streams, normal switch, orphan and persistence observations. | Authoritative cross-provider admission, busy/failed release and automatic safe reconciliation. |
| A21 / A23 | Native candidate permission checks, pinned release provenance and runtime metadata limitation. | Complete protected-operation matrix, installed Mac/provider inventories and owner D07 decision. |

No global acceptance check or C1/C2 tuple is marked passed by these partial contributions. Final quality, memory, long-context, performance and native Mac qualification remain open.

## Validation limits

The final Linux harness revision passed 16 deterministic tests, Python syntax checks, the available Ruff formatter/default lint rules and the nine native fixture observations. The source hashes in the evidence record identify that revision. There is no existing CI workflow; these qualification commands remain explicit opt-ins rather than automatic provider starts.

An additional Ruff security-rule scan reported three `S603` subprocess review points and one `S104` match. The subprocesses execute only the explicitly supplied, already installed launcher and the fixed first-party Python fixture, with argument arrays and a restricted child environment. The `S104` match is the negative test that injects a wildcard-host environment override and verifies its removal; it does not bind that address. These findings were reviewed, not suppressed or described as a clean security scan. Pyright, Bandit and jscpd were unavailable and were not installed. No complete security/dependency audit is claimed.

## Sources

- [llamactl custom backends](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/custom-backends.md), [configuration](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/configuration.md), [authentication](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/docs/authentication.md), [LRU implementation](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/manager/lifecycle.go), [process-group signals](https://github.com/lordmathis/llamactl/blob/aaacae15c42bd6a07534ac9950983e8e128e47c0/pkg/instance/process_group_unix.go).
- [LM Studio model inventory](https://lmstudio.ai/docs/developer/rest/list), [load](https://lmstudio.ai/docs/developer/rest/load), [unload](https://lmstudio.ai/docs/developer/rest/unload).
- [Ollama running models](https://docs.ollama.com/api/ps), [generation/retention API](https://docs.ollama.com/api/generate), [preload/unload FAQ](https://docs.ollama.com/faq#how-do-i-keep-a-model-loaded-in-memory-or-make-it-unload-immediately).
