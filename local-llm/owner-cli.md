# Validate and inspect a Local LLM owner catalog

This guide describes the existing T04 tools. They are not required client interfaces or approval gates for the [current server](server-scope.md).

T04 ([#19](https://github.com/dragoscirjan/nixos-config/issues/19)) adds a Python 3.13 CLI and catalog validator. It does not install runtimes, fetch models, open a listener, or execute inference. No real profile is certified here. The CLI and JSON envelope are provisional until the owner-client protocol decision [D03](decisions-and-evidence.md).

## Try it without a model or launcher

From the repository root, use the existing Python environment. The fixture contains invented artifacts, provider IDs and limits. It is not a production catalog or a set of approved safety limits.

```sh
cd local-llm
catalog=tests/fixtures/owner-catalog-v1.json
python -B -m owner.cli --catalog "$catalog" validate
python -B -m owner.cli --catalog "$catalog" profiles
python -B -m owner.cli --catalog "$catalog" profile fixture
python -B -m owner.cli --catalog "$catalog" providers
python -B -m owner.cli --catalog "$catalog" provider fixture-provider
python -B -m owner.cli --catalog "$catalog" status fixture
python -B -m owner.cli --catalog "$catalog" diagnose fixture
```

`profile`, `status`, `diagnose`, `check-feature`, `start`, `switch` and `stop` take an explicit alias or an exact `id@sha256:<digest>` pin. A bare profile ID is not a default and does not select the newest revision. There is no fallback to another profile, Qwen, or a cloud provider. `check-feature` also takes a capability name, such as `tools`, and only accepts unconditional support on an enabled, certified profile. This is a catalog check, not an inference test.

Commands return one JSON object. Success exits `0`; errors exit `1` and use the same envelope as the in-process dispatcher. `--help` is plain text.

```json
{"schema_version":1,"ok":true,"result":{"valid":true}}
```

```json
{"schema_version":1,"ok":false,"error":{"code":"profile_unqualified","message":"The selected revision is not enabled and certified.","retryable":false}}
```

Use the error `code`, not the text, for automation. Common failures include `invalid_catalog`, `invalid_request`, `unknown_profile`, `unknown_provider`, `profile_unqualified`, `unsupported_feature`, `unauthenticated`, `forbidden`, `provider_unavailable`, `resource_conflict`, `deadline_exceeded`, `backend_failure` and `admission_denied`.

## Author and revise a catalog

The [synthetic fixture](tests/fixtures/owner-catalog-v1.json) is a complete example. Use a UTF-8 JSON object (up to 1 MiB) with `schema_version: 1`, `providers`, `profiles` and `aliases`. Unknown fields and duplicate JSON keys are errors. Keep the catalog owner-controlled; validation checks structure and compatibility against the declared bindings, not whether evidence is genuine or whether files, runtimes or services match the declarations.

- **Providers:** declare a kind, opaque endpoint and secret references, and authorized bindings. Each binding pins a resource ID, ownership, runtime tuple and permitted modes. For a managed-provider launcher binding, record the trusted llamactl inventory's positive integer `id` as decimal text, for example `"17"`, without leading zeros. Do not use the instance name. An attached OpenAI-compatible provider cannot claim management authority. Observations from other providers need their downstream adapters.
- **Profiles:** pin the exact target revision, manifest, file or shard checksums, quantization/conversion reference, tokenizer and template/parser/stops digests. Match a provider binding's adapter, application, engine build, platform and mode. Mode is `target-only`, `native-mtp`, `dflash2`, or `offload`; optional acceleration requires a provenance reference and mode parameters. A DFlash2 draft pins its own artifact and must match the declared target manifest and tokenizer.
- **Limits and policy:** declare context/output bounds, startup/request/queue/release deadlines in milliseconds, one generation, memory reservation in bytes and policy/test references. Storage, endpoint and secret fields use opaque IDs, not paths, URLs or literal credentials. The policy must be private, local-only and no-fallback. Keep referenced policy and evidence records immutable; rotate the reference when the underlying record changes.
- **Qualification:** use `certified`, `experimental`, `source-supported` or `unsupported`. Certified and source-supported profiles require evidence references. A feature must be declared separately; `supported` requires certification and feature-specific evidence. `unqualified` and `unsupported` do not allow that feature. Discovery never implies permission to launch.
- **Revisions and aliases:** compute a revision with `owner.profiles.profile_revision(profile, provider)`. It hashes the profile without `revision`, the provider without its list of bindings, and the selected resource binding as compact, sorted-key, ASCII JSON under `profile`, `provider` and `binding`. Add the resulting `sha256:…` to the profile, then point the alias at its full pin. To keep the old pin resolvable, retain the old profile, provider identity and selected binding unchanged. For changed runtime, modes or launcher instance, add a binding with a new `resource_id` and seal a new profile against it. If the provider identity changes, use a new provider ID. Provider IDs and non-null `launcher_instance_id` values must remain unique across the full catalog, including retained bindings.

## Observe a previously provisioned launcher

Offline commands never connect to anything. `status` and `diagnose` accept an explicit `--observe` flag for a managed binding with a recorded llamactl instance ID. Use it only with an owner-provisioned, trusted loopback `llamactl v0.23.1` and separately authorized access. Set `LOCAL_LLM_LLAMACTL_PORT` to its port and provision `LOCAL_LLM_LLAMACTL_MANAGEMENT_KEY` in the process environment via your secret-delivery mechanism. Do not write the key in the catalog or command line. The observer uses only `127.0.0.1`, fixed GET routes and the management bearer credential; it does not follow redirects or pass through remote values other than the allowed state names. The version check is not process attestation.

Both GETs share one two-second deadline. A timeout returns retryable `deadline_exceeded`; a truncated fixed-length body or malformed inventory returns `backend_failure`, not `absent`. `launcher_state` is only inventory state. Even `running` does not prove that the declared revision is loaded or the model is ready. `actual_execution` stays `null` until a later adapter verifies it. The standalone CLI does not send launcher writes. A trusted controller can supply the [T05 lifecycle guard](lifecycle.md#t05-integrate-the-host-lifecycle-guard) to `owner.cli.dispatch` or `owner.cli.main` for `start`, `switch` and `stop`. Without this binding, lifecycle commands fail closed. Do not enable raw management writes or unguarded launcher autoload.

## Check the contract without live access

From the repository root:

```sh
python -B -m unittest discover -s local-llm/tests -p test_owner.py
cd local-llm
python -B -m unittest owner.test_launcher
```

### T04 fixture evidence

Python `3.13.13`; frozen fixture JSON SHA-256 `27e93fa8c4a3fd2146e649c4b1ca8e2125311c977a2c9ab63295dd40735c9bfb`. No real model or runtime tuple was tested. Launcher tests simulated the `v0.23.1` management responses on an isolated loopback port.

| Acceptance IDs | Expected and observed in the fixture tests | Still open |
|---|---|---|
| `A01/A02/A04` | Explicit alias or pin resolves; a revision change gets a new pin; status does not report a configured profile as ready. | One-address inference and native readiness. |
| `A03/A05/A07` | Undeclared, unqualified and conditional features fail closed; incompatible runtime, mode, draft and invalid limits are rejected. | Streaming and tool fidelity, runtime limit enforcement. |
| `A08/A09` | Unknown identity stays null; cloud/Qwen fallback policy entries are rejected; changing an alias does not retarget an existing pin. | Actual execution identity and end-to-end non-substitution. |
| `A21/A22` | No raw lifecycle writes; launcher denials and malformed responses return safe codes; private reference fields are omitted. | Authenticated controller, remote authorization, provider data handling. |

These are partial results, not acceptance passes. Live work needs downstream integration and separate approval.
