# Documentation

User guides for adopting and running this Nix configuration and Local LLM setup.

## Guides

- **[Getting started with Nix](/getting-started):** bootstrap, rebuild, and adapt this flake for macOS, NixOS, or standalone Linux.
- **[Using the Local LLM setup](/local-llm):** list models, download weights, launch the OpenAI-compatible API, enable speculative decoding, and run LibreChat with Podman.

## Related references

- **[Architecture site source](https://github.com/dragoscirjan/nixos-config/tree/main/arch):** how the flake layers, configured hosts, and Local LLM runtime fit together (`mise run arch:serve`).
- **[Local LLM operator reference](https://github.com/dragoscirjan/nixos-config/blob/main/local-llm/run-server.md):** full `models.yaml` schema, backend details, and low-level server controls.
- **[LibreChat + Podman guide](https://github.com/dragoscirjan/nixos-config/blob/main/local-llm/librechat-guide.md):** generated `librechat.yaml`, `compose.yaml`, and `.env` troubleshooting.
- **[Developer workflow](https://github.com/dragoscirjan/nixos-config/blob/main/DEVELOPMENT.md):** offline checks and unit tests without applying system changes.
