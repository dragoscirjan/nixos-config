# Use LibreChat with the Local LLM server

LibreChat provides the browser chat interface over the single Local LLM OpenAI-compatible endpoint. It runs in Docker or Podman Compose while inference stays native on the host (Apple Silicon Metal / MLX / llama.cpp / Ollama / LM Studio).

## Prerequisites

- Python 3.13 (or `nix run .#local-llm -- ...`).
- Docker Compose (`docker compose`) or Podman Compose (`podman compose`).
- At least one prepared local model listed as `READY` by `python3.13 local-llm/cli.py list`.

## Start the server and LibreChat together

From the repository root, pass the configured model alias from [models.yaml](models.yaml):

```sh
python3.13 local-llm/cli.py start ripple-fast --with-librechat
```

Or using the Nix flake app:

```sh
nix run .#local-llm -- start ripple-fast --with-librechat
```

If the model artifact or backend executable is missing locally, the command prints the exact download and preparation steps for that model and exits before starting any server or container.

When prerequisites are satisfied, the command:

1. Starts the loopback OpenAI-compatible Local LLM server with container-bridge `Host` allowlisting (`host.docker.internal`, `host.containers.internal`).
2. Preloads the selected model and verifies readiness before publishing endpoints.
3. Writes `librechat.yaml`, `compose.yaml`, and a private `0600` `.env` file (containing generated local `JWT_SECRET`, `JWT_REFRESH_SECRET`, `CREDS_KEY`, and `CREDS_IV`) into `$HOME/.local/state/local-llm/librechat` (outside Git).
4. Starts the LibreChat + MongoDB Compose stack bound to `127.0.0.1:3080` and prints a single JSON status line with `api`, `librechat`, `librechatDir`, and `controlSocket`.

Open `http://127.0.0.1:3080`, create your local owner account on first launch, and select the **Local LLM** endpoint.

Press **Ctrl+C** in the terminal to stop LibreChat (`compose down`), unload the backend, and shut down the server cleanly.

## Generate LibreChat files without starting containers

To inspect or manage the Compose stack manually:

```sh
python3.13 local-llm/cli.py librechat render --model ripple-fast --out-dir "$HOME/.local/state/local-llm/librechat"
```

Then start the Local LLM server and bring up LibreChat separately with your Compose CLI:

```sh
docker compose --project-name local-llm-librechat -f "$HOME/.local/state/local-llm/librechat/compose.yaml" up -d
```

## Key configuration details

- **Single-slot protection:** Generated `librechat.yaml` sets `titleConvo: false` and `summarize: false` so LibreChat does not fire parallel background requests that collide with the server's single-operation lock (`503 server_busy`).
- **Local-only endpoints:** The private `.env` sets `ENDPOINTS=custom` and `SEARCH=false`, hiding cloud providers and avoiding extra search containers.
- **No silent fallback or model downloads:** Selecting an unprepared model returns an explicit error instead of downloading weights or routing to another model.
- **Secrets outside Git:** `.env` is created with `0600` permissions in your local state directory and preserved across restarts so MongoDB data remains readable. Once you create your local account, you may change `ALLOW_REGISTRATION=true` to `ALLOW_REGISTRATION=false` in that `.env` file.
- **Custom model switching:** Pass `--all-models` to `start` if you want LibreChat's dropdown to list every resolvable model from [models.yaml](models.yaml) at the same API address.

## Troubleshooting

- **`503 server_busy`:** Wait for the active generation to finish before sending the next message.
- **LibreChat cannot reach host API on Linux:** Pass `--bridge-host host.containers.internal` (Podman) or verify `host.docker.internal:host-gateway` resolves in your container runtime.
- **Model missing:** Run `python3.13 local-llm/cli.py info <model>` to view the resolved path and download steps.
