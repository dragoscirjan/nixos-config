from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from lm_studio_fixture import MODEL_KEY, lm_studio_fixture

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class CatalogTests(unittest.TestCase):
    def test_loads_repository_models_yaml_with_all_discovered_models(self) -> None:
        import catalog

        loaded = catalog.load_catalog(catalog.DEFAULT_CATALOG)
        self.assertEqual(loaded.port, 8080)
        self.assertEqual(loaded.librechat_port, 3080)
        expected_models = {
            "ripple-fast",
            "ripple-long",
            "ripple-spec-dflash2",
            "glm-5.3-flash-gguf",
            "glm-5.3-flash-studio",
            "mistral-small-4-gguf",
            "mistral-small-4-mlx",
            "gpt-oss-120b",
            "gpt-oss-120b-mlx",
            "mistral-medium-3.5-mlx",
            "nemotron-3-5-super",
            "llama-3.3-70b-mlx",
            "qwen4-35b-a3b",
            "qwen4-35b-a3b-spec-mtp",
            "qwen4-35b-a3b-q8-spec-mtp",
            "qwen4-35b-a3b-mlx",
            "qwen3-coder-next",
            "gemma-3-1b",
            "gemma-4-26b",
        }
        self.assertTrue(expected_models.issubset(set(loaded.models)))
        self.assertTrue(loaded.models["qwen3-coder-next"].opt_in_only)
        self.assertFalse(loaded.models["ripple-fast"].opt_in_only)
        for name, entry in loaded.models.items():
            self.assertTrue(entry.description.strip(), f"{name} missing description")
            self.assertTrue(entry.how_it_works.strip(), f"{name} missing how_it_works")
            self.assertTrue(entry.prepare.strip(), f"{name} missing prepare text")
            # Keep personal absolute paths out of tracked reusable assets.
            self.assertNotIn("/Users/", entry.prepare)
            self.assertNotIn("/Users/", entry.artifact or "")

    def test_preflight_detects_missing_llama_artifact_and_formats_prepare_help(
        self,
    ) -> None:
        import catalog

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_bin = directory / "llama-server"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)
        entry = catalog.CatalogEntry(
            name="ripple-fast",
            backend="llama.cpp",
            description="Ripple 65B dense baseline.",
            how_it_works="Managed llama-server loopback process with one slot.",
            prepare="hf download AtomicChat/Ripple-65B-Preview-GGUF Ripple-65B-Preview-Q4_K_M.gguf --local-dir $LLAMA_CACHE",
            executable="llama-server",
            artifact="$LLAMA_CACHE/Ripple-65B-Preview-Q4_K_M.gguf",
            context_size=2048,
        )
        env = {"HOME": str(directory), "LLAMA_CACHE": str(directory / "gguf")}
        status = catalog.check_model_ready(
            entry,
            env=env,
            path_lookup=lambda cmd: str(fake_bin) if cmd == "llama-server" else None,
        )
        self.assertFalse(status.ready)
        self.assertEqual(status.resolved_executable, str(fake_bin))
        self.assertTrue(
            any(
                "artifact" in item.lower() or "gguf" in item.lower()
                for item in status.missing
            )
        )

        help_text = catalog.format_prepare_help(entry, status)
        self.assertIn("ripple-fast", help_text)
        self.assertIn("hf download AtomicChat/Ripple-65B-Preview-GGUF", help_text)
        self.assertIn(
            str(directory / "gguf" / "Ripple-65B-Preview-Q4_K_M.gguf"), help_text
        )

        # Once the artifact exists, preflight reports ready.
        gguf = directory / "gguf" / "Ripple-65B-Preview-Q4_K_M.gguf"
        gguf.parent.mkdir(parents=True)
        gguf.write_bytes(b"GGUF")
        ready = catalog.check_model_ready(
            entry,
            env=env,
            path_lookup=lambda cmd: str(fake_bin) if cmd == "llama-server" else None,
        )
        self.assertTrue(ready.ready)
        self.assertEqual(ready.missing, ())

    def test_preflight_validates_ollama_local_manifest_and_mlx_directory(self) -> None:
        import catalog

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_bin = directory / "tool"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)

        # Ollama store fixture
        store = directory / "ollama-models"
        (store / "blobs").mkdir(parents=True)
        manifest = store / "manifests/registry.ollama.ai/library/gemma3/1b"
        manifest.parent.mkdir(parents=True)

        def add_blob(data: bytes, media_type: str) -> dict[str, object]:
            digest = hashlib.sha256(data).hexdigest()
            (store / "blobs" / f"sha256-{digest}").write_bytes(data)
            return {
                "digest": f"sha256:{digest}",
                "mediaType": media_type,
                "size": len(data),
            }

        manifest.write_text(
            json.dumps(
                {
                    "config": add_blob(
                        b"{}", "application/vnd.docker.container.image.v1+json"
                    ),
                    "layers": [add_blob(b"GGUF", "application/vnd.ollama.image.model")],
                }
            ),
            encoding="utf-8",
        )
        ollama_entry = catalog.CatalogEntry(
            name="gemma-3-1b",
            backend="ollama",
            description="Gemma 3 1B",
            how_it_works="Managed isolated Ollama daemon.",
            prepare="ollama pull gemma3:1b",
            executable=str(fake_bin),
            model_store=str(store),
            model="gemma3:1b",
            context_size=2048,
        )
        self.assertTrue(catalog.check_model_ready(ollama_entry, env={}).ready)

        # MLX directory without config.json fails; config.json without weights is partial;
        # adding weights passes; weight index referencing missing shard fails.
        mlx_dir = directory / "mlx-model"
        mlx_dir.mkdir()
        mlx_entry = catalog.CatalogEntry(
            name="qwen3-coder-next",
            backend="mlx-lm",
            description="Qwen3 Coder Next",
            how_it_works="Managed MLX-LM Unix worker.",
            prepare="hf download mlx-community/Qwen3-Coder-Next-4bit --local-dir $HOME/Models/mlx/Qwen3-Coder-Next-4bit",
            executable=str(fake_bin),
            artifact=str(mlx_dir),
            opt_in_only=True,
        )
        self.assertFalse(catalog.check_model_ready(mlx_entry, env={}).ready)
        (mlx_dir / "config.json").write_text("{}", encoding="utf-8")
        no_weights = catalog.check_model_ready(mlx_entry, env={})
        self.assertFalse(no_weights.ready)
        self.assertEqual(no_weights.state, "partial")
        (mlx_dir / "model.safetensors").write_bytes(b"MLX")
        self.assertTrue(catalog.check_model_ready(mlx_entry, env={}).ready)
        (mlx_dir / "model.safetensors.index.json").write_text(
            json.dumps(
                {
                    "weight_map": {
                        "layer.0": "model-00001-of-00002.safetensors",
                        "layer.1": "model-00002-of-00002.safetensors",
                    }
                }
            ),
            encoding="utf-8",
        )
        (mlx_dir / "model-00001-of-00002.safetensors").write_bytes(b"SHARD1")
        missing_idx_shard = catalog.check_model_ready(mlx_entry, env={})
        self.assertFalse(missing_idx_shard.ready)
        self.assertTrue(
            any("00002-of-00002" in item for item in missing_idx_shard.missing)
        )
        (mlx_dir / "model-00002-of-00002.safetensors").write_bytes(b"SHARD2")
        self.assertTrue(catalog.check_model_ready(mlx_entry, env={}).ready)

    def test_preflight_probes_attached_lm_studio_inventory(self) -> None:
        import catalog

        port = self.enterContext(lm_studio_fixture())
        entry = catalog.CatalogEntry(
            name="studio",
            backend="lm-studio",
            description="LM Studio model",
            how_it_works="Attaches to LM Studio native v1 REST API.",
            prepare="Download the model in LM Studio and start the API server.",
            server_port=port,
            model=MODEL_KEY,
            context_size=2048,
        )
        self.assertTrue(catalog.check_model_ready(entry, env={}).ready)

        missing_entry = catalog.CatalogEntry(
            name="studio-missing",
            backend="lm-studio",
            description="Missing LM Studio model",
            how_it_works="Attaches to LM Studio.",
            prepare="Download missing model.",
            server_port=port,
            model="not/installed",
            context_size=2048,
        )
        status = catalog.check_model_ready(missing_entry, env={})
        self.assertFalse(status.ready)
        self.assertTrue(any("not/installed" in item for item in status.missing))

        unprobed = catalog.check_model_ready(entry, env={}, probe_lm_studio=False)
        self.assertFalse(unprobed.ready)
        self.assertFalse(unprobed.probed)

    def test_to_server_config_produces_valid_server_profiles(self) -> None:
        import catalog
        import server

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_bin = directory / "llama-server"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)
        entry = catalog.CatalogEntry(
            name="ripple-fast",
            backend="llama.cpp",
            description="Ripple",
            how_it_works="llama.cpp",
            prepare="download it",
            executable="llama-server",
            artifact="$LLAMA_CACHE/Ripple.gguf",
            context_size=2048,
        )
        cat = catalog.Catalog(
            port=8080, librechat_port=3080, models={"ripple-fast": entry}
        )
        config_dict = catalog.to_server_config(
            cat,
            env={"HOME": str(directory), "LLAMA_CACHE": str(directory / "gguf")},
            path_lookup=lambda cmd: str(fake_bin) if cmd == "llama-server" else None,
            model_names=["ripple-fast"],
        )
        cfg_file = directory / "runtime.json"
        cfg_file.write_text(json.dumps(config_dict), encoding="utf-8")
        port, profiles = server.read_config(cfg_file)
        self.assertEqual(port, 8080)
        self.assertIn("ripple-fast", profiles)

    def test_models_yaml_enforces_110gb_vram_budget_with_speculative_pairs(
        self,
    ) -> None:
        import catalog

        loaded = catalog.load_catalog(catalog.DEFAULT_CATALOG)
        self.assertEqual(loaded.max_vram_gb, 110.0)
        expected_spec = {
            "ripple-spec-ngram",
            "ripple-spec-dflash2",
            "glm-5.3-flash-spec-ngram",
            "mistral-small-4-spec-ngram",
            "llama-3.3-70b-mlx-spec",
            "llama-3.3-70b-gguf-spec",
            "gemma-4-26b-spec",
            "qwen4-35b-a3b-spec-mtp",
            "qwen4-35b-a3b-q8-spec-mtp",
            "qwen2.5-72b-mlx-spec",
            "qwen3-coder-30b-a3b-spec",
        }
        self.assertTrue(expected_spec.issubset(set(loaded.models)))
        for name, entry in loaded.models.items():
            self.assertLessEqual(
                entry.total_vram_gb,
                loaded.max_vram_gb,
                f"{name} exceeds 110 GB VRAM budget ({entry.total_vram_gb} GB)",
            )
        self.assertIsNotNone(loaded.models["llama-3.3-70b-mlx-spec"].speculative)
        self.assertTrue(loaded.models["qwen2.5-72b-mlx-spec"].opt_in_only)
        self.assertTrue(loaded.models["qwen3-coder-30b-a3b-spec"].opt_in_only)

    def test_catalog_rejects_pair_exceeding_vram_budget(self) -> None:
        import catalog

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        over_budget = directory / "over.yaml"
        over_budget.write_text(
            """
port: 8080
maxVramGb: 110
models:
  too-big:
    backend: llama.cpp
    executable: llama-server
    artifact: "$LLAMA_CACHE/target.gguf"
    contextSize: 4096
    vram_gb: 102.0
    description: "Too large with draft"
    how_it_works: "Test"
    prepare: "Download"
    speculative:
      specType: draft-simple
      draftArtifact: "$LLAMA_CACHE/draft.gguf"
      draftVramGb: 12.0
      draftMaxTokens: 4
""",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "110"):
            catalog.load_catalog(over_budget)

    def test_preflight_requires_secondary_draft_model_and_emits_server_spec_fields(
        self,
    ) -> None:
        import catalog
        import llama_backend
        import server

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_bin = directory / "llama-server"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)
        target = directory / "Llama-3.3-70B.gguf"
        target.write_bytes(b"GGUF")
        draft = directory / "Llama-3.2-1B-Q8_0.gguf"

        spec = catalog.SpeculativeConfig(
            spec_type="draft-simple",
            draft_artifact=str(draft),
            draft_vram_gb=2.0,
            draft_max_tokens=5,
            secondary_model="Llama-3.2-1B-Instruct-Q8_0.gguf",
        )
        entry = catalog.CatalogEntry(
            name="llama-spec",
            backend="llama.cpp",
            description="Llama 3.3 70B + 3.2 1B draft",
            how_it_works="Speculative decoding",
            prepare="Download target and draft",
            vram_gb=48.0,
            executable=str(fake_bin),
            artifact=str(target),
            context_size=4096,
            speculative=spec,
        )
        missing_draft = catalog.check_model_ready(entry, env={})
        self.assertFalse(missing_draft.ready)
        self.assertTrue(any("draft" in item.lower() for item in missing_draft.missing))

        draft.write_bytes(b"DRAFT")
        ready = catalog.check_model_ready(entry, env={})
        self.assertTrue(ready.ready)

        cat = catalog.Catalog(
            port=8080,
            librechat_port=3080,
            max_vram_gb=110.0,
            models={"llama-spec": entry},
        )
        cfg = catalog.to_server_config(cat, env={}, model_names=["llama-spec"])
        cfg_file = directory / "runtime.json"
        cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        _, profiles = server.read_config(cfg_file)
        profile = profiles["llama-spec"]
        self.assertIsInstance(profile, llama_backend.Profile)
        assert isinstance(profile, llama_backend.Profile)
        self.assertEqual(profile.spec_type, "draft-simple")
        self.assertEqual(profile.draft_artifact, str(draft))
        self.assertEqual(profile.draft_max_tokens, 5)

    def test_render_prepare_text_rewrites_hf_to_uvx_when_hf_is_missing(self) -> None:
        import catalog

        entry = catalog.load_catalog(catalog.DEFAULT_CATALOG).models["ripple-fast"]
        with_hf = catalog.render_prepare_text(
            entry,
            env={"HOME": "/tmp/test-home"},
            path_lookup=lambda cmd: "/bin/hf" if cmd == "hf" else None,
        )
        self.assertIn("hf download AtomicChat/Ripple-65B-Preview-GGUF", with_hf)
        self.assertNotIn("uvx --from huggingface_hub", with_hf)

        with_uvx = catalog.render_prepare_text(
            entry,
            env={"HOME": "/tmp/test-home"},
            path_lookup=lambda cmd: "/bin/uvx" if cmd == "uvx" else None,
        )
        self.assertIn(
            "uvx --from huggingface_hub hf download AtomicChat/Ripple-65B-Preview-GGUF",
            with_uvx,
        )

    def test_local_llm_llama_server_env_overrides_default_executable(self) -> None:
        import catalog

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        custom_bin = directory / "custom-llama-server"
        custom_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        custom_bin.chmod(0o700)
        entry = catalog.load_catalog(catalog.DEFAULT_CATALOG).models["ripple-fast"]

        default_status = catalog.check_model_ready(
            entry,
            env={"HOME": str(directory)},
            path_lookup=lambda cmd: (
                "/bin/llama-server" if cmd == "llama-server" else None
            ),
        )
        self.assertEqual(default_status.resolved_executable, "/bin/llama-server")

        override_status = catalog.check_model_ready(
            entry,
            env={
                "HOME": str(directory),
                "LOCAL_LLM_LLAMA_SERVER": str(custom_bin),
            },
            path_lookup=lambda cmd: None,
        )
        self.assertEqual(override_status.resolved_executable, str(custom_bin.resolve()))

    def test_preflight_detects_partial_split_gguf_and_revision_update(self) -> None:
        import catalog

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_bin = directory / "llama-server"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)
        cache_dir = directory / "gguf" / "SplitModel"
        shard_dir = cache_dir / "UD-IQ2_XXS"
        shard_dir.mkdir(parents=True)

        pinned = "a" * 40
        entry = catalog.CatalogEntry(
            name="split-model",
            backend="llama.cpp",
            description="Split GGUF test",
            how_it_works="Multi-shard GGUF",
            prepare=(
                f"hf download example/Split-GGUF --revision {pinned} "
                '--local-dir "$LLAMA_CACHE/SplitModel"'
            ),
            executable=str(fake_bin),
            artifact="$LLAMA_CACHE/SplitModel/UD-IQ2_XXS/Model-00001-of-00002.gguf",
            context_size=4096,
        )
        env = {"HOME": str(directory), "LLAMA_CACHE": str(directory / "gguf")}

        # Neither shard exists -> missing
        missing = catalog.check_model_ready(entry, env=env)
        self.assertEqual(missing.state, "missing")
        self.assertFalse(missing.ready)

        # Only shard 1 of 2 exists -> partial
        (shard_dir / "Model-00001-of-00002.gguf").write_bytes(b"GGUF")
        partial = catalog.check_model_ready(entry, env=env)
        self.assertEqual(partial.state, "partial")
        self.assertFalse(partial.ready)
        self.assertTrue(any("00002-of-00002" in m for m in partial.missing))

        # Both shards exist + matching local HF metadata -> ready
        (shard_dir / "Model-00002-of-00002.gguf").write_bytes(b"GGUF")
        meta = (
            cache_dir
            / ".cache"
            / "huggingface"
            / "download"
            / "UD-IQ2_XXS"
            / "Model-00001-of-00002.gguf.metadata"
        )
        meta.parent.mkdir(parents=True)
        meta.write_text(f"{pinned}\netag\n12345\n", encoding="utf-8")
        ready = catalog.check_model_ready(entry, env=env)
        self.assertEqual(ready.state, "ready")
        self.assertTrue(ready.ready)

        # Stale local metadata revision vs pinned -> update
        stale = "b" * 40
        meta.write_text(f"{stale}\netag\n12345\n", encoding="utf-8")
        needs_update = catalog.check_model_ready(entry, env=env)
        self.assertEqual(needs_update.state, "update")
        self.assertTrue(needs_update.ready)
        self.assertIsNotNone(needs_update.update_reason)

        # Matching local metadata, but --check-updates sees newer upstream SHA -> update
        meta.write_text(f"{pinned}\netag\n12345\n", encoding="utf-8")
        upstream_new = catalog.check_model_ready(
            entry,
            env=env,
            check_updates=True,
            upstream_lookup=lambda repo: (
                "c" * 40 if repo == "example/Split-GGUF" else None
            ),
        )
        self.assertEqual(upstream_new.state, "update")
        self.assertIn("cccccccc", upstream_new.update_reason or "")

    def test_extract_download_steps_covers_hf_speculative_and_ollama(self) -> None:
        import catalog

        cat = catalog.load_catalog(catalog.DEFAULT_CATALOG)
        env = {
            "HOME": "/tmp/test-home",
            "LLAMA_CACHE": "/tmp/test-home/Models/gguf",
            "OLLAMA_MODELS": "/tmp/test-home/.ollama/models",
            "LOCAL_LLM_MLX_DIR": "/tmp/test-home/Models/mlx",
        }

        def have_hf(cmd: str) -> str | None:
            return f"/bin/{cmd}" if cmd in {"hf", "ollama"} else None

        # Single GGUF HF download
        ripple_steps = catalog.extract_download_steps(
            cat.models["ripple-fast"], env=env, path_lookup=have_hf
        )
        self.assertEqual(len(ripple_steps), 1)
        self.assertEqual(
            ripple_steps[0].argv[:3],
            ("/bin/hf", "download", "AtomicChat/Ripple-65B-Preview-GGUF"),
        )
        self.assertEqual(
            ripple_steps[0].mkdir,
            Path("/tmp/test-home/Models/gguf/Ripple-65B-Preview-Q8_0"),
        )

        # Multi-shard + MTP sidecar HF download
        qwen4_steps = catalog.extract_download_steps(
            cat.models["qwen4-35b-a3b-q8-spec-mtp"], env=env, path_lookup=have_hf
        )
        self.assertEqual(len(qwen4_steps), 1)
        self.assertIn("mtp-Qwen4-35B-A3B-Q8_0.gguf", qwen4_steps[0].argv)
        self.assertEqual(
            qwen4_steps[0].mkdir, Path("/tmp/test-home/Models/gguf/Qwen4-35B-A3B-Q8_0")
        )

        # Two-step speculative pair (target + draft)
        gemma_spec_steps = catalog.extract_download_steps(
            cat.models["gemma-4-26b-spec"], env=env, path_lookup=have_hf
        )
        self.assertEqual(len(gemma_spec_steps), 2)
        self.assertIn("unsloth/gemma-4-E2B-it-GGUF", gemma_spec_steps[1].argv)

        # Fallback to uvx when hf is not on PATH
        uvx_steps = catalog.extract_download_steps(
            cat.models["ripple-fast"],
            env=env,
            path_lookup=lambda cmd: "/bin/uvx" if cmd == "uvx" else None,
        )
        self.assertEqual(
            uvx_steps[0].argv[:5],
            ("/bin/uvx", "--from", "huggingface_hub", "hf", "download"),
        )

        # Ollama pull step
        ollama_steps = catalog.extract_download_steps(
            cat.models["gemma-3-1b"], env=env, path_lookup=have_hf
        )
        self.assertEqual(len(ollama_steps), 1)
        self.assertEqual(ollama_steps[0].argv, ("/bin/ollama", "pull", "gemma3:1b"))
        self.assertEqual(
            ollama_steps[0].env_overrides.get("OLLAMA_MODELS"),
            "/tmp/test-home/.ollama/models",
        )

        # Manual LM Studio entry yields no automated steps
        self.assertEqual(
            catalog.extract_download_steps(
                cat.models["glm-5.3-flash-studio"], env=env, path_lookup=have_hf
            ),
            [],
        )

    def test_to_server_config_normalizes_relative_paths_to_absolute(self) -> None:
        import catalog
        import server

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_bin = directory / "llama-server"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)
        entry = catalog.CatalogEntry(
            name="rel-model",
            backend="llama.cpp",
            description="Relative artifact test",
            how_it_works="llama.cpp",
            prepare="download",
            executable=str(fake_bin),
            artifact="./models/target.gguf",
            context_size=2048,
            speculative=catalog.SpeculativeConfig(
                spec_type="draft-simple",
                draft_artifact="./models/draft.gguf",
                draft_vram_gb=1.0,
            ),
        )
        cat = catalog.Catalog(
            port=8080, librechat_port=3080, models={"rel-model": entry}
        )
        cfg = catalog.to_server_config(cat, env={}, model_names=["rel-model"])
        profile = cfg["models"]["rel-model"]
        self.assertTrue(Path(profile["artifact"]).is_absolute())
        self.assertTrue(Path(profile["draftArtifact"]).is_absolute())
        cfg_file = directory / "runtime.json"
        cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        _, profiles = server.read_config(cfg_file)
        self.assertIn("rel-model", profiles)

    def test_catalog_rejects_non_finite_vram_and_checks_split_draft_shards(
        self,
    ) -> None:
        import catalog

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for label, bad_json in (
            (
                "nan-vram",
                '{"port":8080,"maxVramGb":110,"models":{"m":{"backend":"llama.cpp","executable":"llama-server","artifact":"/tmp/a.gguf","contextSize":2048,"vram_gb":NaN,"description":"d","how_it_works":"h","prepare":"p"}}}',
            ),
            (
                "inf-max",
                '{"port":8080,"maxVramGb":Infinity,"models":{"m":{"backend":"llama.cpp","executable":"llama-server","artifact":"/tmp/a.gguf","contextSize":2048,"vram_gb":10,"description":"d","how_it_works":"h","prepare":"p"}}}',
            ),
            (
                "nan-draft",
                '{"port":8080,"maxVramGb":110,"models":{"m":{"backend":"llama.cpp","executable":"llama-server","artifact":"/tmp/a.gguf","contextSize":2048,"vram_gb":10,"speculative":{"specType":"draft-simple","draftArtifact":"/tmp/d.gguf","draftVramGb":NaN},"description":"d","how_it_works":"h","prepare":"p"}}}',
            ),
        ):
            bad_file = directory / f"{label}.json"
            bad_file.write_text(bad_json, encoding="utf-8")
            with self.assertRaises(ValueError, msg=f"Expected rejection for {label}"):
                catalog.load_catalog(bad_file)

        # Split draft GGUF must require all shards, not just shard 1.
        fake_bin = directory / "llama-server"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)
        target = directory / "target.gguf"
        target.write_bytes(b"GGUF")
        draft1 = directory / "draft-00001-of-00002.gguf"
        draft1.write_bytes(b"DRAFT1")
        entry = catalog.CatalogEntry(
            name="split-draft",
            backend="llama.cpp",
            description="Split draft test",
            how_it_works="llama.cpp",
            prepare="download",
            executable=str(fake_bin),
            artifact=str(target),
            context_size=2048,
            speculative=catalog.SpeculativeConfig(
                spec_type="draft-simple",
                draft_artifact=str(draft1),
                draft_vram_gb=2.0,
            ),
        )
        incomplete = catalog.check_model_ready(entry, env={})
        self.assertFalse(incomplete.ready)
        self.assertEqual(incomplete.state, "partial")
        self.assertTrue(any("00002-of-00002" in item for item in incomplete.missing))

        (directory / "draft-00002-of-00002.gguf").write_bytes(b"DRAFT2")
        self.assertTrue(catalog.check_model_ready(entry, env={}).ready)

    def test_hf_missing_tool_and_multi_backend_server_config_contracts(self) -> None:
        import catalog

        entry = catalog.load_catalog(catalog.DEFAULT_CATALOG).models["ripple-fast"]
        missing_text = catalog.render_prepare_text(
            entry, env={"HOME": "/tmp/test-home"}, path_lookup=lambda _: None
        )
        self.assertIn("`hf` is not on PATH", missing_text)
        with self.assertRaisesRegex(ValueError, "Neither `hf` nor `uvx`"):
            catalog.extract_download_steps(
                entry, env={"HOME": "/tmp/test-home"}, path_lookup=lambda _: None
            )

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fake_bin = directory / "tool"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o700)
        cat = catalog.Catalog(
            port=8080,
            librechat_port=3080,
            models={
                "mlx-spec": catalog.CatalogEntry(
                    name="mlx-spec",
                    backend="mlx-lm",
                    description="MLX spec",
                    how_it_works="mlx",
                    prepare="download",
                    executable=str(fake_bin),
                    artifact="./mlx-target",
                    speculative=catalog.SpeculativeConfig(
                        spec_type="draft-model",
                        draft_artifact="./mlx-draft",
                        draft_max_tokens=4,
                    ),
                ),
                "gemma": catalog.CatalogEntry(
                    name="gemma",
                    backend="ollama",
                    description="Ollama",
                    how_it_works="ollama",
                    prepare="pull",
                    executable=str(fake_bin),
                    model_store="./ollama",
                    model="gemma3:1b",
                    context_size=2048,
                ),
                "studio": catalog.CatalogEntry(
                    name="studio",
                    backend="lm-studio",
                    description="Studio",
                    how_it_works="studio",
                    prepare="gui",
                    server_port=1234,
                    model="org/model",
                    context_size=4096,
                    token_file="./token.txt",
                ),
            },
        )
        cfg = catalog.to_server_config(cat, env={})
        self.assertTrue(Path(cfg["models"]["mlx-spec"]["draftArtifact"]).is_absolute())
        self.assertEqual(cfg["models"]["mlx-spec"]["draftMaxTokens"], 4)
        self.assertEqual(cfg["models"]["gemma"]["model"], "gemma3:1b")
        self.assertTrue(Path(cfg["models"]["studio"]["tokenFile"]).is_absolute())
        with self.assertRaises(ValueError):
            catalog.to_server_config(
                cat, env={}, model_names=["gemma"], public_alias="BadUpper"
            )
        with self.assertRaises(ValueError):
            catalog.to_server_config(
                cat, env={}, model_names=["gemma", "studio"], public_alias="local-llm"
            )


if __name__ == "__main__":
    unittest.main()
