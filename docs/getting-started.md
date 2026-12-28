# Getting started

This repository configures macOS (`nix-darwin`), NixOS, and standalone Linux (`home-manager`) from one [`flake.nix`](https://github.com/dragoscirjan/nixos-config/blob/main/flake.nix).

## Prerequisites

- **macOS (Apple Silicon):** Xcode Command Line Tools (`xcode-select --install`). `setup-darwin.sh` installs Determinate Nix and declarative Homebrew (`nix-homebrew`).
- **NixOS:** A NixOS installation with flakes enabled (or run `setup-nixos.sh`).
- **Standalone Linux (Fedora, Ubuntu, Arch/Omarchy, WSL):** `curl` and `git`; `setup-linux.sh` installs Determinate Nix.

## 1. Clone and inspect

```sh
git clone https://github.com/dragoscirjan/nixos-config.git ~/.config/nixos
cd ~/.config/nixos
```

Check [configured machines](https://github.com/dragoscirjan/nixos-config/blob/main/arch/hosts.md) to pick an existing host profile or copy the closest one under `hosts/<platform>/<your-host>/`.

## 2. Adopt for your own user/machine

Before switching on a new machine, update:

1. **Host directory:** copy a matching directory in `hosts/darwin/`, `hosts/nixos/`, or `hosts/linux/` and register it in `flake.nix`.
2. **Username / home path:** replace `dragosc` where your username differs (`modules/darwin/common.nix`, `hosts/linux/*/home.nix`, `modules/nixos/common.nix`).
3. **Dotfiles:** Home Manager runs `chezmoi` on activation (default GitHub user `dragoscirjan` in `modules/templates/app/shells.nix`); change or disable it if you keep your own dotfiles.

## 3. Bootstrap and rebuild

Run from `~/.config/nixos`:

| Platform | First-time bootstrap | Daily rebuild (`switch`) | Build without applying |
|---|---|---|---|
| **macOS** | `./setup-darwin.sh --host <mac-m1\|mac-m5>` | `./rebuild-darwin.sh switch` | `./rebuild-darwin.sh build` |
| **NixOS** | `./setup-nixos.sh --host <host>` | `./rebuild-nixos.sh switch` | `bash rebuild-nixos.sh build` |
| **Standalone Linux** | `./setup-linux.sh` | `home-manager switch --flake ".#$USER@$(hostname)" --no-write-lock-file` | `home-manager build --flake ".#$USER@$(hostname)" --no-write-lock-file` |

On NixOS, `bash rebuild-nixos.sh build` builds the current host and prints its store path without activating services or installing a bootloader. It does not test activation. **`test` changes the running system**, including services and desktop components, but does not make the configuration the boot default. A failed activation can leave changes in effect. Omitting the action still selects `switch`.

- `flake.lock` is pinned; pass `--update` as a second argument to `rebuild-darwin.sh` or `rebuild-nixos.sh` only when you intentionally want to update inputs.
- To validate changes offline without touching your system, follow [DEVELOPMENT.md](https://github.com/dragoscirjan/nixos-config/blob/main/DEVELOPMENT.md) (`mise run validate`).

### Verify the libvirt socket after activation

On `tw-nixos`, starting `systemd-machined.service` also requests its socket. This lets systemd start the socket first when libvirt starts during a rebuild. After activation, check with:

```sh
systemctl is-active systemd-machined.socket
```

Expect `active`. The service itself can exit when idle. If the socket is inactive, inspect `journalctl -b -u systemd-machined.socket -u systemd-machined.service` before retrying activation.

### Formatter package tests

Full language profiles use the shared override in `packages/gdscript-formatter/` on Linux and macOS. It fixes executable discovery in the upstream 0.28.0 CLI test, which otherwise fails with `should start formatter` and `No such file or directory` under Nix's Cargo build layout. Package tests remain enabled; no Darwin-only test bypass is needed.

### Dependency hash mismatches

If a build reports `hash mismatch in fixed-output derivation`, compare local package overrides with the package definition in the pinned nixpkgs input before changing a hash. RustDesk uses the upstream dependency hash directly; the previous local override forced an obsolete hash.

## 4. Next step: Local LLM + LibreChat

Once your machine is rebuilt, continue with [Using the Local LLM setup](/local-llm).
