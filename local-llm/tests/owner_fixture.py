"""Frozen synthetic T04 catalog and helpers for mutation tests."""

import hashlib
import json
from pathlib import Path


CATALOG_V1 = Path(__file__).with_name("fixtures") / "owner-catalog-v1.json"


def catalog_fixture():
    return json.loads(CATALOG_V1.read_text(encoding="utf-8"))


def digest(label):
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


def seal(profile, provider):
    """Independent reference for tests that deliberately revise the catalog."""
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
