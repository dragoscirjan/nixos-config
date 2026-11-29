# Check and test without applying configuration

Use `mise` as the repository task runner and `uv` for a locked Python development environment. Nix remains responsible for system tools and model-serving runtimes. This workflow does not run setup/rebuild/cleanup scripts, launch VMs or start native model providers.

## Prerequisites

From the repository root, use owner-provisioned Nix tools on `PATH`: `mise`, `uv`, CPython 3.13, Node, Bash 4+ and Nix with flakes enabled. The checked Linux versions were mise 2026.7.0 and uv 0.11.25; this is not native Mac qualification. Tool presence/version checks do not establish binary provenance.

Mise is already declared in [`modules/common/common.nix`](modules/common/common.nix); uv is in [`modules/templates/app/languages.nix`](modules/templates/app/languages.nix). Host opt-ins still determine what is installed. Do not enter a fetching/building environment or run an installer merely to inspect this project.

There is no project `mise.lock`: mise does not own a second Python/Node installation here. `flake.lock` owns Nix input revisions. `pyproject.toml` declares development-only Ruff, Bandit, Pyright and pip-audit; `uv.lock` fixes their resolved dependencies and artifact hashes. The root project is not an installable Python application. npm/Husky and model packages are unchanged.

## Prepare the development environment explicitly

1. Read [CONTRIBUTING.md](CONTRIBUTING.md) and [VALIDATION.md](VALIDATION.md). Review `mise.toml` before allowing its tasks to execute.
2. Ensure your global/ancestor mise configuration is also reviewed and trusted. Then trust this project file explicitly:

   ```bash
   mise trust ./mise.toml
   ```

   This changes your local mise trust state. The repository does not automatically trust other configuration. If mise reports an untrusted global/ancestor file, stop and review that file separately; do not blindly trust it to silence the error.
3. With approved developer dependency installation, run:

   ```bash
   mise run deps:sync
   ```

   This creates/updates `.venv` and the uv package cache from the existing lock. It can download development wheels. It does not install the root project, build source distributions, download Python/Node, fetch model weights or update a lock. A missing compatible system interpreter is an error, not an automatic download.

The environment directory is ignored by Git. Do not activate it globally or replace the Nix model-serving environment with it. An explicit `UV_PROJECT_ENVIRONMENT`/`UV_CACHE_DIR` can select development storage; unset them for the normal `.venv` route.

## Run checks and tests

```bash
mise run validate
```

The command runs these steps in sequence and propagates failure:

- `mise run check`: check the locked environment, Ruff formatting/default lint for first-party Python, and Bash script syntax. Shell scripts are parsed, not executed.
- `mise run test`: run the existing VM unit tests, local-LLM loopback contract tests and developer-workflow CLI tests. These do not launch a VM, native launcher or real model provider.
- `mise run check:nix`: run `nix flake check --no-build --no-write-lock-file --offline`. This evaluates rather than builds/applies; platform-specific checks in `VALIDATION.md` still apply.

Ordinary check/test tasks require an already synchronized environment. `uv sync --check` detects missing/stale dependencies without repairing them. Runtime downloads and mise task auto-installation are disabled; uv execution is locked, unsynchronized and offline. Global uv configuration is excluded from these commands. A stale manifest/lock or incomplete environment fails with an explicit setup instruction rather than silently changing dependencies.

Useful individual commands:

```bash
mise run check:python
mise run check:shell
mise run test:libvirt
mise run test:local-llm
mise run test:workflow
```

`npm test` remains the existing failing placeholder; use the mise test command. This workflow neither changes hooks nor grants commit/push/activation authority.

## Additional quality reports

```bash
mise run check:types
mise run check:security
```

Pyright emits JSON and uses the existing Node executable; it refuses a missing Node before invoking the wrapper. Bandit emits unsuppressed JSON findings. Nonzero diagnostic results remain failures for review, not a clean report. Scanning test/qualification code can expose intentional negative fixtures and subprocess review points; classify findings rather than hiding them.

Dependency vulnerability lookup is separate and requires network access to the public vulnerability service:

```bash
mise run deps:audit
```

The uv launcher remains offline, but the auditor itself makes vulnerability-service requests. `mise run deps:audit -- --help` inspects the installed CLI without those requests. Neither audit invocation installs model providers or changes a lock.

`validate` is the static-check/test/Nix bundle, not a claim of zero type errors, a complete security audit or native platform compatibility. Run and account for the other applicable gates in `VALIDATION.md` and the coding skills; review existing findings separately. Do not add suppressions or lower thresholds merely to make a report green.

The Linux workflow verification passed 10 VM unit tests, 34 local-LLM contract tests and 16 workflow CLI tests. The installed-package audit queried 35 distributions and reported zero known vulnerabilities. Newly available checks also reported **99 type diagnostics in unchanged local-LLM files** and **24 Bandit findings (21 low, 3 medium)**. Those reports remain nonzero and unsuppressed. The owner chose a separate follow-up for these findings; this tooling change does not waive them or establish merge readiness. Historical local-LLM receipts retain the tooling limits observed at their own execution time.

## Isolation and validation limits

Workflow acceptance tests use the real installed mise/uv CLIs, temporary homes/global configuration/state, a physical parent-search ceiling and an explicitly selected populated uv cache. This avoids loading or trusting the owner's unrelated ancestor configuration. They run offline; dependencies must have been cached by the explicit setup first. As explicitly permitted in `VALIDATION.md`, setup acceptance tests synchronize that reviewed cache into disposable environments only. They do not resynchronize the existing project/user/provider environments. Temporary environments are removed after each case. Checks leave source and locks unchanged; tool-cache activity and disposable fixture writes still occur. They are configuration isolation, not an OS sandbox.

Python formatting/default lint, real CLI tests, Bash syntax, ShellCheck of task snippets and guide commands, relative links, and the no-build flake check passed locally. jscpd, shfmt and documentation formatters were unavailable and were not installed; no documentation build is configured. Native Mac execution and a fresh harness reload were not performed. No TOML-specific coding reference is mapped; these files use the base coding rules plus real mise/uv validation and TOML parsing.

A new dependency lock still requires review of packages, registries, artifact hashes and applicable advisories. `--no-build` avoids executing package build backends; it does not establish supply-chain trust. Preserve `flake.lock`, host configuration, model stores and the separate native Mac qualification boundary.
