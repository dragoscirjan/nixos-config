"""Synthetic T04 catalog; identifiers do not refer to real models or providers."""

import hashlib
import json
from copy import deepcopy


def digest(label):
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


def seal(profile, provider):
    """Independent reference for the documented revision serialization."""
    payload = {
        "profile": {k: v for k, v in profile.items() if k != "revision"},
        "provider": {k: v for k, v in provider.items() if k != "bindings"},
        "binding": next(
            binding
            for binding in provider["bindings"]
            if binding["resource_id"] == profile["execution"]["resource_id"]
        ),
    }
    profile["revision"] = digest(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    )
    return f"{profile['id']}@{profile['revision']}"


def catalog_fixture():
    runtime = {
        "adapter_version": "1.0.0-fixture",
        "application_version": "1.2.3-fixture",
        "engine_build": "r123-fixture",
        "platform": "aarch64-darwin",
    }
    provider = {
        "id": "fixture-provider",
        "kind": "llama.cpp",
        "endpoint_ref": "fixture-private-endpoint",
        "secret_ref": "fixture-private-secret-ref",
        "bindings": [
            {
                "resource_id": "fixture-resource",
                "ownership": "managed-provider",
                "runtime": deepcopy(runtime),
                "modes": ["target-only", "dflash2"],
                "launcher_instance_id": "fixture-instance",
            }
        ],
    }
    profile = {
        "id": "fixture-profile",
        "schema_version": 1,
        "enabled": True,
        "target": {
            "repository": "fixture-owner/fixture-model",
            "revision": "a" * 40,
            "manifest": digest("manifest"),
            "files": {"fixture-shard-1": digest("shard")},
            "quantization": "Q4-fixture",
            "conversion_ref": "fixture-conversion",
            "tokenizer": digest("tokenizer"),
        },
        "format": {key: digest(key) for key in ("template", "parser", "stops")},
        "execution": {
            "provider_id": "fixture-provider",
            "resource_id": "fixture-resource",
            "runtime": runtime,
        },
        "mode": {
            "kind": "target-only",
            "evidence_ref": None,
            "draft": None,
            "parameters": {},
        },
        "limits": {
            "context_tokens": 128,
            "output_tokens": 16,
            "startup_ms": 10,
            "request_ms": 10,
            "queue_ms": 0,
            "release_ms": 10,
            "generation_concurrency": 1,
            "memory_bytes": 1024,
            "policy_ref": "fixture-policy",
            "test_ref": "fixture-limits",
        },
        "qualification": {"tier": "experimental", "evidence_ref": None},
        "capabilities": {
            feature: {
                "state": "unqualified",
                "condition_ref": None,
                "evidence_ref": None,
            }
            for feature in (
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
        },
        "storage": {
            "model_store_ref": "fixture-private-store",
            "state_ref": "fixture-private-state",
            "cache_ref": "fixture-private-cache",
        },
        "policy": {"local_only": True, "fallback": "none", "connection": "private"},
    }
    return {
        "schema_version": 1,
        "providers": [provider],
        "profiles": [profile],
        "aliases": {"fixture": seal(profile, provider)},
    }


if __name__ == "__main__":
    print(json.dumps(catalog_fixture(), indent=2, sort_keys=True))
