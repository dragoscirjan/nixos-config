# Observe native provider load and release on the Mac

**Status: exclusive load/release and streaming cancellation were observed on the Mac M5 for each provider.** Controlled failures to verify release blocked replacements. See the [Mac results](evidence/mac-m5-launcher-and-provider.md). These results do not establish shared ownership, independent memory reclamation, C1 certification or D07 approval.

The opt-in `tests/provider_probe.py` CLI observes installed-model load and release. It can also request and disconnect a short stream, or test a sequential replacement in a separate run. It never installs an application, pulls a model, edits provider configuration, stops a daemon or chooses a fallback. The separate [launcher probe](lifecycle.md) remains weightless.

## Preconditions and authority

Before using `--execute`, the owner must approve the provider, exact installed model/variant, memory budget and exclusive test window. Use already provisioned native applications and engines. Do not enter an environment that fetches/builds missing packages as an inspection shortcut.

- Run locally on the approved Mac. Only explicit loopback HTTP/HTTPS origins are accepted; proxies, redirects, URL credentials and remote origins are rejected.
- Reserve an exclusive provider test window with no other client loading or changing models. This is an operator assertion, not an OS sandbox, lock or proof against another actor.
- The provider must have **no resident model allocations** at the initial inventory check. If it does, the probe refuses; it does not evict or unload them. The owner must arrange an appropriate test window rather than have the agent stop unrelated work.
- Empty provider inventory does not mean the Mac has enough free memory. Approve actual host headroom before loading; the requested 512-token context does not reduce weight size.
- The selected model must already appear in the native inventory. Select its exact native key/tag; do not replace a required model or quantization to hide failure.
- Before Ollama testing, disable cloud features in the already configured provider and verify that state. `--local-only-provider` records the operator's confirmation; it does not change or independently verify server configuration. Supply the exact approved digest from the installed-model inventory.
- If authentication is enabled, use an existing private plain-token file through `--token-file`. The file must be regular, owner-private, at most 4 KiB and outside the Nix store. Never put the token value in argv, Git, Nix expressions or a shared report. The probe does not discover or read application credential stores.

These prerequisites allow a bounded qualification operation, not production use. This probe intentionally does not exercise model-only ownership inside a shared, concurrently controlled provider. Before/after snapshots alone cannot establish such ownership; that mode remains unqualified.

## Check the contract code without native applications

From the repository root, using the already available qualification Python:

```bash
python3 -B -m unittest discover -s local-llm/tests -p 'test_*.py'
```

The provider tests talk to first-party loopback HTTP doubles through the CLI. They cover actual load/unload requests, delayed or refused release, wrong model/handle attribution, pre-existing allocations, digest mismatch, retention observations, effective context, redirects, malformed inventories and private credential references. They do not launch a real provider or load model weights.

## LM Studio / llmster observation

Set `APPROVED_LM_STUDIO_MODEL_KEY` to the exact installed key and `LM_API_TOKEN_FILE` to the existing private token-file path. Confirm the actual loopback port; the example uses the common port 1234.

With owner-approved execution and the preconditions above, run:

```bash
python3 -B local-llm/tests/provider_probe.py \
  --provider lmstudio --url http://127.0.0.1:1234 \
  --model "$APPROVED_LM_STUDIO_MODEL_KEY" \
  --token-file "$LM_API_TOKEN_FILE" \
  --execute --exclusive-test-window
```

Omit `--token-file` only when the approved native server intentionally requires no token. The probe lists native models, refuses pre-existing loaded instances, requests load with `context_length: 512` and `echo_load_config: true`, then matches the returned instance handle to the selected model's inventory entry before authorizing unload. It waits for inventory removal. A mismatched effective context is reported as failure after releasing the confirmed owned allocation. An uncertain model/handle never authorizes a guessed unload.

## Ollama observation

Set `APPROVED_OLLAMA_MODEL` to the exact installed canonical tag and `APPROVED_OLLAMA_DIGEST` to its recorded approved digest. Confirm the actual loopback port and local-only configuration; the example uses 11434.

```bash
python3 -B local-llm/tests/provider_probe.py \
  --provider ollama --url http://127.0.0.1:11434 \
  --model "$APPROVED_OLLAMA_MODEL" --expected-digest "$APPROVED_OLLAMA_DIGEST" \
  --local-only-provider --execute --exclusive-test-window
```

The probe checks `/api/tags`, refuses any resident `/api/ps` allocations, and preloads through an empty non-streaming `/api/generate` request with a requested 512-token context and 60-second retention. It verifies the selected model/digest in `/api/ps`, records provider-reported expiry/context/memory fields, requests `keep_alive: 0`, and waits for the digest to disappear. The daemon must remain available; no shutdown or process-stop operation is sent. Reported VRAM fields are not independent memory measurements.

## Observe a streaming cancellation

Use only a provider and exact model already approved for an exclusive run. Start a provider-side runtime log capture before you run the probe. For LM Studio, use `lms log stream --json --source runtime` and optionally the `server` source for the client-disconnect event. For an approved, test-owned Ollama server, capture its debug output. Do not restart an unrelated daemon just to collect logs.

Append `--cancel-stream` to the corresponding provider command above. The probe starts generation only after it verifies ownership and the 512-token context. It caps output at 256 tokens, closes the stream after the first non-final text, and allows up to two seconds for runtime logs before it requests unload. The JSON report brackets that window with `clientDisconnectedAt` and `releaseRequestedAt`. It never claims that the provider stopped based on a closed socket alone. Match a provider-side cancellation and slot-stop event to the request before calling cancellation verified. If the provider does not expose that evidence, report cancellation as unverified.

## Test the replacement guard separately

With separately approved installed inputs, append `--replacement-model <exact-key-or-tag>` to the base command. For Ollama also supply `--replacement-digest <approved-digest>`. The probe starts no replacement if the first release fails or its allocation is still reported after unload. It also refuses to load a replacement if that model is missing or the provider is not empty. This is a qualification-only observation, not a general admission controller. Do not combine this option with `--cancel-stream` or try to create a fault by stopping an unrelated daemon.

## Interpret results and preserve recovery authority

A successful run exits zero with `status: api-observation-passed-native-qualification-pending` and `releaseState: confirmed`. This records the observed HTTP operations; it is deliberately not a certification result.

A rejected operation, invalid inventory, mismatch or deadline exits nonzero. If `releaseState` is `unconfirmed`, treat the allocation as possibly resident. The report retains the known `ownedHandle` when ownership was verified; a merely returned LM Studio handle is recorded separately. Inspect the native provider before any retry or replacement load. Do not unload an ambiguous handle or assume a timeout freed memory. Cancellation, lost responses or interruption can also leave provider state uncertain.

On the supported Linux/macOS CLI, a scoped POSIX alarm bounds the whole observation, including slow response streams; socket timeouts alone are not treated as a wall-clock guarantee. The deadline defaults to 120 seconds and can be set with `--timeout-seconds` up to 300. The probe reserves part of that budget to recheck verified ownership, request unload, and check inventory. It does not unload an allocation it could not attribute. No failed generation, load, or unload is automatically replayed. Authentication values and provider error bodies are not printed. Review model identifiers and all output before sharing it; keep private endpoints, token files and application data out of public evidence.

For native acceptance, accompany the report with independently recorded application/daemon version, embedded engine/build, exact model/artifact/tokenizer/template identity, OS/hardware and permitted ownership mode. LM Studio's REST observations do not supply a complete engine-build inventory. Neither provider's inventory alone proves GPU release or ownership under concurrent external control.

Use the [Mac results](evidence/mac-m5-launcher-and-provider.md) as an example of what to record for [D07](adr-0001-launcher-boundary.md). Report the load/release checks, provider-side cancellation evidence, controlled failure evidence and shared-ownership limits separately.

## Protocol sources

Reviewed official interfaces: [LM Studio inventory](https://lmstudio.ai/docs/developer/rest/list), [load](https://lmstudio.ai/docs/developer/rest/load), [unload](https://lmstudio.ai/docs/developer/rest/unload); [Ollama running models](https://docs.ollama.com/api/ps), [generation/retention](https://docs.ollama.com/api/generate), [FAQ](https://docs.ollama.com/faq). These are moving documentation, not a substitute for testing the installed release.
