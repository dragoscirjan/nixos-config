# Run the Local LLM server

Use one loopback URL to list and select configured models from a standard OpenAI client. The server supports llama.cpp ([#21](https://github.com/dragoscirjan/nixos-config/issues/21)), Ollama ([#23](https://github.com/dragoscirjan/nixos-config/issues/23)), an attached LM Studio server ([#22](https://github.com/dragoscirjan/nixos-config/issues/22)), and an experimental MLX-LM worker ([#42](https://github.com/dragoscirjan/nixos-config/issues/42)). It does not install backends, download weights, or need Nix packaging or the old guard.

## Start the server and send a request

1. Use Python 3.13; the server needs no third-party Python packages. For Ripple, use an existing `llama-server` executable and Ripple GGUF. Copy [the Ripple example](ripple.example.json) to a file outside the repository and replace the placeholder paths with absolute paths. Keep `contextSize` at `2048` to match the tested profile. The server runs one llama.cpp slot with no draft model. To configure a different backend, follow the [Ollama steps](#add-an-installed-ollama-model), [LM Studio steps](#attach-to-lm-studio-or-llmster), or [MLX-LM steps](#add-a-local-mlx-lm-model).
2. From the repository root, set `CONFIG` to your config file and start the server:

   ```sh
   python3.13 local-llm/server.py serve "$CONFIG"
   ```

   The first line is JSON containing `url` and `controlSocket`. The default URL is `http://127.0.0.1:8080/v1`. The model is not loaded until a request selects it or the operator starts it. Keep this terminal open.
3. Set your OpenAI client's base URL to `url` and select `ripple`. The server does not check the SDK API key; use a placeholder, not a cloud credential. For example, from a client environment that already has the official Python `openai` package:

   ```python
   from openai import OpenAI

   with OpenAI(base_url="http://127.0.0.1:8080/v1", api_key="local", max_retries=0) as client:
       print([model.id for model in client.models.list().data])
       messages = [{"role": "user", "content": "Reply with a short greeting."}]
       completion = client.chat.completions.create(model="ripple", messages=messages, max_tokens=96)
       print(completion.choices[0].message.content)
       with client.chat.completions.create(model="ripple", messages=messages, max_tokens=96, stream=True) as stream:
           for chunk in stream:
               if chunk.choices:
                   print(chunk.choices[0].delta.content or "", end="", flush=True)
       print()
   ```

   `GET /v1/models` lists configured names, not loaded models. The first chat request can take longer because it waits up to three minutes for the backend and model. Send a JSON body with `Content-Length` of at most 1 MiB. A model operation has a ten-minute deadline, including startup. This MVP supports text messages with `system`, `user`, and `assistant` roles and the `stream`, `max_tokens`, `temperature`, and `top_p` options. Other options, such as tools and multimodal input, are rejected.

## Stop or restart the backend without changing the URL

Set `CONTROL_SOCKET` to the `controlSocket` value from startup. From a second terminal in the repository root, run:

```sh
python3.13 local-llm/server.py stop "$CONTROL_SOCKET"
python3.13 local-llm/server.py start "$CONTROL_SOCKET" ripple
```

`stop` waits for the owned process to exit and prints its PID (`null` if there was no owned process). For this backend, stopping the process unloads the model. `start` waits for readiness and prints the current PID. You can instead leave the backend stopped until the next chat request. The public URL and client configuration do not change. Use Ctrl-C in the server terminal to stop both the server and its backend.

Add a second entry under `models` to give the same weights another name with a different context size. Selecting it stops the previous configuration and starts the requested one. The server handles one model operation at a time; a conflicting start, stop, or chat returns `503 server_busy`. Wait for the active request or close its client connection before retrying. An unknown model returns `404 model_not_found`, and a failed launch or readiness timeout returns `503 backend_start_failed`. Neither falls back to another model. A disconnect closes the upstream HTTP request without replay; this does not prove that the engine stopped computing.

The raw inference API listens only on IPv4 loopback and does not authenticate clients. Do not proxy it directly to the network. For a temporary authenticated HTTPS endpoint on a private LAN and a loopback-only browser chat, see the [LAN demo](demo/README.md). Operator commands use a separate Unix socket in the server's private temporary directory. If the socket path is too long, set `TMPDIR` to a shorter temporary directory you trust. Graceful shutdown stops the owned child; forced termination, crash recovery, and GPU memory measurement are outside this MVP.

## Add an installed Ollama model

Use an existing `ollama` executable (tested with `0.31.1`) and an installed local library model, such as `gemma3:1b`. The server starts a dedicated loopback daemon. It does not use or stop an existing Ollama app or daemon.

**Use this backend only on a host where you trust other local processes.** The private Unix socket restricts access to the Local LLM operator commands. Ollama's native loopback API does not authenticate local callers; a local process can call it directly and unload the model or interfere with inference. Do not expose that port through a proxy or use it as an operator-only boundary.

1. Copy [the two-backend example](ollama.example.json) outside the repository. Set `gemma.executable` and `gemma.modelStore` under `models` to absolute paths. The default Ollama store is usually `$HOME/.ollama/models`; enter the full path, not `$HOME` or `~`. Fill in the Ripple paths, or remove `ripple` from `models` to serve only Ollama.
2. If the Local LLM server is already running, stop it with Ctrl-C before changing the configuration. Start it with the same `serve` command above and point the client at the emitted `url`. The model list includes `gemma` (and `ripple` if configured). Change both `model="ripple"` values in the client example to `model="gemma"` to send requests to Ollama. Choosing a model does not change the URL.
3. In a second terminal at the repository root, set `CONTROL_SOCKET` to the new `controlSocket` value. To load Gemma before sending a request, run `python3.13 local-llm/server.py start "$CONTROL_SOCKET" gemma`. It prints the daemon PID. To unload Gemma and stop only the owned daemon, run `python3.13 local-llm/server.py stop "$CONTROL_SOCKET"`. The command confirms unload and prints the stopped PID. The public server remains available. If it reports `Ollama unload was not confirmed. Retry stop.`, it does not terminate a still-running daemon. Retry `stop` to check the running-model inventory again. Ctrl-C in the server terminal still cleans up the owned daemon during final shutdown.

The server stages one manifest in a temporary directory, links to the installed blob files, and disables cloud features and pruning. If the installed model sets a different `num_ctx`, the server adjusts only the staged parameters so that chat uses `contextSize`. The installed store is not edited. A missing model, missing blob, or remote manifest returns `404 model_unavailable`. Check `modelStore` and the installed tag before retrying. The public API and operator commands do not pull, delete, or substitute models. Selecting a different backend first requires a successful stop of the current one.

## Attach to LM Studio or llmster

Use an existing LM Studio Desktop or headless `llmster` installation with the [native REST v1 API](https://lmstudio.ai/docs/developer/rest) (introduced in LM Studio 0.4.0) and an installed chat model. This adapter does not start or stop LM Studio itself.

1. Start the LM Studio API server on IPv4 loopback in the app's Developer tab, or run `lms server start --bind 127.0.0.1 --port 1234` against your already running installation. Use a different port from the Local LLM server. Disable [Just-In-Time model loading and Auto-Evict](https://lmstudio.ai/docs/developer/core/ttl-and-auto-evict) so the app does not load or swap models around the adapter. Do not load, unload, or replace the target model from the app or another client while this adapter manages it.
2. Copy [the LM Studio example](lm-studio.example.json) outside the repository. Set `studio.serverPort` to the LM Studio API port and `studio.model` to the exact `key` of an installed `llm` entry from [LM Studio's `GET /api/v1/models`](https://lmstudio.ai/docs/developer/rest/list). Set `studio.contextSize` to a context length the model supports. If your LM Studio API requires authentication, add `"tokenFile": "/absolute/path/to/lm-studio-token"` to `studio` and put only the API token in that private file. The Local LLM server reads it at startup and sends it only to the configured LM Studio API. Do not put the token in the config, repository, or public client's API key. Fill in the Ripple paths, or remove `ripple` to use only LM Studio.
3. Run the same `serve` command with the new config. Use the emitted public `url` for both Ripple and LM Studio. In the streaming example above, select `model="studio"`. The server loads the configured model and checks the reported instance and context before forwarding the request. A missing model returns `404 model_unavailable`. If the target is already loaded in LM Studio outside this server, the request fails instead of taking ownership. To use the adapter, unload that existing target yourself first.
4. Optionally pre-load with `python3.13 local-llm/server.py start "$CONTROL_SOCKET" studio`. To release the load, run `python3.13 local-llm/server.py stop "$CONTROL_SOCKET"`. Both commands print `{"pid": null}` on success because the app is not a child process. The adapter unloads only the instance it loaded; it does not stop Desktop or `llmster`, unload other models, or change LM Studio settings. Switching to another profile or gracefully stopping the Local LLM server also releases that load.

If `stop` reports an unconfirmed unload, keep LM Studio running and retry `stop`; the server does not reuse the model while unload is unconfirmed. If the load response is lost or the reported instance changes, inspect LM Studio and release the target yourself if appropriate. The API does not expose a way to distinguish a replacement with the same model key, instance ID, and context. Stop the Local LLM server before restarting LM Studio, and do not rely on it to recover ownership after a crash.

## Add a local MLX-LM model

**Experimental on Apple silicon.** The fixture tests do not load model weights. A live test with the installed Qwen3-Coder-30B-A3B-Instruct MLX 8-bit checkpoint and bundled MLX-LM `0.31.4.dev132` ended without a result around the time the test Mac rebooted. The cause was not established. Do not retry that combination until the reboot has been investigated.

1. Copy [the MLX example](mlx.example.json) outside the repository. Set `qwen-mlx.executable` to an absolute path to Python with MLX-LM installed, and `qwen-mlx.artifact` to the absolute path of a trusted local MLX checkpoint directory. The worker uses the MLX-LM 0.31 server's CLI and request handler, with a private Unix listener instead of a second TCP port. It sets Hugging Face offline mode, does not enable remote code, and does not start or configure LM Studio. The model uses its own context settings; omit `contextSize`.
2. Run the same `serve` command with the new config. Use the emitted `url` and select `qwen-mlx` in the OpenAI streaming example above. The first request will start the worker and wait for a one-token readiness completion from the exact selected model. A failed launch or load returns `503 backend_start_failed`, without selecting a different model.
3. To load the model before sending a request, set `CONTROL_SOCKET` to the emitted `controlSocket` value and run `python3.13 local-llm/server.py start "$CONTROL_SOCKET" qwen-mlx`. It prints the worker PID when the model is ready. Run `python3.13 local-llm/server.py stop "$CONTROL_SOCKET"` to stop and reap that worker. The public URL stays available. A graceful server shutdown also stops the worker.

## Verification

Run the deterministic tests without installed backends or model weights:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_server.py
```

**Observed on Darwin ARM64:** The Python 3.13.13 server ran llama.cpp `b12597` with `Ripple-65B-Preview-Q4_K_M.gguf`. The external test client was the official OpenAI Node SDK 7.59.0. Both SHA-256 values matched the [PR #41 runtime and artifact record](lifecycle.md#approved-managed-ripple-smoke-on-darwin-arm64). This run used target-only mode, one slot, a 2,048-token context, and at most 96 output tokens per request.

The SDK listed `ripple`, completed a non-streaming request that cold-started Ripple, and completed a separate streaming request (39 chunks, including a finish reason). The operator stopped the backend, and a PID probe confirmed it had exited. The operator then started a different PID. The same SDK client completed another non-streaming request without changing its base URL. Teardown verified that the application and restarted backend exited. The fixture suite, not this live run, verified upstream closure on disconnect and SSE `[DONE]` forwarding.

**Ollama on Darwin ARM64:** The same Python version and external OpenAI SDK listed both configured names, then streamed a Gemma reply through the public URL (three chunks, including a finish reason). The dedicated daemon reported Ollama `0.31.1`, a 2,048-token context, and the installed `gemma3:1b` manifest SHA-256 `97558784bdc9175075a72655bf360b15da17df6b3b9e5182af9f8c0c8e58ba7c`. The operator stop confirmed unload and the daemon PID was gone. The original store's paths and file metadata were unchanged, and the five referenced blob hashes matched before and after the test. This run loaded Gemma only; fixtures verified switching requests between the backends.

**LM Studio fixture:** The public endpoint forwarded SSE frames and `[DONE]` from a local fake LM Studio server on the same address as the Ripple fixture. The tests cover authenticated access, missing models, an incompatible context, and targeted unload that preserves unrelated loads and detected replacements. No real LM Studio installation, model, or SDK client was tested for this integration.

**MLX-LM fixture:** A weightless runtime checks that the public URL serves the configured alias, forwards the stream through `[DONE]`, and stays available when switching to Ripple. The operator tests check start, stop, process exit, and restart. A failed model load does not fall back. Live MLX inference and release are not yet verified.
