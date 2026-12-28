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
| **NixOS** | `./setup-nixos.sh --host <host>` | `./rebuild-nixos.sh switch` | `nixos-rebuild build --flake .#<host> --no-write-lock-file` |
| **Standalone Linux** | `./setup-linux.sh` | `home-manager switch --flake ".#$USER@$(hostname)" --no-write-lock-file` | `home-manager build --flake ".#$USER@$(hostname)" --no-write-lock-file` |

- `flake.lock` is pinned; pass `--update` as a second argument to `rebuild-darwin.sh` or `rebuild-nixos.sh` only when you intentionally want to update inputs.
- To validate changes offline without touching your system, follow [DEVELOPMENT.md](https://github.com/dragoscirjan/nixos-config/blob/main/DEVELOPMENT.md) (`mise run validate`).

## 4. Next step: Local LLM + LibreChat

Once your machine is rebuilt, continue with [Using the Local LLM setup](/local-llm).
