# Use LibreChat with the Local LLM server (Podman-first)

LibreChat provides a model-agnostic browser chat interface over the single Local LLM OpenAI-compatible endpoint. By default, LibreChat only ever sees one stable virtual model (`local-llm`) — whichever backend, model weights, or speculative decoding profile you launch stays hidden behind `server.py`. **Podman** is the preferred container runtime (Docker Compose is supported automatically as a fallback), while model inference stays native on the host (Apple Silicon Metal / MLX / llama.cpp / Ollama / LM Studio).

## Prerequisites

- Python 3.13 (or `nix run .#local-llm -- ...`).
- **Podman** (`podman` + `podman-compose`) — preferred — or Docker Compose as fallback.
- At least one prepared local model listed as `READY` by `mise run llm:list`.

### One-time Podman VM setup on macOS (`mac-m1` / `mac-m5`)

`modules/darwin/home.nix` declaratively installs `podman`, `podman-compose`, `gvproxy`, and `vfkit` and writes `~/.config/containers/containers.conf` with Apple Virtualization (`applehv`) and `compose_providers` pointing to Nix's `podman-compose`.

After rebuilding your macOS configuration (`./rebuild-darwin.sh`), `./local-llm.sh` (used by `mise run llm:start -- <model> --with-librechat`) automatically runs `podman machine init` (if no machine exists yet) and `podman machine start` (if not already running). You can also run them manually at any time:

```sh
podman machine init
podman machine start
podman info --format '{{.Host.RemoteSocket.Path}}'
```

When the machine is running, `local-llm` automatically detects `podman compose` (or `podman-compose`) and routes LibreChat to the host API via `host.containers.internal`.

## Start the server and LibreChat together

From the repository root, pass a configured model alias from [models.yaml](models.yaml):

```sh
mise run llm:start -- ripple-fast --with-librechat
```

Or using the Nix flake app:

```sh
nix run .#local-llm -- start ripple-fast --with-librechat
```

Pass `--all-models` if you want LibreChat's model dropdown to list every resolvable model from [models.yaml](models.yaml) at the same API address (the server stops/unloads the current model before loading the newly selected one):

```sh
mise run llm:start -- gemma-3-1b --with-librechat --all-models
```

If the model artifact (or secondary speculative draft model) is missing locally, in an interactive terminal `start` shows the missing files, size, and planned download command(s) and offers to download them (pressing **Enter** accepts and continues straight to launching the server + LibreChat; pass `-y` / `--yes` to auto-confirm). Pass `--no-download` (or run non-interactively without `--yes`) to print the download and preparation steps and exit before starting any server or container.

When prerequisites are satisfied, the command:

1. Starts the loopback OpenAI-compatible Local LLM server with container-bridge `Host` allowlisting (`host.containers.internal` and `host.docker.internal`).
2. Preloads the selected model and verifies readiness before publishing endpoints.
3. Writes `librechat.yaml`, `compose.yaml`, and a private `0600` `.env` file (containing generated local `JWT_SECRET`, `JWT_REFRESH_SECRET`, `CREDS_KEY`, and `CREDS_IV`) into `$HOME/.local/state/local-llm/librechat` (outside Git).
4. Starts the LibreChat + MongoDB Compose stack bound to `127.0.0.1:3080` and prints a single JSON status line with `api`, `librechat`, `librechatDir`, and `controlSocket`.

Open `http://127.0.0.1:3080`, create your local owner account on first launch, and select **Local LLM** → **`local-llm`**. When you later stop and restart the service with a different model (for example `qwen4-35b-a3b-q8-spec-mtp` or `glm-5.3-flash-spec-ngram`), LibreChat continues talking to `local-llm` without needing any UI reconfiguration.

Press **Ctrl+C** in the terminal to stop LibreChat (`compose down`), unload the backend, and shut down the server cleanly.

## Generate LibreChat files without starting containers

To inspect or manage the Compose stack manually:

```sh
mise run llm:librechat -- render --model ripple-fast --out-dir "$HOME/.local/state/local-llm/librechat"
```

Then start the Local LLM server with a JSON config that includes `"allowedHosts": ["host.containers.internal"]` (required so the server accepts the container's `Host` header on macOS/VM bridges; on native Linux with `127.0.0.1` / host networking, `allowedHosts` is optional):

```json
{
  "port": 8080,
  "allowedHosts": ["host.containers.internal"],
  "models": {
    "local-llm": {
      "backend": "llama.cpp",
      "executable": "/path/to/llama-server",
      "artifact": "/path/to/Ripple-65B-Preview-Q4_K_M.gguf",
      "contextSize": 2048
    }
  }
}
```

```sh
python3 -B local-llm/server.py serve /path/to/models.json
```

And bring up LibreChat separately with Podman Compose:

```sh
podman compose --project-name local-llm-librechat -f "$HOME/.local/state/local-llm/librechat/compose.yaml" up -d
```

To stop the manually started stack:

```sh
podman compose --project-name local-llm-librechat -f "$HOME/.local/state/local-llm/librechat/compose.yaml" down
```

## Key configuration details

- **Podman-first detection:** `local-llm` checks `podman compose`, then `podman-compose`, then `docker compose`, then `docker-compose`. It automatically uses `host.containers.internal` for Podman and `host.docker.internal` for Docker (override with `--bridge-host`).
- **Single-slot protection:** Generated `librechat.yaml` sets `titleConvo: false` and `summarize: false` so LibreChat does not fire parallel background requests that collide with the server's single-operation lock (`503 server_busy`).
- **Local-only endpoints:** The private `.env` sets `ENDPOINTS=custom` and `SEARCH=false`, hiding cloud providers and avoiding extra search containers.
- **No silent fallback or model downloads:** Selecting an unprepared model returns an explicit error instead of downloading weights or routing to another model.
- **Secrets outside Git:** `.env` is created with `0600` permissions in your local state directory and preserved across restarts so MongoDB data remains readable. Once you create your local account, you may change `ALLOW_REGISTRATION=true` to `ALLOW_REGISTRATION=false` in that `.env` file.

## Troubleshooting

- **Podman cannot connect to socket on macOS:** Run `podman machine start` (or `podman machine init && podman machine start` on first use). If `vfkit` or `gvproxy` is missing, apply your Darwin configuration (`./rebuild-darwin.sh`).
- **`503 server_busy`:** Wait for the active generation to finish before sending the next message.
- **LibreChat cannot reach host API:** Verify `host.containers.internal` resolves inside your Podman VM/container, or pass `--bridge-host host.docker.internal` when using Docker.
- **Model missing:** Run `mise run llm:info -- <model>` to view the resolved path and download steps.
