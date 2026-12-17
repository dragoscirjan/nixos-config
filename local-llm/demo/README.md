# Try the authenticated LAN API and local chat

This foreground demo runs the Local LLM server behind a TLS gateway and opens a separate browser chat for diagnosis. The only LAN routes are `GET /v1/models` and `POST /v1/chat/completions`. The raw server and browser chat stay on loopback; the operator socket is not forwarded. This is not a system service, a Tailscale configuration, or a public endpoint.

## Start the demo

Use Python 3.13, Node.js 24, and an already installed backend and model. Prepare a [model configuration](../run-server.md#start-the-server-and-send-a-request) outside the checkout. For an Ollama-only demo, copy the [Ollama example](../ollama.example.json), remove `ripple`, set the absolute executable and model-store paths, and keep `gemma` as the alias. Replace the model tag if you want to use a different installed model. The launcher does not edit your config or fetch weights.

Provide a PEM TLS certificate and private key. The certificate must cover `127.0.0.1` and the LAN IP if enabled. Trust its issuing CA on each client before using the endpoint. Share only the public CA certificate, never the CA or server private key. Keep the keys and TLS files outside Git.

From the repository root, replace the example IP and subnet with the Mac's private IPv4 address and subnet. Omit both `--lan-*` options for a loopback-only run. Use a private working directory for the startup key:

```sh
umask 077
DEMO_STATE="$HOME/.local/state/local-llm-demo"
mkdir -p "$DEMO_STATE"
TMPDIR=/tmp python3.13 local-llm/demo/run.py "$HOME/.config/local-llm/models.json" \
  --chat-model gemma \
  --tls-cert "$DEMO_STATE/server.crt" --tls-key "$DEMO_STATE/server.key" \
  --api-key-file "$DEMO_STATE/api-key" \
  --lan-address 192.168.1.20 --lan-subnet 192.168.1.0/24
```

The first line reports `loopbackApi`, `lanApi`, `chat`, the key's file path, and the private control socket. It does not print the key. If those ports are in use, pass `--gateway-port` or `--chat-port`. Open the `chat` address on the server Mac. The chat needs no key and uses the alias passed to `--chat-model`. The API can select any configured alias.

## Send a request

On the Mac, use the loopback API first. The example assumes `ca.crt` is the public CA certificate supplied with your TLS setup:

```sh
DEMO_STATE="$HOME/.local/state/local-llm-demo"
read -r LOCAL_LLM_KEY < "$DEMO_STATE/api-key" &&
  printf 'Authorization: Bearer %s\n' "$LOCAL_LLM_KEY" |
  curl -sS --fail-with-body --cacert "$DEMO_STATE/ca.crt" \
    -H @- -H 'Content-Type: application/json' \
    -d '{"model":"gemma","messages":[{"role":"user","content":"Hello!"}],"max_tokens":32}' \
    https://127.0.0.1:8443/v1/chat/completions
unset LOCAL_LLM_KEY
```

The response contains the model's reply in `choices[0].message.content`. To repeat the check from a second device, use the reported `lanApi` address, trust the same public CA, and transfer the key privately. Do not send the key in chat or put it in a URL. An existing SSH connection can forward the loopback gateway and chat ports; the launcher does not enable Remote Login or establish the tunnel. Do not forward the LAN listener from your router.

- **Certificate error:** Verify the client is using the correct public CA and an address covered by the certificate. Do not disable certificate checks.
- **`401 invalid_api_key`:** Read the key from the current run. Each start creates a different key.
- **`404 model_not_found`:** Check the `models` keys in your JSON. Use the alias, not the backend's installed filename or tag.
- **Backend error:** See [the server troubleshooting guide](../run-server.md#stop-or-restart-the-backend-without-changing-the-url) and the terminal running the demo.

Press **Ctrl+C** in that terminal to stop the owned services and remove the key. Restart after config changes. If a crash left a key file behind, first confirm the old gateway has stopped, then choose a new key path for the next run.

## Checks and limits

The deterministic demo checks need Node.js and OpenSSL but no installed backend or model weights:

```sh
python3.13 -B -m unittest discover -s local-llm/tests -p test_demo.py
```

Before the demo was added to the checkout, its temporary predecessor served `gemma3:1b` via Ollama on a Darwin ARM64 Mac. OpenAI Node SDK 7.59.0 listed `gemma`, received non-streaming and streaming replies (including a finish reason), and got `404 model_not_found` for an unknown alias. The API rejected a missing key, and the LAN listener did not serve the browser chat. The operator also received a greeting with `curl` at the loopback and LAN IP addresses. The record does not establish a second-device connection. Tailscale, SSH end to end, and live upstream disconnect behavior were not verified in this run. The deterministic gateway fixture checks upstream connection closure, not whether the engine stops computing.
