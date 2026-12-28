# Using the Local LLM setup

Run local LLMs natively on your host behind one loopback OpenAI-compatible API (`/v1/models`, `/v1/chat/completions`), with **LibreChat** in **Podman** as the browser UI.

## Prerequisites

- **Python 3.13** on `PATH` (zero third-party Python packages required).
- **At least one inference backend** (`llama-server`, `ollama`, `mlx-lm`, or LM Studio — `llama-cpp`, `ollama`, and `lmstudio` are installed by `modules/templates/app/ai-llm*.nix`).
- **Podman** for LibreChat (`podman` + `podman-compose`). On macOS, `local-llm.sh` automatically initializes (`podman machine init`, first time) and starts (`podman machine start`) the native Apple Silicon Podman VM whenever you launch with LibreChat.

## Daily workflow

From `~/.config/nixos`, run via `mise` (backed by `./local-llm.sh`, which can also be run directly or symlinked into `~/.local/bin/local-llm`):

```sh
# 1. See all configured models, VRAM budgets, how each works, and color-coded local status
mise run llm:list
#    Optional filters: --filter <text>, --status ready|update|partial|missing|attached,
#    --backend <name>, --speculative, --max-vram <GB>, --check-updates, --color auto|always|never

# 2. Pick an installed model interactively (Enter = last used) + LibreChat UI
mise run llm:start -- --with-librechat

# 3. Or launch any configured model directly (prompts to download if missing; add -y to auto-confirm)
mise run llm:start -- qwen4-35b-a3b-q8-spec-mtp --with-librechat

# Optional standalone download / inspect commands
mise run llm:download -- gemma-4-26b-spec
mise run llm:info -- ripple-fast
```

- **Model-agnostic client interface:** By default, the API and LibreChat only see one stable virtual model name (`local-llm`, overrideable with `--public-model`), hiding the underlying catalog profile, backend, and speculative-decoding details. Switching models on the server requires no change in LibreChat.
- If the selected model (or its secondary speculative draft model) is missing locally, `mise run llm:start` shows the size and exact command and offers to download it immediately (or pass `-y` to auto-download, or `--no-download` to only print instructions and exit).
- Pass `--all-models` (e.g. `mise run llm:start -- ripple-fast --with-librechat --all-models`) only if you explicitly want LibreChat's dropdown to list and switch individual catalog profile names.
- Press **Ctrl+C** to cleanly stop LibreChat and unload the active model.

## Sharing over VPN (API key, HTTPS, and Pi)

By default, the server binds strictly to `127.0.0.1` without authentication. To share it with trusted peers on your VPN without SSH tunnels, bind a non-loopback address — the server enforces a Bearer API key automatically (`401` without it) and refuses to bind non-loopback without one.

```sh
# 1. Print (or rotate) the persistent 0600 shared API key (~/.local/state/local-llm/api-key)
mise run llm:key
mise run llm:key -- --rotate

# 2. Start on your VPN IP (or use --public for 0.0.0.0), plain HTTP over VPN
mise run llm:start -- qwen4-35b-a3b-q8-spec-mtp --bind 100.64.0.5

# 3. Optional: enable self-signed HTTPS (generates cert/key in ~/.local/state/local-llm/tls/)
mise run llm:start -- qwen4-35b-a3b-q8-spec-mtp --bind 100.64.0.5 --tls --tls-host 100.64.0.5
```

- At startup, `stderr` prints the endpoint URL, API key, and (when `--tls` is set) the `cert.pem` path (`stdout` JSON omits the raw key).
- For **Pi (`pi-coding-agent`)**, add a provider in `~/.pi/agent/models.json` on the remote machine (`tools` / `tool_choice` / `role: "tool"` are supported; set `contextWindow` to match the running profile):

```json
{
  "providers": {
    "local-llm": {
      "baseUrl": "https://100.64.0.5:8080/v1",
      "api": "openai-completions",
      "apiKey": "$LOCAL_LLM_API_KEY",
      "models": [
        {
          "id": "local-llm",
          "name": "Local LLM",
          "contextWindow": 32768,
          "maxTokens": 4096,
          "compat": {
            "supportsStore": false,
            "supportsDeveloperRole": false,
            "supportsReasoningEffort": false,
            "supportsUsageInStreaming": true,
            "maxTokensField": "max_tokens"
          }
        }
      ]
    }
  }
}
```

- When using self-signed `--tls`, copy `cert.pem` to the remote client and run Pi with `NODE_EXTRA_CA_CERTS=/path/to/cert.pem LOCAL_LLM_API_KEY=<key> pi` (or supply a trusted certificate via `--tls-cert` and `--tls-key`).
- The server handles one inference operation at a time (`503 server_busy` if two clients send requests concurrently) to keep VRAM within the 110 GB cap.

## Configuration and VRAM budget

All models live in [`local-llm/models.yaml`](https://github.com/dragoscirjan/nixos-config/blob/main/local-llm/models.yaml) (or pass `--config /path/to/models.yaml`).

- **110 GB VRAM ceiling:** `maxVramGb: 110` is enforced on load (`vram_gb + speculative.draftVramGb <= 110`).
- **Speculative decoding:** Ready-to-prepare entries include tokenizer-matched draft pairs (`llama-3.3-70b-mlx-spec`, `llama-3.3-70b-gguf-spec`, `gemma-4-26b-spec`, plus opt-in `qwen2.5-72b-mlx-spec` and `qwen3-coder-30b-a3b-spec`) and zero-extra-VRAM n-gram entries (`ripple-spec-ngram`, `mistral-small-4-spec-ngram`, `glm-5.3-flash-spec-ngram`).
- **Portable storage paths:** override via `LLAMA_CACHE` (default `$HOME/Models/gguf`), `OLLAMA_MODELS` (default `$HOME/.ollama/models`), `LOCAL_LLM_MLX_DIR` (default `$HOME/Models/mlx`), and `LOCAL_LLM_MLX_PYTHON`.

## Downloading and adding models

Weights are never downloaded automatically. Run `mise run llm:info -- <model>` for copy-pasteable commands (`hf download` for `llama.cpp`/`mlx-lm`, `ollama pull` for `ollama`, or LM Studio setup). `ai-llm-basic.nix` installs `hf` (`python3Packages.huggingface-hub`); before rebuilding, `mise run llm:info` automatically renders `uvx --from huggingface_hub hf download ...`.

For the complete `models.yaml` schema, adding custom models/draft pairs, and LibreChat troubleshooting, see:

- [Local LLM operator reference](https://github.com/dragoscirjan/nixos-config/blob/main/local-llm/run-server.md)
- [LibreChat + Podman guide](https://github.com/dragoscirjan/nixos-config/blob/main/local-llm/librechat-guide.md)
