# Architecture

How this repository is structured, what each layer needs, and how the pieces connect.

## Repository layers

```text
flake.nix (inputs, package sets, outputs)
 ├── hosts/{nixos,linux,darwin}/<host>
 │    └── modules/{nixos,linux,darwin}/
 │         ├── modules/templates/{app,hw,dev}/
 │         └── modules/common/
 ├── packages/{local-llm,llamactl}/
 └── checks & devShells
```

| Layer | Responsibility |
|---|---|
| `flake.nix` & `flake.lock` | Pins `nixpkgs` (`nixos-unstable`), `home-manager`, `nix-darwin`, `nix-homebrew`, `mac-app-util`, `antigravity-nix`, and `elegant-grub2-themes`; wires all host outputs, packages, apps, and checks. |
| `hosts/<platform>/<host>/` | Machine identity (`hostName`, `hardware-configuration.nix`, boot/disk layout) and feature selection only. |
| `modules/{nixos,linux,darwin}/` | Shared OS/user defaults (NixOS system settings, standalone Home Manager base, Darwin Home Manager + Homebrew + native Podman runtime). |
| `modules/templates/{app,hw,dev}/` | Reusable feature groups (`ide`, `languages`, `browsers`, `terminals`, `virtualization`, `ai-llm`, GPU/form-factor hardware, qualification shell). Templates branch on `isHomeManager` to target system vs. user packages. |
| `modules/common/` | Cross-platform baseline CLI tools, Git, fonts, and SSH key bootstrap. |
| `local-llm/` & `packages/local-llm/` | Zero-dependency Python 3.13 OpenAI-compatible server, YAML model catalog, speculative decoding support, and Podman-first LibreChat integration. |
| `libvirt/` | Physical-disk VM launcher and safety checks (see [libvirt/README.md](https://github.com/dragoscirjan/nixos-config/blob/main/libvirt/README.md)). |

## Core requirements and external boundaries

- **Nix + Flakes:** Determinate Nix is used on macOS and non-NixOS Linux; native NixOS flakes on NixOS.
- **macOS GUI & container runtime:** `nix-homebrew` manages Homebrew casks (`modules/darwin/casks.nix`); `modules/darwin/home.nix` provides `gvproxy`, `vfkit`, `podman`, `podman-compose`, and `~/.config/containers/containers.conf` (`applehv`) for rootless Podman VMs.
- **Dotfiles:** `chezmoi` owns interactive shell dotfiles (`config.fish`, etc.); Nix installs the shells without fighting `chezmoi`.
- **Secrets & weights:** Never stored in Git or `/nix/store`. Model weights live under `$LLAMA_CACHE`, `$OLLAMA_MODELS`, and `$LOCAL_LLM_MLX_DIR`; LibreChat secrets live in `$HOME/.local/state/local-llm/librechat/.env` (`0600`).
- **Dev checks:** `mise` + `uv` (`pyproject.toml` / `uv.lock`) run Ruff, Pyright, Bandit, Bash syntax checks, and Python unit tests offline.

## Architecture pages

- **[Configured hosts](/hosts):** inventory of all NixOS, standalone Linux, and macOS machines defined in `flake.nix`.
- **[Local LLM architecture](/local-llm):** host-native inference vs. Podman LibreChat boundary, lifecycle lock, speculative decoding, and VRAM budget enforcement.
