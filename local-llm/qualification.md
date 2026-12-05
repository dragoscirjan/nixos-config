# Prepare the local LLM test environment

The shell and reports below are optional development resources, not release gates for the [current server](server-scope.md).

This adds an **optional test shell and a package-version report** for [#17](https://github.com/dragoscirjan/nixos-config/issues/17). It does not start an AI service, download models or change a machine's configuration.

The owner approved #17 work after merging [PR #32](https://github.com/dragoscirjan/nixos-config/pull/32); #16 is complete. The owner also approved the pinned `llamactl` package and requested Linux AMD GPU configuration for Gemma 4 26B-A4B and Qwen3-Coder-30B-A3B. The owner provisioned the tools, then separately authorized Gemma acquisition and a bounded Linux functional test. That test passed; its evidence is below. **The agent did not install/build tools, enter the development shell or apply system configurations. The Mac M5 remains the final qualification target.**

## What is provided

- `devShells.x86_64-linux.local-llm-qualification` with Vulkan-enabled llama.cpp for the existing Linux AMD graphics runtime.
- `devShells.aarch64-darwin.local-llm-qualification` for later native Apple Silicon qualification.
- `packages.<system>.llamactl-qualification`, the pinned launcher candidate.
- `lib.localLlmQualification.<system>.inventory`, a machine-readable dependency report.
- `lib.localLlmQualification.<system>.tests` and `checks.<system>.local-llm-qualification`, evaluation-time contract checks.

`<system>` means `x86_64-linux` or `aarch64-darwin`. There is no default development shell and no host imports this environment. `llamactl` remains a candidate until the T03 decision in #18. The owner combined #17 and #18 in this branch/PR; continue with the [lifecycle qualification guide](lifecycle.md). This shell is not the future common API or controller.

## Inspect without installing or starting tools

Run commands from the repository root with Nix and flakes available. Use this checkout and its existing `flake.lock`; do not update inputs to change the result.

1. Read the Mac dependency report:

   ```bash
   nix eval --json --no-write-lock-file .#lib.localLlmQualification.aarch64-darwin.inventory
   ```

   The JSON identifies versions available from the lock, what the shell includes, and external prerequisites. It is **not an inventory of what is installed on the owner's Mac**. It contains no private endpoints, credentials or model paths.

2. Check the environment contract for both systems:

   ```bash
   nix eval --json --no-write-lock-file .#lib.localLlmQualification.x86_64-linux.tests
   nix eval --json --no-write-lock-file .#lib.localLlmQualification.aarch64-darwin.tests
   ```

   Each successful result contains `passed: true`, its system, 20 case names and `rejectedCases` (four on Linux, three on Mac). The fixtures reject a start hook, a model-store override and a changed launcher hash; Linux also rejects a CPU-only llama.cpp build. Fixture commands are never executed. These are Nix evaluation tests, not native binary, API or model tests. A failed assertion names its case; inspect it without changing pins or bypassing a check.

3. Check the flake without building or changing the lock:

   ```bash
   nix flake check --no-build --no-write-lock-file
   ```

   Nix reports which systems it checked or omitted. This command does not prove that Darwin binaries run or every custom host output works.

## Owner installation on the Linux AMD machine

Entering the shell fetches or builds its tools and dependencies; the Vulkan variant may need compilation. The owner requested this configuration and will run installation. No GPU driver reinstall or NixOS rebuild is needed: the change applies only inside the optional shell and uses the existing Radeon Vulkan driver.

From the repository root, with this PR's latest revision checked out, run:

```bash
nix develop --no-write-lock-file .#local-llm-qualification
```

The shell provides `llamactl`, a Vulkan-enabled variant of the existing locked llama.cpp package, the existing Ollama package, curl, jq, Git and Python. No services or models start automatically. The inventory's `llamaCpp` section records the actual build flags; enabling the build flag is not proof of native GPU execution. The Mac shell also supplies the locked MLX/MLX-LM/MLX-VLM Python dependencies, but their MLX build is **CPU-only: Metal is disabled**. This shell cannot qualify the MLX Metal backend. The Linux shell does not add the MLX stack or claim to test Apple GPU execution.

Inspect the shell without starting a provider:

```bash
printf '%s\n' "$LOCAL_LLM_QUALIFICATION"
jq . "$LOCAL_LLM_QUALIFICATION_INVENTORY"
command -v llamactl ollama python3 curl jq
```

The first command prints `1`; the second reads the same dependency report from the Nix store. The last command should find the declared tools once their packages have been built. This walkthrough has **not** been run inside the shell by the agent.

Then perform the first owner-run GPU check, without loading a model or starting a server:

```bash
llama-server --list-devices
```

Inspect that output before starting inference. On the tested Linux machine, the discrete RX 7900 XT appears as `Vulkan0` with 20,464 MiB usable VRAM. `Vulkan1` is integrated graphics; its reported shared-memory budget is not additional dedicated VRAM. On another machine, select the discrete device by its reported name, not an assumed index. Device discovery alone does not prove that a model fits.

There is no shell hook that starts a daemon, loads a model, creates model directories or installs a GUI application. The shell does not override `OLLAMA_MODELS` or `LLAMA_CACHE`. It inherits the user's existing environment and is **not a sandbox**: manually running a tool can use its existing configuration, network and files. Apart from the separately authorized Linux smoke test recorded below, starting providers or lifecycle tests still requires an approved execution scope and safe configuration. The smoke test is not blanket permission for additional models, downloads or provider starts. Do not use `pip install`, `brew install` or a vendor installer as an undocumented shortcut.

Use `exit` to leave the shell. This does not stop or clean up independently started applications; ownership/release behavior is a later qualification requirement.

## Selected Linux GPU model inputs

[`linux-gpu-models.nix`](linux-gpu-models.nix) records the two explicitly selected text/coding candidates, including exact converter repository revisions, filenames, SHA-256 and sizes. They appear in the Linux report's `linuxGpuModels` field; the Mac report does not add these models.

| Candidate | Quantization | Weight-file size |
|---|---|---:|
| Gemma 4 26B-A4B | UD-Q4_K_M | 15.78 GiB |
| Qwen3-Coder-30B-A3B-Instruct | Q4_K_S | 16.26 GiB |

Qwen uses Q4_K_S rather than the larger Q4_K_M to leave more GPU-memory headroom. These are file sizes, not total VRAM requirements. Initial manual-test settings are 4,096 context tokens, at most 512 output tokens per client request, one server slot, GPU-layer offload requested, and loopback port 8080. They are test inputs, not a fit/performance guarantee or implemented controller profiles. Run one model at a time and inspect available memory before loading; do not stop unrelated resources to make room.

Model files are **not** downloaded by Nix or shell startup. The two declared files total about 34.4 GB of disk space plus tool/cache space. Only Gemma was acquired by this workflow, after separate approval; Qwen was not downloaded. Keep them in the existing user-owned GGUF store, verify their declared hashes before use, and do not acquire extra vision projectors for these text-only tests. The GPU device must be selected after the owner-run probe above; no machine-specific device index is hardcoded.

Gemma 4 E4B is excluded. These optional Linux checks do not replace the agreed Mac model families; Qwen3-Coder-30B-A3B is a different model from Qwen3-Coder-Next. There is no automatic fallback or shared-memory/multi-host scheduling.

## Observed Linux functional smoke test

On 29 November 2026, the owner authorized a short Linux check to confirm that the installed runtime could load the selected Gemma file and answer a local request. This is preliminary evidence, not final Mac M5 qualification or completion of the common CLI/API.

The [structured evidence record](evidence/linux-gemma4-smoke.json) identifies the artifact, runtime, settings and observed result:

- llama.cpp `9842` (`6f4f53f`), using the already installed Vulkan-enabled Nix output; no package was built or installed by the agent.
- The pinned Gemma 4 26B-A4B UD-Q4_K_M file passed exact byte-size and SHA-256 verification before execution. No alternate model or quantization was substituted.
- `Vulkan0` was selected explicitly. All GPU layers were requested and automatic fitting was disabled. The captured log did not include a per-layer placement count, so this does not independently certify every tensor's placement.
- The temporary test used 512 context tokens, batch/microbatch 32, one slot, FP16 K/V cache and at most 16 output tokens. These are smoke-test overrides, not changes to the declared 4,096-token/512-output defaults.
- An authenticated loopback-only endpoint used an ephemeral port and credential. `/health` became ready; `/v1/models` identified the test alias; one `/v1/chat/completions` request returned `READY` with 20 prompt tokens and two completion tokens.
- Readiness took 48.60 seconds; the whole run took 49.06 seconds. These cold, single-run timings are not a throughput benchmark.
- Sampled free VRAM never fell below 0.94 GiB, and sampled available host RAM never fell below 28.41 GiB. No resource/time guard fired. These are system-wide samples, not exact model peak-memory measurements.
- The owned server exited, its temporary credential was removed, and device discovery after shutdown reported 17,310 MiB free on `Vulkan0`. No unrelated process was stopped, shared store relocated or persistent service activated.

The runtime warned about the deprecated `enable_thinking` template argument and corrected several control-token classifications/EOG metadata while loading this artifact. The simple reply passed, but tool calls, stopping behavior beyond this fixture and tokenizer quality remain unqualified. New test commands should use the runtime's preferred `--reasoning off` control rather than copying the deprecated argument.

The previous 3 GiB headroom allowance was a conservative planning estimate, not a reservation or measured Gemma requirement. The owner subsequently approved this bounded, short-context functional attempt. It does not establish that a 4K or 256K context will fit. Long-context, performance, cancellation, routing, ownership/admission and native Mac tests remain open; no framework or model/provider tuple is certified by this result.

## Dependency inventory at the current lock

Inspected on 29 November 2026. The root nixpkgs input resolves to lock node `nixpkgs_5`, revision `d407951447dcd00442e97087bf374aad70c04cea`. The JSON report is the authority for versions selected by this checkout; future approved lock changes require a new report and qualification review.

| Dependency | Locked version | Disposition |
|---|---|---|
| llama.cpp | 9842 | Reuse the locked basic-template definition; Linux enables Vulkan in an optional variant, while Mac retains its existing Metal build. |
| Ollama | 0.31.1 | Reuse the basic AI template's package; included, but no daemon is started. |
| koboldcpp | 1.110 | Existing basic-template package; inventoried but not needed in this shell. |
| whisper-cpp | 1.8.7 | Existing basic-template package; inventoried but not needed in this shell. |
| LM Studio | 0.4.18-1 | Existing extended-template package, marked unfree; inventoried but excluded from this shell. Its selected embedded engines still need inspection. |
| MLX | 0.31.2 | Included only in the Mac environment; the locked derivation sets `MLX_BUILD_METAL` to `false`, so this package cannot qualify Metal execution. |
| MLX-LM | 0.31.3 | Locked Python package, included only in the Mac environment. |
| MLX-VLM | 0.4.4 | Locked Python package, included only in the Mac environment; not the newer source snapshot in the model research. |
| llamactl | 0.23.1 | Not in this nixpkgs pin; the owner approved the package described below. |

The utility versions come from the same lock and are emitted in `inventory.tools`. No controller language/framework is selected by providing Python as a qualification utility.

**Availability is not compatibility or GPU support.** The locked [MLX derivation](https://github.com/NixOS/nixpkgs/blob/d407951447dcd00442e97087bf374aad70c04cea/pkgs/development/python-modules/mlx/default.nix) explicitly sets `MLX_BUILD_METAL` to `false`; its source explains that Metal compilation requires separately reviewed native tooling. The JSON report records the actual flag in `mlxAcceleration.buildFlag` and `metalBuild: disabled`. Metal-enabled MLX qualification requires separately reviewed packaging or an approved external runtime, not just native execution of this shell. The locked MLX-VLM version also does not establish the newer GLM/Ripple/DFlash2 support discussed in the research. #18 must inspect release/API behavior; later model tasks must qualify exact runtime/model pairs. Do not update the lock or install a newer runtime merely to replace an honest gap with a passing result.

### Approved launcher package

Upstream release [v0.23.1](https://github.com/lordmathis/llamactl/releases/tag/v0.23.1) points to source commit `aaacae15c42bd6a07534ac9950983e8e128e47c0`. Release metadata was inspected without downloading either binary archive.

| System | Archive | Published SHA-256 |
|---|---|---|
| `x86_64-linux` | `llamactl-v0.23.1-linux-amd64.tar.gz` | `3a26bf7f27b6da4ba7bbbe9b82e32c0c69c524137f441cb420fce86c916d964d` |
| `aarch64-darwin` | `llamactl-v0.23.1-macos-arm64.tar.gz` | `0c55fd04ba2eb077b509b27c56dda417bfab0e6766e8b6811c18a3a963eb8bbb` |

[`packages/llamactl/default.nix`](../packages/llamactl/default.nix) pins those hashes. The package preserves the reviewed upstream [MIT license](../packages/llamactl/LICENSE) and marks its binary provenance. It installs only the supplied binary and license; Linux fixup uses `autoPatchelfHook`. The upstream release workflow compiles with CGO and archives a top-level `llamactl` file. The original configuration-only phase did not certify archive layout or linking. The owner-provisioned Linux binary was subsequently exercised by the approved [weightless launcher probe](lifecycle.md); this is bounded Linux runtime evidence, not native macOS compatibility/signing certification.

This is repeatable packaging of a fixed **upstream-built binary**, not a reproduced source build or proof of supply-chain security. Nix will verify the downloaded bytes against the pin when acquisition is approved. Do not replace a hash to accept changed upstream bytes without review.

### External or later prerequisites

- **Metal-enabled MLX:** the locked package disables Metal. A separately reviewed package or approved external runtime is required before MLX GPU qualification. Do not bypass sandboxing, use Xcode from the host or change the lock without explicit approval.
- **LM Studio/llmster:** separately inventory the installed app, chosen GGUF/MLX engine and any headless runtime. `llmster` is not in the current package set. No proprietary application is installed here.
- **oMLX:** not in the current package set. A separately approved package or exact external-runtime record is needed before its native tests. Research source references are not an installation record.
- **Attached HTTP provider:** identify the actual provider/engine/model, ownership and credential references before attachment; do not record secret values or private endpoints publicly.
- **Model/draft weights:** none are provided. Select revisions, licenses, storage budget and safe test limits before asking for acquisition/live-run approval.
- **Controller/adapters:** not implemented by #17. The environment lets #18 investigate the candidate without committing the project to it.

These prerequisites are explicit gaps, not evidence that every named integration is ready to run.

## Host and storage impact

Only opt-in flake outputs change. Existing AI package declarations are read as package data with `isHomeManager = true`; Linux overrides only llama.cpp's `vulkanSupport` in this shell. Shared declarations, services, session variables and directory-creation activation are not modified or imported. The existing NixOS Ollama service, Darwin/Homebrew ownership, host arguments and host opt-ins are unchanged.

The shared templates and their [eight existing consumers](specification.md#8-nix-host-consumers-and-storage-ownership) are unchanged. Both Macs, `tw-nixos` and the standalone Linux consumers keep their existing configuration. Nothing is globally added to `mac-m5` or `mac-m1`.

Existing Ollama stores (`/var/lib/ollama/models` for the NixOS service and `$HOME/.ollama/models` for Home Manager) remain separate from `$HOME/Models/gguf`. The environment does not create directories, convert weights or relocate caches. In the separately approved Linux follow-up, the owner created the writable GGUF directory and the agent acquired only the pinned Gemma file there. Test logs/cache and an ephemeral credential used a private temporary directory; no permanent credential or remote-access change was made.

## Evidence for A23 and A24

- **A23:** package data is reused from the existing templates; the JSON report records the locked versions, approved launcher artifact and external gaps. Proprietary apps and model weights are not silently acquired.
- **A24:** the environment has no host/service imports, model-store overrides or automatic start hook. Twenty evaluation assertions pass for each supported system, with four rejection checks on Linux and three on Mac. These are evaluation results; see the separate [owner-run Mac results](evidence/mac-m5-launcher-and-provider.md) for native observations.
- **Initial implementation checks, 29 November 2026:** `nixpkgs-fmt` and Statix for all six Nix files; 20 positive evaluation checks per system plus four Linux/three Mac rejection checks; full inventory serialization; the no-build/no-write-lock flake check; explicit shell/package/check derivation evaluation for both systems; Bash syntax and ShellCheck for both embedded build phases; 25 relative documentation links, version/pin consistency and whitespace checks.
- **Provenance check:** both declared archive hashes match the published GitHub release digests and their SRI conversions. The initial configuration-only checks did not acquire the launcher archives or realize its package; they were not native launcher tests. The owner later provisioned the tools. The initial Linux model check covered the installed llama.cpp runtime and the Gemma smoke fixture above. The later owner-approved [native launcher fixture probe](lifecycle.md#observed-linux-results) also exercised llamactl v0.23.1 without model weights; it does not qualify native provider or Mac behavior. The lock and all existing host/template files are unchanged. The reviewed Metal-disabled MLX build flag is recorded rather than overridden.
- **Not run by the agent:** dependency builds, development-shell entry, native LM Studio/Ollama model lifecycle checks, native Mac execution and real-model tests beyond the Gemma smoke fixture. The executed weightless Linux launcher/API checks are recorded separately in the lifecycle guide. The default flake check omits Darwin, so its Nix definitions were evaluated explicitly instead; that is not native validation. `shfmt` and `jscpd` were unavailable and were not installed. No documentation build or Nix dependency-audit command is configured; no complete security/dependency audit is claimed.

The Linux qualification did not apply system configuration or activate a persistent service. The separately approved Linux follow-up covers Gemma acquisition, its temporary model server and the weightless native launcher fixtures. The owner explicitly combined [#18](https://github.com/dragoscirjan/nixos-config/issues/18) with #17 in the same branch and PR #33. See the [Mac provider procedure](provider-qualification.md), [owner-run Mac results](evidence/mac-m5-launcher-and-provider.md) and [conditional D07 decision](adr-0001-launcher-boundary.md) for the follow-up. PR merge still requires owner action.
