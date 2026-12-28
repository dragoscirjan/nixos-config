# Local LLM architecture

One host-native OpenAI-compatible server manages local inference engines directly, while LibreChat runs isolated in Podman.

## Runtime topology

```text
Browser (127.0.0.1:3080)
  └── LibreChat + MongoDB (Podman Compose)
        │  host.containers.internal:8080/v1
        ▼
OpenAI Clients (127.0.0.1:8080/v1) ──▶ local-llm/server.py (Host Python 3.13)
./local-llm.sh (cli.py) ──(Unix socket)──┘  ├── llama-server (GGUF + draft/n-gram)
                                            ├── Isolated ollama serve (staged store)
                                            ├── mlx_worker.py (Unix socket + draft)
                                            └── Attached LM Studio (/api/v1/*)
```

## Why host-native inference + Podman UI

- **Native GPU & memory:** On macOS, Podman runs inside a Linux VM (`vfkit` / `applehv`) without Apple Metal or MLX access. Keeping `server.py` and the inference backends on the macOS host preserves full Metal/MLX acceleration and direct access to unified memory.
- **Isolated web UI:** LibreChat and MongoDB run in Podman Compose (`127.0.0.1:3080:3080`), started and torn down automatically by `mise run llm:start -- <model> --with-librechat`.
- **Decoupled model abstraction:** By default, `server.py` exposes only a single stable virtual model alias (`local-llm`) to LibreChat and API clients, hiding which concrete weights, backend, or speculative-decoding mode is loaded behind it.

## Core components

| Component | Path | Function |
|---|---|---|
| Task runner & wrapper | `mise.toml` (`llm:*`), `local-llm.sh` | `mise run llm:list\|info\|start\|stop\|librechat` delegating to the symlink-safe Bash wrapper (`python3.13 -B local-llm/cli.py`). |
| Unified CLI | `local-llm/cli.py` | Implements `list`, `info`, `start`, `stop`, and `librechat render`. Runs preflight checks and prints download/prep instructions before starting. |
| Catalog & VRAM guard | `local-llm/catalog.py`, `local-llm/models.yaml`, `local-llm/yaml_io.py` | Safe zero-dependency YAML parser/writer, env-var path expansion, dual-artifact preflight checks, and hard `maxVramGb: 110` validation (`vram_gb + draftVramGb <= 110`). |
| OpenAI API & lifecycle | `local-llm/server.py`, `local-llm/*_backend.py` | Exposes `GET /v1/models` and `POST /v1/chat/completions` (streaming + non-streaming), enforces one active model operation at a time (`503 server_busy`), switches/stops backends cleanly, and never falls back silently to another model or cloud API. |
| Speculative decoding | `local-llm/llama_backend.py`, `local-llm/mlx_backend.py`, `local-llm/mlx_worker.py` | Passes `--spec-type`, `--spec-draft-model`, and `--spec-draft-n-max` to `llama-server`, and `--draft-model` / `--num-draft-tokens` to `mlx_lm.server` offline (`HF_HUB_OFFLINE=1`). |
| LibreChat generator | `local-llm/librechat.py` | Prefers Podman over Docker, writes `librechat.yaml` (`titleConvo: false`, `summarize: false` to prevent single-slot collisions), `compose.yaml`, and persistent private `0600` `.env` secrets under `$HOME/.local/state/local-llm/librechat/`. |
| Nix package | `packages/local-llm/default.nix`, `flake.nix` | Exposes opt-in `packages.<system>.local-llm` and `apps.<system>.local-llm` without enabling background host services. |

## Security & operational boundaries

- Raw inference binds strictly to `127.0.0.1` (`allowedHosts` adds container-bridge hostnames only when `--with-librechat` is active; browser `Origin` headers are rejected).
- Operator `start`/`stop` commands use a private Unix domain socket, never exposed over TCP.
- No server-side tool execution, no automatic model downloads, no prompt-body logging, and no secrets or weights in Git or `/nix/store`.
- Optional authenticated HTTPS LAN access lives separately in `local-llm/demo/` (`gateway.js`).
