"""Owner CLI contract tests; never connect to a real launcher or load weights."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from owner_fixture import CATALOG_V1, catalog_fixture, digest, seal


ROOT = Path(__file__).resolve().parents[1]


class OwnerCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "fixture-sensitive-path.json"
        self.catalog = catalog_fixture()
        self.profile = self.catalog["profiles"][0]
        self.provider = self.catalog["providers"][0]
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("LOCAL_LLM_LLAMACTL_")
        }

    def reseal(self):
        self.catalog["aliases"]["fixture"] = seal(self.profile, self.provider)

    def run_cli(self, *args, raw=None, expected=None):
        self.path.write_bytes(json.dumps(self.catalog).encode() if raw is None else raw)
        run = subprocess.run(
            [
                sys.executable,
                "-E",
                "-B",
                "-m",
                "owner.cli",
                "--catalog",
                str(self.path),
                *args,
            ],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(run.stderr, "")
        self.assertNotIn("fixture-sensitive-path", run.stdout)
        envelope = json.loads(run.stdout)
        self.assertEqual(envelope["schema_version"], 1)
        if expected is None:
            self.assertEqual(run.returncode, 0, envelope)
            self.assertIs(envelope["ok"], True)
            self.assertEqual(set(envelope), {"schema_version", "ok", "result"})
            return envelope["result"]
        self.assertEqual(run.returncode, 1, envelope)
        self.assertIs(envelope["ok"], False)
        self.assertEqual(set(envelope), {"schema_version", "ok", "error"})
        self.assertEqual(set(envelope["error"]), {"code", "message", "retryable"})
        self.assertEqual(envelope["error"]["code"], expected)
        return envelope["error"]

    def test_cli_child_ignores_python_safe_path_setting(self):
        self.env["PYTHONSAFEPATH"] = "1"
        self.assertEqual(self.run_cli("validate"), {"valid": True})

    def test_validate_discover_and_inspect(self):
        self.assertEqual(self.run_cli("validate"), {"valid": True})
        profile = self.run_cli("profile", "fixture")["profile"]
        self.assertEqual(self.run_cli("profiles")["profiles"], [profile])
        self.assertEqual(self.run_cli("profile", profile["pin"])["profile"], profile)
        self.assertEqual(profile["aliases"], ["fixture"])
        self.assertEqual(profile["qualification"]["tier"], "experimental")
        self.assertIsNone(profile["actual_execution"])
        self.assertNotIn("storage", profile)
        provider = self.run_cli("provider", "fixture-provider")["provider"]
        self.assertEqual(self.run_cli("providers")["providers"], [provider])
        self.assertEqual(
            provider["authorized_bindings"][0]["ownership"], "managed-provider"
        )
        self.assertIsNone(provider["actual_allocations"])
        self.assertNotIn("fixture-private", json.dumps(provider))

    def test_changes_create_new_pin_and_alias_cannot_retarget_previous_pin(self):
        old = self.catalog["aliases"]["fixture"]
        self.catalog["profiles"].append(deepcopy(self.profile))
        self.profile["format"]["template"] = digest("other-template")
        self.run_cli("validate", expected="invalid_catalog")
        self.reseal()
        self.assertNotEqual(self.catalog["aliases"]["fixture"], old)
        self.assertEqual(self.run_cli("profile", old)["profile"]["aliases"], [])
        self.assertEqual(
            self.run_cli("profile", "fixture")["profile"]["format"]["template"],
            digest("other-template"),
        )

    def test_frozen_v1_catalog_resolves_literal_revision(self):
        revision = (
            "sha256:b080586fdf643fada80360edb4dc51af8b1d642f3c0f7ded421d1b2f0df6c40f"
        )
        pin = f"fixture-profile@{revision}"
        profile = self.run_cli("profile", pin, raw=CATALOG_V1.read_bytes())["profile"]
        self.assertEqual(profile["revision"], revision)
        self.assertEqual(profile["aliases"], ["fixture"])

    def test_new_binding_can_coexist_with_an_unchanged_old_binding(self):
        old = self.catalog["aliases"]["fixture"]
        self.catalog["profiles"].append(deepcopy(self.profile))
        second = deepcopy(self.provider["bindings"][0])
        second.update(resource_id="other-resource", launcher_instance_id="18")
        self.provider["bindings"].append(second)
        self.profile["execution"]["resource_id"] = "other-resource"
        self.reseal()
        self.assertNotEqual(self.catalog["aliases"]["fixture"], old)
        self.assertEqual(self.run_cli("profile", old)["profile"]["aliases"], [])
        self.assertEqual(
            self.run_cli("profile", "fixture")["profile"]["execution"]["resource_id"],
            "other-resource",
        )
        self.provider["bindings"][0]["launcher_instance_id"] = "19"
        self.run_cli("validate", expected="invalid_catalog")

    def test_catalog_launcher_id_is_canonical_decimal_text(self):
        for invalid in (
            17,
            True,
            "017",
            "0",
            "-1",
            "+17",
            "fixture-instance",
            "9223372036854775808",
        ):
            with self.subTest(invalid=invalid):
                self.provider["bindings"][0]["launcher_instance_id"] = invalid
                self.reseal()
                self.run_cli("validate", expected="invalid_catalog")

    def test_unknown_selection_and_malformed_arguments_are_redacted(self):
        marker = "fixture-redaction-marker"
        for args, code in (
            (("profile", marker), "unknown_profile"),
            (("provider", marker), "unknown_provider"),
            ((marker,), "invalid_request"),
        ):
            self.assertNotIn(marker, json.dumps(self.run_cli(*args, expected=code)))
        self.run_cli("profile", "fixture-profile", expected="unknown_profile")

    def test_status_distinguishes_configuration_from_readiness(self):
        offline = self.run_cli("status", "fixture")
        self.assertEqual(offline["launcher_state"], "unobserved")
        self.assertEqual(offline["readiness"], "unknown")
        self.assertIsNone(offline["actual_execution"])
        self.assertIn(
            "authoritative_admission_not_connected",
            self.run_cli("diagnose", "fixture")["findings"],
        )
        self.run_cli("status", "fixture", "--observe", expected="unauthenticated")
        self.provider["bindings"][0]["launcher_instance_id"] = None
        self.reseal()
        self.run_cli("status", "fixture", "--observe", expected="unsupported_feature")

    def test_lifecycle_does_not_start_unqualified_or_bypass_guard(self):
        for tier in ("experimental", "source-supported", "unsupported", "certified"):
            with self.subTest(tier=tier):
                self.profile["enabled"] = tier != "unsupported"
                self.profile["qualification"] = {
                    "tier": tier,
                    "evidence_ref": "fixture-evidence",
                }
                self.reseal()
                for command in ("start", "switch", "stop"):
                    code = (
                        "profile_unqualified"
                        if tier != "certified" and command != "stop"
                        else "admission_denied"
                    )
                    self.run_cli(command, "fixture", expected=code)

    def test_feature_check_requires_certification_and_verified_conditions(self):
        self.run_cli(
            "check-feature", "fixture", "tools", expected="profile_unqualified"
        )
        self.profile["qualification"] = {
            "tier": "certified",
            "evidence_ref": "fixture-evidence",
        }
        self.reseal()
        self.run_cli(
            "check-feature", "fixture", "tools", expected="unsupported_feature"
        )
        self.profile["capabilities"]["tools"].update(
            state="supported", evidence_ref="fixture-tools"
        )
        self.reseal()
        result = self.run_cli("check-feature", "fixture", "tools")
        self.assertEqual(
            result,
            {
                "profile_pin": self.catalog["aliases"]["fixture"],
                "feature": "tools",
                "supported": True,
            },
        )
        self.profile["capabilities"]["tools"]["condition_ref"] = "fixture-condition"
        self.reseal()
        self.run_cli(
            "check-feature", "fixture", "tools", expected="unsupported_feature"
        )

    def test_invalid_profiles_cannot_be_sealed_into_validity(self):
        for group, key, value in (
            ("limits", "generation_concurrency", 2),
            ("limits", "output_tokens", 128),
            ("limits", "memory_bytes", True),
            ("target", "revision", "main"),
            ("target", "files", {"fixture-file": "missing-checksum"}),
            ("format", "parser", "unknown"),
            ("storage", "state_ref", "/fixture/private"),
            ("policy", "local_only", False),
            ("policy", "fallback", "qwen"),
            ("policy", "fallback", "cloud"),
            (
                "capabilities",
                "tools",
                {
                    "state": "supported",
                    "evidence_ref": "fixture",
                    "condition_ref": None,
                },
            ),
            ("mode", "parameters", {"unreviewed_stack": 1}),
        ):
            with self.subTest(group=group, key=key, value=value):
                saved = self.profile[group][key]
                self.profile[group][key] = value
                self.reseal()
                self.run_cli("validate", expected="invalid_catalog")
                self.profile[group][key] = saved

    def test_provider_mismatch_and_unreviewed_mode_fail_closed(self):
        self.profile["execution"]["runtime"]["engine_build"] = "other-build"
        self.reseal()
        self.run_cli("validate", expected="invalid_catalog")
        binding = self.provider["bindings"][0]
        self.profile["execution"]["runtime"] = deepcopy(binding["runtime"])
        self.profile["mode"].update(
            kind="native-mtp", evidence_ref="fixture-mode", parameters={"depth": 2}
        )
        self.reseal()
        self.run_cli("validate", expected="invalid_catalog")
        binding["modes"].append("native-mtp")
        self.reseal()
        self.run_cli("validate")
        for kind in ("openai-compatible", "llmstudio", "ollama"):
            with self.subTest(kind=kind):
                self.provider["kind"] = kind
                self.reseal()
                self.run_cli("validate", expected="invalid_catalog")

    def test_draft_requires_exact_target_and_tokenizer(self):
        target = self.profile["target"]
        draft = deepcopy(target)
        draft.update(manifest=digest("draft"), repository="fixture-owner/fixture-draft")
        self.profile["mode"].update(
            kind="dflash2",
            evidence_ref="fixture-mode",
            parameters={"block_tokens": 8},
            draft={"target_manifest": target["manifest"], "artifact": draft},
        )
        self.reseal()
        self.run_cli("validate")
        for key, invalid in (
            ("manifest", target["manifest"]),
            ("tokenizer", digest("incompatible-tokenizer")),
        ):
            with self.subTest(key=key):
                original = draft[key]
                draft[key] = invalid
                self.reseal()
                self.run_cli("validate", expected="invalid_catalog")
                draft[key] = original

    def test_duplicate_member_breaks_an_otherwise_valid_catalog(self):
        valid = CATALOG_V1.read_bytes()
        self.assertEqual(self.run_cli("validate", raw=valid), {"valid": True})
        duplicate = b'{"schema_version":1,' + valid[1:]
        self.run_cli("validate", raw=duplicate, expected="invalid_catalog")

    def test_one_mib_catalog_limit(self):
        valid = CATALOG_V1.read_bytes()
        at_limit = valid.ljust(2**20, b" ")
        self.assertEqual(self.run_cli("validate", raw=at_limit), {"valid": True})
        self.run_cli("validate", raw=at_limit + b" ", expected="invalid_catalog")

    def test_rejects_bad_json_and_unknown_config_members_without_echo(self):
        for raw in (b'{"fixture-private":NaN}', b"\x80", b"[" * 3000):
            self.assertNotIn(
                "fixture-private",
                json.dumps(
                    self.run_cli("validate", raw=raw, expected="invalid_catalog")
                ),
            )
        self.provider["fixture-raw-secret"] = "fixture-private"
        error = self.run_cli("validate", expected="invalid_catalog")
        self.assertNotIn("fixture-raw-secret", json.dumps(error))
        self.assertNotIn("fixture-private", json.dumps(error))
