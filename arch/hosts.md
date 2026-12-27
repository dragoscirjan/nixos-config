# Configured hosts

All machines declared in [`flake.nix`](https://github.com/dragoscirjan/nixos-config/blob/main/flake.nix). Keep hardware IDs and host roles in `hosts/<platform>/<host>/`, never in shared templates.

## macOS (`darwinConfigurations`, `aarch64-darwin`)

Both Macs share `modules/darwin/common.nix` (Home Manager, `nix-homebrew`, `mac-app-util`, `antigravity`, AI/LLM tools, and native `applehv` Podman with `vfkit` + `gvproxy`).

| Host | Config path | Role |
|---|---|---|
| `mac-m1` | `hosts/darwin/mac-m1/configuration.nix` | Portable general-purpose MacBook. |
| `mac-m5` | `hosts/darwin/mac-m5/configuration.nix` | Primary Apple Silicon workstation and Local LLM host (128 GiB unified memory / 110 GB VRAM budget). |

## NixOS (`nixosConfigurations`, `x86_64-linux`)

| Host | Config path | Role & key features |
|---|---|---|
| `tw-nixos` | `hosts/nixos/tw-nixos/configuration.nix` | Full desktop workstation (AMD GPU, dual-boot UEFI GRUB with Elegant theme, full app/IDE/AI/virtualization stack, Ollama service, Synergy Flatpak, `antigravity`). |
| `vm-nixos` | `hosts/nixos/vm-nixos/configuration.nix` | Lightweight VM profile (Legacy GRUB, basic IDE/languages, terminals, `tuikit`, remote control). |
| `lp-nixos-mariac` | `hosts/nixos/lp-nixos-mariac/configuration.nix` | Laptop profile (Nvidia GPU, office/media templates; hardware/boot completed on target machine). |

## Standalone Linux (`homeConfigurations`, `x86_64-linux`)

User-space Home Manager profiles layered on non-NixOS distributions (`modules/linux/home.nix`).

| Flake key | Config path | Profile |
|---|---|---|
| `dragosc@tw-fedora` | `hosts/linux/tw-fedora/home.nix` | Full workstation (IDE, browsers, languages, terminals, design, media, office, virtualization, `ai-llm`). |
| `dragosc@tw-ubuntu` | `hosts/linux/tw-ubuntu/home.nix` | Full workstation (same template set on Ubuntu). |
| `dragosc@tw-omarchy` | `hosts/linux/tw-omarchy/home.nix` | Full workstation (same template set on Omarchy/Arch). |
| `dragosc@vm-fedora` | `hosts/linux/vm-fedora/home.nix` | Minimal VM (`ide-basic`, `languages-basic`). |
| `dragosc@vm-ubuntu` | `hosts/linux/vm-ubuntu/home.nix` | Minimal VM (`ide-basic`, `languages-basic`). |
| `dragosc@wsl-fedora` | `hosts/linux/wsl-fedora/home.nix` | WSL dev environment (`languages`, `ide-basic`, `ai-llm-basic`). |
| `dragosc@wsl-ubuntu` | `hosts/linux/wsl-ubuntu/home.nix` | WSL dev environment (`languages`, `ide-basic`, `ai-llm-basic`). |
