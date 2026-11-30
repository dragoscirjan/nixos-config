# Contributing to nixos-config

## Contribution workflow

1. Clarify ambiguous requirements; keep the task focused.
2. Follow `AGENTS.md` for branch, workspace, safety, and owner authority.
3. Identify affected flake outputs and every host consuming changed modules.
4. Preserve the boundaries below; update documentation for behavior, policy, host-support, or usage changes.
5. Follow `VALIDATION.md` before validation or publication.

## Setup and development

Work from the repository root. Nix checks need Nix with flakes and `nix-command`; shell checks need the declared interpreter. No minimum Nix version is declared. The repository development environment targets Nix-provided CPython 3.13; follow [DEVELOPMENT.md](DEVELOPMENT.md) when using the mise/uv workflow. `flake.lock` records Nix input revisions; `uv.lock` records Python development dependencies. Use current `flake.nix` outputs rather than a copied host inventory.

Check commands are canonical in `VALIDATION.md`, not evidence of execution. `npm test` is a failing placeholder, not a test suite. No documentation site or build is configured.

## Implementation and configuration

For every code change, follow the [`tdd`](.agents/skills/tdd/SKILL.md) and [`coding-with-rules`](.agents/skills/coding-with-rules/SKILL.md) skills. Agree public test seams with the owner before writing tests, then follow the TDD loop and applicable language rules. If a required prerequisite is unavailable, stop the affected phase and obtain an owner decision instead of silently skipping either skill.

Keep host-specific choices separate from reusable modules. `flake.nix` owns outputs, inputs, package sets, and configuration arguments.

| Location | Ownership |
|---|---|
| `hosts/nixos/<host>/` | NixOS host, hardware imports, and feature selection. |
| `hosts/linux/<host>/home.nix` | Standalone Home Manager host and feature selection. |
| `hosts/darwin/<host>/configuration.nix` | Darwin identity and shared-configuration selection. |
| `modules/nixos/`, `modules/linux/home.nix`, `modules/darwin/` | Shared platform configuration; Darwin includes Home Manager and Homebrew. |
| `modules/common/` | Shared packages and helpers; inspect each interface before reuse. |
| `modules/templates/app/`, `modules/templates/hw/`, `modules/templates/dev/` | Application, hardware, and development feature groups. |
| `modules/options.nix`, `modules/nixos/project-options.nix` | Option declarations; preserve types and consumers. |
| `libvirt/` | Physical-disk VM module, launcher, documentation, and Python tests. |

Follow host imports before moving packages, options, or services:

- NixOS hosts combine shared NixOS modules with application and hardware templates.
- Standalone Linux hosts use `modules/linux/home.nix` and application templates; some include GUI and creative tools.
- Darwin hosts use `modules/darwin/common.nix` with Home Manager. Avoid imports already supplied by the flake or shared Darwin layer.

Extend a matching application group (basic/full variants where available) for browsers, terminals, office, design, media, gaming, AI, or virtualization. Inspect `modules/common/common.nix` and its consumers before adding shared CLI dependencies. Keep platform-only services and settings in their platform module or host.

Preserve whether a template returns packages, a module, or branches on `isHomeManager`; use the correct system or Home Manager package option.

Edit hosts under `hosts/<platform>/<host>/`, importing only needed features. Keep machine device identities and generated hardware settings out of reusable templates. Explain the host and operational risk for changes to boot, disks, hardware configuration, state versions, authentication, or remote access; never change them to silence unrelated evaluation errors.

Before physical-disk VM changes, read `libvirt/README.md`; preserve device-use and mount-safety checks.

Git-backed flakes omit untracked files. Before evaluating newly referenced Nix modules or other flake input files, stage only task-owned files with `git add -- path/to/file`.

## Documentation

Keep instructions and examples consistent with implementation. Read affected pages first; verify commands against current scripts and outputs, not historical specifications or README examples. Keep a new documentation site or broad rewrite separate from a small configuration change unless the owner approves the larger scope.

## Agent assets

Pi and OpenCode share complete, flat packages under `.agents/skills/<name>/`. Do not create Claude-specific project files or projections.

- Use project-scoped Skills CLI installations and `skills-lock.json`; never edit its lock by hand.
- Pin reviewed source revisions in installation URLs. Review content and policy changes before updates; no unreviewed bulk updates.
- Preserve supporting files and required upstream licenses. Adding a reviewed upstream license notice does not authorize behavior changes.
- For references outside a skill package, propose a pinned upstream URL before editing the link; a documentation link does not require an unrelated manager.
- `nix-config` is project-owned, not an upstream CLI package; use the feature-branch and instruction-review workflow.
- Skill additions/removals, root instruction changes, replacement of local modifications, and new managers need an exact proposal and owner approval. Retain custom assets of unknown ownership.

Skills CLI records are canonical; there is no project-local synchronization manager or separate managed-assets lock.

## Commits, reviews, and application

Follow `AGENTS.md` for explicit owner authority and `VALIDATION.md` for checks and publication evidence. Evaluation and builds do not authorize activation.

`rebuild-nixos.sh`, `rebuild-darwin.sh`, and `rebuild-linux.sh` apply configurations by default. Run them, setup scripts, or direct activation only when the owner explicitly requests the exact target and action.
