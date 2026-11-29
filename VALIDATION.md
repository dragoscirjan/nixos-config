# Validating nixos-config

Read before validating, committing, pushing, or publishing. Run checks matching changed files and behavior; report anything unrun.

## Required checks

For every change:

- Run `git diff --check`.
- Review status and the complete diff, including additions/deletions. Confirm only approved task files changed; preserve pre-existing work.
- Verify documentation and command examples against implemented behavior.

Run commands from the repository root.

Optional task aliases are documented in [DEVELOPMENT.md](DEVELOPMENT.md). After explicit dependency setup, `mise run check` runs non-mutating developer checks, `mise run test` runs the first-party Python suites and workflow CLI tests, and `mise run validate` also runs the no-build flake check. These aliases do not replace affected-host evaluation or other requirements in this document. Ordinary check/test tasks use the existing project environment without installing dependencies there or downloading runtimes. Workflow CLI acceptance tests may synchronize the reviewed lock from the local cache into disposable test environments; they must remain offline, build-free and separate from existing project, user and provider environments.

### Nix

For flake, module, host, or template changes:

```bash
nix flake check --no-build --no-write-lock-file
```

Map changed shared modules to consuming hosts. Also evaluate each affected output's derivation where the current platform supports it; flake checks alone do not cover every custom Home Manager or Darwin output.

Replace the angle-bracket command parameters with existing keys from `flake.nix`:

```bash
# NixOS
nix eval --no-write-lock-file --raw '.#nixosConfigurations.<host>.config.system.build.toplevel.drvPath'

# Standalone Home Manager
nix eval --no-write-lock-file --raw '.#homeConfigurations."<user>@<host>".activationPackage.drvPath'

# nix-darwin
nix eval --no-write-lock-file --raw '.#darwinConfigurations.<host>.config.system.build.toplevel.drvPath'
```

Report failures, unsupported platforms, unavailable inputs, and unchecked hosts. Lock updates or tool installation need separate approval; build derivations only within approved validation scope.

### Shell

Run `bash -n path/to/script.sh` for each changed Bash script; otherwise use its declared interpreter. Report whether an available applicable linter ran. Installing or configuring one needs approval.

### Python

For changes under `libvirt/` or its Python tests:

```bash
python -m unittest discover -s libvirt/tests
```

Tests authorize neither VM launches nor physical-disk access.

## Instruction changes

When agent instructions or skills change:

- Check routes, relative links, scopes, prerequisites, and owner authority; every required target must exist.
- Verify selected packages have complete supporting files and required licenses; directory names match `SKILL.md` frontmatter names.
- Compare upstream package content with the reviewed revision; account separately for license notices, retained supporting files, and approved pinned-link rewrites.
- Verify the Pi/OpenCode layout under `.agents/skills/` and observe CLI inventory with:

  ```bash
  npx --yes skills@1.7.4 list --agent pi opencode --json
  ```

- Distinguish static layout and CLI inventory from discovery in a fresh harness session; report needed reloads or unrun harness checks.
- Verify `skills-lock.json` reflects CLI installation, pins upstream references, and contains no credentials or local absolute paths. Project-owned `nix-config` intentionally has no upstream entry.
- Confirm no Claude-specific files/projections were introduced. Do not recreate the retired synchronization manager or `.agents/ai-assets.lock.json`.

## Limitations and application

`npm test` has no real suite; no documentation build is configured. Unexecuted checks have not passed.

`./rebuild-nixos.sh`, `./rebuild-darwin.sh`, and `./rebuild-linux.sh` apply configurations; they are not validation commands. Setup, activation, cleanup, disk operations, and VM launches are not validation substitutes. Applying or destructive commands require an explicit owner request for the exact target and action.

## Completion

Before any authorized commit, push, pull request, merge, or release, report changed files, passed/failed/unrun checks with reasons, and remaining risks or follow-up work. Obtain an explicit owner decision for blocked required work.

Validation grants no publication, merge, release, or system-application authority.
