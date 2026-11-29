# Prepare the local LLM test environment

This adds an **optional test shell and a package-version report** for [#17](https://github.com/dragoscirjan/nixos-config/issues/17). It does not start an AI service, download models or change a machine's configuration.

The owner approved #17 work after merging [PR #32](https://github.com/dragoscirjan/nixos-config/pull/32); #16 is complete. The owner also approved a checksum-pinned upstream `llamactl` binary package for this shell. **That approval did not include downloading/building the tools, entering the shell, running models or activating services.** Those steps need separate permission.

## What is provided

- `devShells.x86_64-linux.local-llm-qualification` for Linux-side tooling and fixtures.
- `devShells.aarch64-darwin.local-llm-qualification` for later native Apple Silicon qualification.
- `packages.<system>.llamactl-qualification`, the pinned launcher candidate.
- `lib.localLlmQualification.<system>.inventory`, a machine-readable dependency report.
- `lib.localLlmQualification.<system>.tests` and `checks.<system>.local-llm-qualification`, evaluation-time contract checks.

`<system>` means `x86_64-linux` or `aarch64-darwin`. There is no default development shell and no host imports this environment. `llamactl` remains a candidate until the T03 decision in #18. This shell is not the future common API or controller.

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

   Each successful result contains `passed: true`, its system, 17 case names and three `rejectedCases`. The negative fixtures must reject a start hook, a model-store override and a changed launcher hash; their command strings are never executed. These are Nix evaluation tests, not native binary, API or model tests. A failed assertion names its case; inspect it without changing pins or bypassing a check.

3. Check the flake without building or changing the lock:

   ```bash
   nix flake check --no-build --no-write-lock-file
   ```

   Nix reports which systems it checked or omitted. This command does not prove that Darwin binaries run or every custom host output works.

## Enter only after acquisition/build approval

Entering the shell can fetch upstream binaries and fetch/build their dependency closures. It is not just an environment-variable change. Do not do this under the current no-install/no-execution scope.

After separate approval, on either supported system:

```bash
nix develop --no-write-lock-file .#local-llm-qualification
```

The shell provides `llamactl`, the existing llama.cpp/Ollama packages, curl, jq, Git and Python. The Mac shell also supplies the locked MLX/MLX-LM/MLX-VLM Python dependencies, but their MLX build is **CPU-only: Metal is disabled**. This shell cannot qualify the MLX Metal backend. The Linux shell does not add the MLX stack or claim to test Apple GPU execution.

Inspect the shell without starting a provider:

```bash
printf '%s\n' "$LOCAL_LLM_QUALIFICATION"
jq . "$LOCAL_LLM_QUALIFICATION_INVENTORY"
command -v llamactl ollama python3 curl jq
```

The first command prints `1`; the second reads the same dependency report from the Nix store. The last command should find the declared tools once their packages have been built. This walkthrough has **not** been run inside the shell.

There is no shell hook that starts a daemon, loads a model, creates model directories or installs a GUI application. The shell does not override `OLLAMA_MODELS` or `LLAMA_CACHE`. It inherits the user's existing environment and is **not a sandbox**: manually running a tool can use its existing configuration, network and files. Do not start `llamactl`, Ollama, a model server or an attached-provider test until the T03 execution scope and safe configuration are approved. Do not use `pip install`, `brew install` or a vendor installer as an undocumented shortcut.

Use `exit` to leave the shell. This does not stop or clean up independently started applications; ownership/release behavior is a later qualification requirement.

## Dependency inventory at the current lock

Inspected on 29 November 2026. The root nixpkgs input resolves to lock node `nixpkgs_5`, revision `d407951447dcd00442e97087bf374aad70c04cea`. The JSON report is the authority for versions selected by this checkout; future approved lock changes require a new report and qualification review.

| Dependency | Locked version | Disposition |
|---|---|---|
| llama.cpp | 9842 | Reuse the basic AI template's package; included in both shells. |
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

[`packages/llamactl/default.nix`](../packages/llamactl/default.nix) pins those hashes. The package preserves the reviewed upstream [MIT license](../packages/llamactl/LICENSE) and marks its binary provenance. It installs only the supplied binary and license; Linux fixup uses `autoPatchelfHook`. The upstream release workflow compiles with CGO and archives a top-level `llamactl` file. Archive contents, dynamic-library fixup, macOS compatibility/signing and execution remain untested until separately approved acquisition/build/native checks.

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

Only new opt-in flake outputs are added. Existing AI package declarations are read as package data with `isHomeManager = true`; their services, session variables and directory-creation activation are not imported. The existing NixOS Ollama service, Darwin/Homebrew ownership, host arguments and host opt-ins are unchanged.

The shared templates and their [eight existing consumers](specification.md#8-nix-host-consumers-and-storage-ownership) are unchanged. Both Macs, `tw-nixos` and the standalone Linux consumers keep their existing configuration. Nothing is globally added to `mac-m5` or `mac-m1`.

Existing Ollama stores (`/var/lib/ollama/models` for the NixOS service and `$HOME/.ollama/models` for Home Manager) and `$HOME/Models/gguf` remain separate and untouched. No weight/cache conversion, relocation, directory creation, credential provisioning or remote-access change is part of this task.

## Evidence for A23 and A24

- **A23:** package data is reused from the existing templates; the JSON report records the locked versions, approved launcher artifact and external gaps. Proprietary apps and model weights are not silently acquired.
- **A24:** the environment has no host/service imports, model-store overrides or automatic start hook. Seventeen evaluation assertions and three unsafe-fixture rejection checks pass for each supported system. No native Mac execution is claimed.
- **Passed on 29 November 2026:** `nixpkgs-fmt` and Statix for all five Nix files; 17 positive and three negative evaluation checks per system; full inventory serialization; the no-build/no-write-lock flake check; explicit shell/package/check derivation evaluation for both systems; Bash syntax and ShellCheck for both embedded build phases; 24 relative documentation links, version/pin consistency and whitespace checks.
- **Provenance check:** both declared archive hashes match the published GitHub release digests and their SRI conversions. Neither launcher archive nor packaged output is realized in the local store. The lock and all existing host/template files are unchanged. The reviewed Metal-disabled MLX build flag is recorded rather than overridden.
- **Not run:** actual builds, shell entry, native Mac checks and model/API tests, because acquisition/execution is not authorized. The default flake check omits Darwin, so its Nix definitions were evaluated explicitly instead; that is not native validation. `shfmt` and `jscpd` are unavailable and were not installed. No documentation build or Nix dependency-audit command is configured; no complete security/dependency audit is claimed.

No dependency or binary was installed, no test environment entered, no model downloaded/run and no configuration applied during this task. #18 still needs separate approval for its actual acquisition and native tests.
