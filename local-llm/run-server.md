# Run the Local LLM server with Ripple

Use one loopback URL to list and select configured models from a standard OpenAI client. For [#21](https://github.com/dragoscirjan/nixos-config/issues/21), the server manages a local llama.cpp process. It does not install llama.cpp, download weights, or need Nix packaging or the old guard.

## Start the server and send a request

1. Use Python 3.13 and an existing `llama-server` executable and Ripple GGUF. The server needs no third-party Python packages. Copy [the example configuration](ripple.example.json) to a file outside the repository. Replace both `/path/to/` values with the absolute paths on your machine. Keep `contextSize` at `2048` to match the tested profile. The server runs one llama.cpp slot, with no draft model configured.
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

The inference API listens only on IPv4 loopback and is accessible to other local processes. Do not expose it through a network proxy. Operator commands use a separate Unix socket in the server's private temporary directory. If the socket path is too long, set `TMPDIR` to a shorter temporary directory you trust. Graceful shutdown stops the owned child; forced termination, crash recovery, and GPU memory measurement are outside this MVP.

## Verification

Run the deterministic tests without llama.cpp or weights:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_server.py
```

**Observed on Darwin ARM64:** The Python 3.13.13 server ran llama.cpp `b12597` with `Ripple-65B-Preview-Q4_K_M.gguf`. The external test client was the official OpenAI Node SDK 7.59.0. Both SHA-256 values matched the [PR #41 runtime and artifact record](lifecycle.md#approved-managed-ripple-smoke-on-darwin-arm64). This run used target-only mode, one slot, a 2,048-token context, and at most 96 output tokens per request.

The SDK listed `ripple`, completed a non-streaming request that cold-started Ripple, and completed a separate streaming request (39 chunks, including a finish reason). The operator stopped the backend, and a PID probe confirmed it had exited. The operator then started a different PID. The same SDK client completed another non-streaming request without changing its base URL. Teardown verified that the application and restarted backend exited. The fixture suite, not this live run, verified upstream closure on disconnect and SSE `[DONE]` forwarding.
