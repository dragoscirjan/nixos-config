# Build one OpenAI-compatible Local LLM server

This is the current Local LLM product scope for [initiative #15](https://github.com/dragoscirjan/nixos-config/issues/15). It supersedes the earlier platform, guard, and qualification requirements wherever they conflict. The old documents and merged code remain historical evidence and sources of reusable work, not prerequisites for this server. This scope does not change the rest of the NixOS configuration repository.

## What the server does

- Give a standard OpenAI-compatible client **one server address**. Implement `GET /v1/models` and `POST /v1/chat/completions`, including streaming. A client selects the model by name, not the backend or a second API address.
- Map each configured model name to a backend, a model or artifact, and backend settings. For example, `ripple-fast` and `ripple-long` can use the same local weights with different context settings. Do not silently use a different model, profile, backend or cloud API.
- Let the operator start and stop configured backends and load or unload configured models when the backend separates those operations. For inference, start or load the selected configuration if it is not already ready. Use the backend's normal launch and model-management interfaces. A backend may be a process or service behind the public server; it does not become a second client-facing product.
- Wait for readiness before serving inference. Return a clear error for an unknown model, unsupported option, failed launch, or unavailable backend. Forward incremental output and completion from the backend. On client disconnect, close the upstream request; do not claim the backend stopped computing unless it reports that behavior.
- Run with the account and permissions the operator chooses. Bind to loopback by default. Keep model assets and secrets outside the repository. Manage configured processes and models rather than killing unrelated processes or altering other applications' state.

Use the smallest implementation that can meet this contract. Ordinary startup timeouts, error reporting, and process cleanup are part of making start and stop work. A separate policy or guard layer is not.

## What is not required

- An agent harness, browser chat UI, tool execution, multi-user sharing, public hosting, or automatic fallback.
- `RuntimeGuard`, immutable runtime roots, signed approval records, host-wide admission, or a particular privilege level. Reuse earlier code only if it helps implement this smaller contract; do not weaken the old guard just to route around it.
- Nix packaging, daemon deployment, advanced model qualification, quantitative resource targets, or proving every backend works before the first endpoint ships. Nix remains an optional deployment follow-up.

## Deliver in this order

| Ticket | Current purpose |
|---|---|
| [#21](https://github.com/dragoscirjan/nixos-config/issues/21) | **First release slice:** one server starts and selects Ripple with llama.cpp, streams through the public OpenAI API to a regular client, and stops its backend. Use the already observed [Ripple smoke evidence](lifecycle.md#approved-managed-ripple-smoke-on-darwin-arm64) as a starting point, not proof the new server works. |
| [#23](https://github.com/dragoscirjan/nixos-config/issues/23), [#22](https://github.com/dragoscirjan/nixos-config/issues/22), [#42](https://github.com/dragoscirjan/nixos-config/issues/42) | Add Ollama, LM Studio, and a working MLX backend behind the **same** server address. The direct GLM engine-selection problem can be investigated for the MLX route; the old immutable-runtime qualification is parked. |
| [#28](https://github.com/dragoscirjan/nixos-config/issues/28), [#29](https://github.com/dragoscirjan/nixos-config/issues/29) | Validate the actual server with a normal client and write a short operator guide. Do not wait for optional packaging or model experiments. |
| [#25](https://github.com/dragoscirjan/nixos-config/issues/25), [#24](https://github.com/dragoscirjan/nixos-config/issues/24), [#26](https://github.com/dragoscirjan/nixos-config/issues/26), [#27](https://github.com/dragoscirjan/nixos-config/issues/27), [#30](https://github.com/dragoscirjan/nixos-config/issues/30) | Reuse the Ripple profile now; other model profiles, acceleration, Nix packaging, and sharing/UI are optional follow-ups. |

## Accept the first release slice

1. Start one application server from a small example configuration using an existing local Ripple artifact and llama.cpp installation. The public server, not a separately customized client, manages the backend.
2. From a standard OpenAI-compatible client, list the configured model and select it through the public address. Complete a non-streaming request and a separate streaming request. Record the exact tested backend and model configuration without publishing private paths or prompts.
3. Stop the configuration through the server's operator controls and verify that the server-owned backend exits or the configured resident model is unloaded as appropriate. Start it again without restarting the client or changing the server URL.
4. Test unknown model names, startup failure, and disconnect with deterministic fixtures. No silent fallback, replay, or hidden model substitution.
5. For each later backend, add its own start/load/stop evidence and a normal-client request through the same URL. Report unsupported behaviors as such; fixture tests are not a live inference result.

This scope change does not install software, download models, run a live test, apply system configuration, or declare the first release complete.
