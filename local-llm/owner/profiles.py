"""Versioned owner catalog. Validation is not runtime qualification."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path


MAX_JSON_BYTES = 2**20
SCHEMA_VERSION = 1
FEATURES = (
    "text_chat",
    "streaming",
    "tools",
    "cancellation",
    "reasoning_separation",
    "images",
    "structured_output",
    "responses_api",
    "anthropic_api",
    "embeddings",
    "batching",
    "usage_accuracy",
)
TIERS = {"certified", "experimental", "source-supported", "unsupported"}
MODES = {"target-only", "native-mtp", "dflash2", "offload"}
OWNERSHIP = {"managed-provider", "attached-provider", "managed-model"}
PROVIDERS = {
    "llmstudio",
    "ollama",
    "llama.cpp",
    "omlx",
    "mlx-lm",
    "mlx-vlm",
    "openai-compatible",
}
LAUNCHER_VERSION = "v0.23.1"
MAX_LAUNCHER_ID = 2**63 - 1
REF = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,95}")
PUBLISHER_REPO = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}"
)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
JsonObject = dict[str, object]


class OwnerError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def _invalid(field: str) -> OwnerError:
    # Callers pass schema labels only, not input keys, values or file paths.
    return OwnerError("invalid_catalog", f"Invalid catalog field: {field}.")


def _unique_object(pairs: list[tuple[str, object]]) -> JsonObject:
    result: JsonObject = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate member")
        result[key] = value
    return result


def _nonfinite(_: str) -> object:
    raise ValueError("non-finite JSON number")


def decode_json(data: bytes) -> object:
    if len(data) > MAX_JSON_BYTES:
        raise ValueError("JSON size limit exceeded")
    try:
        return json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_nonfinite,
        )
    except RecursionError:
        raise ValueError("JSON nesting limit exceeded") from None


def _canonical(value: JsonObject) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")


def profile_revision(profile: JsonObject, provider: JsonObject) -> str:
    """Digest the execution contract, including its provider binding."""
    content = {key: value for key, value in profile.items() if key != "revision"}
    execution = _object(profile.get("execution"), "profile execution")
    binding = _binding(provider, execution.get("resource_id"))
    identity = {key: value for key, value in provider.items() if key != "bindings"}
    return (
        "sha256:"
        + hashlib.sha256(
            _canonical({"profile": content, "provider": identity, "binding": binding})
        ).hexdigest()
    )


def _object(value: object, field: str, fields: str | None = None) -> JsonObject:
    if not isinstance(value, dict) or (
        fields is not None and value.keys() != set(fields.split())
    ):
        raise _invalid(field)
    return value


def _list(value: object, field: str) -> list[object]:
    if not isinstance(value, list):
        raise _invalid(field)
    return value


def _match(value: object, pattern: re.Pattern[str], field: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise _invalid(field)
    return value


def _choice(value: object, allowed: set[str], field: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _invalid(field)
    return value


def _number(value: object, field: str, maximum: int, minimum: int = 1) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise _invalid(field)
    return value


def _refs(row: JsonObject, fields: str) -> None:
    for key in fields.split():
        _match(row[key], REF, key)


def _labels(row: JsonObject, fields: str) -> None:
    for key in fields.split():
        _match(row[key], LABEL, key)


def _artifact(value: object, field: str) -> JsonObject:
    row = _object(
        value,
        field,
        "repository revision manifest files quantization conversion_ref tokenizer",
    )
    _match(row["repository"], PUBLISHER_REPO, field)
    _match(row["revision"], re.compile(r"[0-9a-f]{40}|sha256:[0-9a-f]{64}"), field)
    for key in ("manifest", "tokenizer"):
        _match(row[key], DIGEST, field)
    _labels(row, "quantization")
    _refs(row, "conversion_ref")
    files = _object(row["files"], field)
    if not files:
        raise _invalid(field)
    for key, digest in files.items():
        _match(key, REF, field)
        _match(digest, DIGEST, field)
    return row


def _runtime(value: object, field: str) -> JsonObject:
    row = _object(
        value, field, "adapter_version application_version engine_build platform"
    )
    for key in ("adapter_version", "application_version", "engine_build"):
        label = _match(row[key], LABEL, key)
        if label.lower() in {
            "latest",
            "unknown",
            "unversioned",
            "main",
            "master",
            "head",
        }:
            raise _invalid(key)
    _choice(row["platform"], {"aarch64-darwin", "x86_64-linux"}, field)
    return row


def _provider(value: object) -> tuple[str, JsonObject]:
    row = _object(value, "provider", "id kind endpoint_ref secret_ref bindings")
    provider_id = _match(row["id"], REF, "provider id")
    kind = _choice(row["kind"], PROVIDERS, "provider kind")
    _refs(row, "endpoint_ref secret_ref")
    bindings = _list(row["bindings"], "provider bindings")
    if not bindings:
        raise _invalid("provider bindings")
    resources: set[str] = set()
    for value in bindings:
        binding = _object(
            value,
            "provider binding",
            "resource_id ownership runtime modes launcher_instance_id",
        )
        resource_id = _match(binding["resource_id"], REF, "resource id")
        if resource_id in resources:
            raise _invalid("duplicate resource id")
        resources.add(resource_id)
        ownership = _choice(binding["ownership"], OWNERSHIP, "ownership")
        if kind == "openai-compatible" and ownership != "attached-provider":
            raise _invalid("ownership for HTTP provider")
        _runtime(binding["runtime"], "binding runtime")
        modes = _list(binding["modes"], "binding modes")
        choices = {_choice(mode, MODES, "binding mode") for mode in modes}
        if not choices or len(choices) != len(modes):
            raise _invalid("binding modes")
        instance = binding["launcher_instance_id"]
        if instance is not None:
            # Native shared applications are externally managed under ADR 0001.
            if ownership != "managed-provider" or kind in {"llmstudio", "ollama"}:
                raise _invalid("launcher binding ownership")
            if (
                not isinstance(instance, str)
                or not re.fullmatch(r"[1-9][0-9]{0,18}", instance)
                or int(instance) > MAX_LAUNCHER_ID
            ):
                raise _invalid("launcher instance id")
    return provider_id, row


def _binding(provider: JsonObject, resource_id: object) -> JsonObject:
    for value in _list(provider["bindings"], "provider bindings"):
        binding = _object(value, "provider binding")
        if binding.get("resource_id") == resource_id:
            return binding
    raise _invalid("unknown execution resource")


def _limits(value: object) -> tuple[int, int]:
    row = _object(
        value,
        "limits",
        "context_tokens output_tokens startup_ms request_ms queue_ms release_ms generation_concurrency memory_bytes policy_ref test_ref",
    )
    context = _number(row["context_tokens"], "context tokens", 2**31 - 1, 2)
    _number(row["output_tokens"], "output tokens", context - 1)
    startup_ms = _number(row["startup_ms"], "startup_ms", 2**31 - 1)
    _number(row["request_ms"], "request_ms", 2**31 - 1)
    release_ms = _number(row["release_ms"], "release_ms", 2**31 - 1)
    _number(row["queue_ms"], "queue_ms", 2**31 - 1, 0)
    _number(row["generation_concurrency"], "generation concurrency", 1)
    _number(row["memory_bytes"], "memory bytes", 2**63 - 1)
    _refs(row, "policy_ref test_ref")
    return startup_ms, release_ms


def _qualification(value: object, enabled: bool) -> str:
    row = _object(value, "qualification", "tier evidence_ref")
    tier = _choice(row["tier"], TIERS, "qualification tier")
    if tier in {"certified", "source-supported"} or row["evidence_ref"] is not None:
        _refs(row, "evidence_ref")
    if tier == "unsupported" and enabled:
        raise _invalid("enabled unsupported profile")
    return tier


def _capabilities(value: object, tier: str) -> None:
    row = _object(value, "capabilities", " ".join(FEATURES))
    for entry in row.values():
        feature = _object(entry, "capability", "state condition_ref evidence_ref")
        state = _choice(
            feature["state"],
            {"supported", "unsupported", "unqualified"},
            "capability state",
        )
        if state == "supported":
            if tier != "certified":
                raise _invalid("support without certification")
            _refs(feature, "evidence_ref")
        elif feature["evidence_ref"] is not None:
            _refs(feature, "evidence_ref")
        if feature["condition_ref"] is not None:
            _refs(feature, "condition_ref")


def _format(value: object) -> None:
    row = _object(value, "format", "template parser stops")
    for key in ("template", "parser", "stops"):
        _match(row[key], DIGEST, "format digest")


def _mode(value: object, target: JsonObject) -> str:
    row = _object(value, "mode", "kind evidence_ref draft parameters")
    mode = _choice(row["kind"], MODES, "execution mode")
    if mode != "target-only" or row["evidence_ref"] is not None:
        _refs(row, "evidence_ref")
    if mode == "dflash2":
        draft = _object(row["draft"], "draft", "artifact target_manifest")
        artifact = _artifact(draft["artifact"], "draft artifact")
        if (
            draft["target_manifest"] != target["manifest"]
            or artifact["manifest"] == target["manifest"]
            or artifact["tokenizer"] != target["tokenizer"]
        ):
            raise _invalid("draft target or tokenizer binding")
    elif row["draft"] is not None:
        raise _invalid("unexpected draft")
    params = _object(
        row["parameters"],
        "mode parameters",
        {
            "target-only": "",
            "native-mtp": "depth",
            "dflash2": "block_tokens",
            "offload": "resident_bytes",
        }[mode],
    )
    for key, number in params.items():
        _number(
            number,
            "mode parameter",
            2**63 - 1 if key == "resident_bytes" else 2**31 - 1,
        )
    return mode


@dataclass(frozen=True, slots=True)
class Profile:
    id: str
    revision: str
    provider_id: str
    provider_kind: str
    resource_id: str
    launcher_instance_id: str | None
    tier: str
    enabled: bool
    ownership: str
    startup_ms: int
    release_ms: int
    _encoded: bytes

    @property
    def pin(self) -> str:
        return f"{self.id}@{self.revision}"

    def describe(self) -> JsonObject:
        # A fresh projection; consumers cannot mutate the pinned record.
        row: JsonObject = json.loads(self._encoded)
        return {
            key: row[key]
            for key in (
                "id",
                "revision",
                "schema_version",
                "enabled",
                "target",
                "format",
                "execution",
                "mode",
                "limits",
                "capabilities",
                "qualification",
            )
        } | {"pin": self.pin, "readiness": "unknown", "actual_execution": None}

    def generation_limits(self) -> tuple[int, int, int]:
        """Return context tokens, output tokens and request milliseconds."""
        row: JsonObject = json.loads(self._encoded)
        limits = _object(row["limits"], "limits")
        return (
            _number(limits["context_tokens"], "context tokens", 2**31 - 1, 2),
            _number(limits["output_tokens"], "output tokens", 2**31 - 1),
            _number(limits["request_ms"], "request milliseconds", 2**31 - 1),
        )

    def require_launchable(self) -> None:
        if not self.enabled or self.tier != "certified":
            raise OwnerError(
                "profile_unqualified",
                "The selected revision is not enabled and certified.",
            )

    def require_feature(self, name: str) -> None:
        self.require_launchable()
        row: JsonObject = json.loads(self._encoded)
        capabilities = _object(row["capabilities"], "capabilities")
        feature = (
            _object(capabilities[name], "capability") if name in capabilities else {}
        )
        if (
            feature.get("state") != "supported"
            or feature.get("condition_ref") is not None
        ):
            # This catalog cannot evaluate provider-specific conditions.
            raise OwnerError(
                "unsupported_feature",
                "The selected revision does not certify unconditional use of the requested feature.",
            )


def _profile(value: object, providers: dict[str, JsonObject]) -> Profile:
    row = _object(
        value,
        "profile",
        "id revision schema_version enabled target format execution mode limits capabilities qualification storage policy",
    )
    profile_id = _match(row["id"], REF, "profile id")
    revision = _match(row["revision"], DIGEST, "profile revision")
    _number(
        row["schema_version"], "profile schema version", SCHEMA_VERSION, SCHEMA_VERSION
    )
    enabled = row["enabled"]
    if not isinstance(enabled, bool):
        raise _invalid("profile enabled")
    target = _artifact(row["target"], "target artifact")
    _format(row["format"])
    mode = _mode(row["mode"], target)
    execution = _object(
        row["execution"], "execution", "provider_id resource_id runtime"
    )
    provider_id = _match(execution["provider_id"], REF, "execution provider")
    resource_id = _match(execution["resource_id"], REF, "execution resource")
    runtime = _runtime(execution["runtime"], "execution runtime")
    provider = providers.get(provider_id)
    if provider is None:
        raise _invalid("unknown execution provider")
    binding = _binding(provider, resource_id)
    if runtime != binding["runtime"] or mode not in _list(
        binding["modes"], "binding modes"
    ):
        raise _invalid("provider runtime or mode compatibility")
    instance = binding["launcher_instance_id"]
    ownership = _choice(binding["ownership"], OWNERSHIP, "ownership")
    startup_ms, release_ms = _limits(row["limits"])
    tier = _qualification(row["qualification"], enabled)
    _capabilities(row["capabilities"], tier)
    storage = _object(row["storage"], "storage", "model_store_ref state_ref cache_ref")
    _refs(storage, "model_store_ref state_ref cache_ref")
    policy = _object(row["policy"], "policy", "local_only fallback connection")
    if (
        policy != {"local_only": True, "fallback": "none", "connection": "private"}
        or policy["local_only"] is not True
    ):
        raise _invalid("local-only, private, no-fallback policy")
    if revision != profile_revision(row, provider):
        raise _invalid("profile revision does not match content")
    return Profile(
        profile_id,
        revision,
        provider_id,
        str(provider["kind"]),
        resource_id,
        instance if isinstance(instance, str) else None,
        tier,
        enabled,
        ownership,
        startup_ms,
        release_ms,
        _canonical(row),
    )


class Catalog:
    def __init__(self, data: object):
        row = _object(data, "catalog", "schema_version providers profiles aliases")
        _number(row["schema_version"], "schema version", SCHEMA_VERSION, SCHEMA_VERSION)
        providers: dict[str, JsonObject] = {}
        instances: set[str] = set()
        for value in _list(row["providers"], "providers"):
            provider_id, provider = _provider(value)
            if provider_id in providers:
                raise _invalid("duplicate provider id")
            for binding in _list(provider["bindings"], "provider bindings"):
                instance = _object(binding, "provider binding")["launcher_instance_id"]
                if isinstance(instance, str):
                    if instance in instances:
                        raise _invalid("duplicate launcher instance binding")
                    instances.add(instance)
            providers[provider_id] = provider
        self._providers = {key: _canonical(value) for key, value in providers.items()}
        self._profiles: dict[str, Profile] = {}
        ids: set[str] = set()
        for value in _list(row["profiles"], "profiles"):
            profile = _profile(value, providers)
            if profile.pin in self._profiles:
                raise _invalid("duplicate profile revision")
            self._profiles[profile.pin] = profile
            ids.add(profile.id)
        self._aliases: dict[str, str] = {}
        for alias, pin in _object(row["aliases"], "aliases").items():
            _match(alias, REF, "alias")
            if alias in ids or not isinstance(pin, str) or pin not in self._profiles:
                raise _invalid("alias binding")
            self._aliases[alias] = pin

    @classmethod
    def read(cls, path: Path) -> "Catalog":
        try:
            with path.open("rb") as stream:
                data = decode_json(stream.read(MAX_JSON_BYTES + 1))
        except (OSError, ValueError):
            raise OwnerError(
                "invalid_catalog",
                "The catalog is unreadable or is not bounded, unique-key JSON.",
            ) from None
        return cls(data)

    def resolve(self, selection: str) -> Profile:
        profile = self._profiles.get(self._aliases.get(selection, selection))
        if profile is None:
            raise OwnerError(
                "unknown_profile",
                "Select a configured alias or an exact profile revision.",
            )
        return profile

    def profiles(self) -> list[JsonObject]:
        return [self.describe(self._profiles[pin]) for pin in sorted(self._profiles)]

    def describe(self, profile: Profile) -> JsonObject:
        return profile.describe() | {
            "aliases": sorted(
                alias for alias, pin in self._aliases.items() if pin == profile.pin
            )
        }

    def provider(self, provider_id: str) -> JsonObject:
        encoded = self._providers.get(provider_id)
        if encoded is None:
            raise OwnerError("unknown_provider", "Select a configured provider ID.")
        row: JsonObject = json.loads(encoded)
        return {
            "id": row["id"],
            "kind": row["kind"],
            "connection": "unobserved",
            "authorized_bindings": row["bindings"],
            "actual_allocations": None,
        }

    def providers(self) -> list[JsonObject]:
        return [self.provider(key) for key in sorted(self._providers)]
