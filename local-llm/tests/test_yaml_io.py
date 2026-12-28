from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class YamlCodecTests(unittest.TestCase):
    def test_parses_nested_mappings_lists_scalars_and_block_strings(self) -> None:
        import yaml_io

        sample = """
# Top-level comment
version: 1
port: 8080
enabled: true
ratio: 0.75
nothing: null
inline_list: ["stop", "user"]
empty_map: {}
empty_list: []
models:
  ripple-fast:
    backend: llama.cpp
    contextSize: 2048
    opt_in_only: false
    tags:
      - dense
      - "65b"
    prepare: |
      Run this command:
        hf download AtomicChat/Ripple-65B-Preview-GGUF

      Then verify the file exists.
  gemma:
    backend: ollama
    prepare: |-
      ollama pull gemma3:1b
"""
        parsed = yaml_io.loads(sample)
        self.assertEqual(parsed["version"], 1)
        self.assertEqual(parsed["port"], 8080)
        self.assertIs(parsed["enabled"], True)
        self.assertEqual(parsed["ratio"], 0.75)
        self.assertIsNone(parsed["nothing"])
        self.assertEqual(parsed["inline_list"], ["stop", "user"])
        self.assertEqual(parsed["empty_map"], {})
        self.assertEqual(parsed["empty_list"], [])
        ripple = parsed["models"]["ripple-fast"]
        self.assertEqual(ripple["backend"], "llama.cpp")
        self.assertEqual(ripple["contextSize"], 2048)
        self.assertIs(ripple["opt_in_only"], False)
        self.assertEqual(ripple["tags"], ["dense", "65b"])
        self.assertEqual(
            ripple["prepare"],
            "Run this command:\n  hf download AtomicChat/Ripple-65B-Preview-GGUF\n\nThen verify the file exists.\n",
        )
        self.assertEqual(parsed["models"]["gemma"]["prepare"], "ollama pull gemma3:1b")

    def test_parses_list_of_mappings_used_by_librechat_and_compose(self) -> None:
        import yaml_io

        sample = """
endpoints:
  custom:
    - name: "Local LLM"
      apiKey: "${LOCAL_LLM_API_KEY}"
      baseURL: "http://host.docker.internal:8080/v1"
      models:
        default:
          - "ripple-fast"
          - "gemma-3-1b"
        fetch: true
      dropParams:
        - "frequency_penalty"
        - "presence_penalty"
"""
        parsed = yaml_io.loads(sample)
        custom = parsed["endpoints"]["custom"]
        self.assertEqual(len(custom), 1)
        self.assertEqual(custom[0]["name"], "Local LLM")
        self.assertEqual(custom[0]["apiKey"], "${LOCAL_LLM_API_KEY}")
        self.assertEqual(custom[0]["models"]["default"], ["ripple-fast", "gemma-3-1b"])
        self.assertIs(custom[0]["models"]["fetch"], True)
        self.assertEqual(
            custom[0]["dropParams"], ["frequency_penalty", "presence_penalty"]
        )

    def test_rejects_duplicate_keys_and_unsafe_tags(self) -> None:
        import yaml_io

        with self.assertRaises(yaml_io.YamlError):
            yaml_io.loads("a: 1\na: 2\n")
        with self.assertRaises(yaml_io.YamlError):
            yaml_io.loads("cmd: !!python/object/apply:os.system ['echo hi']\n")
        with self.assertRaises(yaml_io.YamlError):
            yaml_io.loads("bad: !custom value\n")

    def test_enforces_size_and_nesting_bounds(self) -> None:
        import yaml_io

        with self.assertRaises(yaml_io.YamlError):
            yaml_io.loads("a: " + ("x" * (yaml_io.MAX_YAML_BYTES + 1)))
        deep = "".join(f"{'  ' * i}k{i}:\n" for i in range(yaml_io.MAX_DEPTH + 4))
        with self.assertRaises(yaml_io.YamlError):
            yaml_io.loads(deep + f"{'  ' * (yaml_io.MAX_DEPTH + 4)}leaf: 1\n")

    def test_dumps_round_trips_nested_structures_and_multiline_strings(self) -> None:
        import yaml_io

        document = {
            "version": "1.2.1",
            "cache": True,
            "endpoints": {
                "custom": [
                    {
                        "name": "Local LLM",
                        "apiKey": "${LOCAL_LLM_API_KEY}",
                        "baseURL": "http://127.0.0.1:8080/v1",
                        "models": {"default": ["ripple-fast", "gemma"], "fetch": True},
                        "titleConvo": False,
                        "notes": "Line one\nLine two: with colon",
                    }
                ]
            },
            "emptyList": [],
            "emptyMap": {},
            "nullable": None,
        }
        rendered = yaml_io.dumps(document)
        self.assertEqual(yaml_io.loads(rendered), document)

    def test_parses_top_level_and_sequence_flow_collections(self) -> None:
        import yaml_io

        self.assertEqual(yaml_io.loads("{a: 1, b: [2, 3]}\n"), {"a": 1, "b": [2, 3]})
        self.assertEqual(yaml_io.loads("- {a: 1}\n- {b: 2}\n"), [{"a": 1}, {"b": 2}])
        self.assertEqual(yaml_io.loads("a: 1\n"), {"a": 1})
        self.assertEqual(yaml_io.loads("- a: 1\n"), [{"a": 1}])

    def test_dumps_round_trips_trailing_newlines_and_leading_indent(self) -> None:
        import yaml_io

        for sample in (
            {"notes": "a\n\n"},
            {"notes": "a\n\n\n"},
            {"notes": "\n"},
            {"notes": " a\nb"},
            {"notes": " a\nb\n", "after": "ok"},
            ["a\n\n", "\n", " a\nb"],
        ):
            rendered = yaml_io.dumps(sample)
            self.assertEqual(yaml_io.loads(rendered), sample, f"Failed for {sample!r}")

    def test_parses_folded_scalars_quoted_keys_and_rejects_inline_duplicates(
        self,
    ) -> None:
        import yaml_io

        doc = yaml_io.loads(
            """
"quoted:key": 'it''s ok'
summary: >-
  first line
  second line

  new paragraph
"""
        )
        self.assertEqual(doc["quoted:key"], "it's ok")
        self.assertEqual(doc["summary"], "first line second line\n\nnew paragraph")
        with self.assertRaises(yaml_io.YamlError):
            yaml_io.loads("- a: 1\n  a: 2\n")


if __name__ == "__main__":
    unittest.main()
