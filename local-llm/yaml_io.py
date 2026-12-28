"""Zero-dependency safe YAML subset parser and serializer for Local LLM configs."""

from __future__ import annotations

import json
import math
import re
from typing import Any

MAX_YAML_BYTES = 1024 * 1024
MAX_DEPTH = 32

_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_FLOAT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$")
_PLAIN_SAFE_RE = re.compile(r"^[A-Za-z0-9_./:@+-][A-Za-z0-9 _./:@+-]*$")
_RESERVED_SCALARS = frozenset(
    {"true", "false", "null", "~", "yes", "no", "on", "off", "y", "n"}
)


class YamlError(ValueError):
    """Raised when YAML input violates syntax, safety, or nesting bounds."""


def _strip_comment(text: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(text):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
        elif in_single:
            if char == "'":
                in_single = False
        else:
            if char == '"':
                in_double = True
            elif char == "'":
                in_single = True
            elif char == "#" and (index == 0 or text[index - 1].isspace()):
                return text[:index].rstrip()
    return text.rstrip()


def _split_key_value(content: str) -> tuple[str, str] | None:
    in_single = False
    in_double = False
    escaped = False
    flow_depth = 0
    for index, char in enumerate(content):
        if in_double:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
        elif in_single:
            if char == "'":
                in_single = False
        else:
            if char == '"':
                in_double = True
            elif char == "'":
                in_single = True
            elif char in "[{":
                flow_depth += 1
            elif char in "]}":
                flow_depth = max(0, flow_depth - 1)
            elif (
                flow_depth == 0
                and char == ":"
                and (index + 1 == len(content) or content[index + 1].isspace())
            ):
                key_raw = content[:index].strip()
                val_raw = content[index + 1 :].strip()
                if not key_raw:
                    raise YamlError("Empty mapping key.")
                return key_raw, val_raw
    return None


def _parse_key(raw: str) -> str:
    if raw.startswith("!"):
        raise YamlError("YAML tags are not permitted.")
    if raw.startswith('"'):
        try:
            key = json.loads(raw)
        except ValueError as exc:
            raise YamlError(f"Invalid double-quoted key: {raw}") from exc
        if not isinstance(key, str):
            raise YamlError("Mapping keys must be strings.")
        return key
    if raw.startswith("'"):
        if len(raw) < 2 or not raw.endswith("'"):
            raise YamlError(f"Unterminated single-quoted key: {raw}")
        return raw[1:-1].replace("''", "'")
    return raw


def _split_flow_items(inner: str) -> list[str]:
    items: list[str] = []
    current: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    depth = 0
    for char in inner:
        if in_double:
            current.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_double = False
            continue
        if in_single:
            current.append(char)
            if char == "'":
                in_single = False
            continue
        if char == '"':
            in_double = True
            current.append(char)
        elif char == "'":
            in_single = True
            current.append(char)
        elif char in "[{":
            depth += 1
            current.append(char)
        elif char in "]}":
            depth -= 1
            if depth < 0:
                raise YamlError("Unbalanced flow delimiter.")
            current.append(char)
        elif char == "," and depth == 0:
            items.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    if in_single or in_double or depth != 0:
        raise YamlError("Unterminated flow collection or quote.")
    tail = "".join(current).strip()
    if tail:
        items.append(tail)
    return items


def _parse_scalar(raw: str, depth: int) -> Any:
    if depth > MAX_DEPTH:
        raise YamlError("YAML nesting depth exceeded.")
    if raw.startswith("!"):
        raise YamlError("YAML tags are not permitted.")
    if raw == "{}":
        return {}
    if raw == "[]":
        return []
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item, depth + 1) for item in _split_flow_items(inner)]
    if raw.startswith("{") and raw.endswith("}"):
        inner = raw[1:-1].strip()
        if not inner:
            return {}
        result: dict[str, Any] = {}
        for item in _split_flow_items(inner):
            pair = _split_key_value(item)
            if pair is None:
                raise YamlError(f"Invalid flow mapping entry: {item}")
            key = _parse_key(pair[0])
            if key in result:
                raise YamlError(f"Duplicate mapping key: {key}")
            result[key] = _parse_scalar(pair[1], depth + 1) if pair[1] else None
        return result
    if raw.startswith('"'):
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise YamlError(f"Invalid double-quoted string: {raw}") from exc
    if raw.startswith("'"):
        if len(raw) < 2 or not raw.endswith("'"):
            raise YamlError(f"Unterminated single-quoted string: {raw}")
        return raw[1:-1].replace("''", "'")
    lower = raw.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower in ("null", "~"):
        return None
    if _INT_RE.fullmatch(raw):
        return int(raw)
    if _FLOAT_RE.fullmatch(raw) and ("." in raw or "e" in lower):
        value = float(raw)
        if not math.isfinite(value):
            raise YamlError(f"Non-finite float value: {raw}")
        return value
    return raw


class _Parser:
    def __init__(self, text: str) -> None:
        self.lines = text.splitlines()
        self.pos = 0

    def _peek_significant(self) -> tuple[int, int, str] | None:
        index = self.pos
        while index < len(self.lines):
            raw_line = self.lines[index]
            if "\t" in raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))]:
                raise YamlError(f"Tab indentation is not allowed on line {index + 1}.")
            stripped = _strip_comment(raw_line)
            if stripped.strip() and stripped.strip() not in ("---", "..."):
                indent = len(raw_line) - len(raw_line.lstrip(" "))
                return index, indent, stripped[indent:]
            index += 1
        return None

    def _parse_block_scalar(self, parent_indent: int, indicator: str) -> str:
        folded = indicator.startswith(">")
        chomp = (
            "strip"
            if indicator.endswith("-")
            else "keep"
            if indicator.endswith("+")
            else "clip"
        )
        raw_lines: list[str] = []
        block_indent: int | None = None
        while self.pos < len(self.lines):
            line = self.lines[self.pos]
            if not line.strip():
                raw_lines.append("")
                self.pos += 1
                continue
            indent = len(line) - len(line.lstrip(" "))
            if block_indent is None:
                if indent <= parent_indent:
                    break
                block_indent = indent
            elif indent < block_indent:
                break
            raw_lines.append(line[block_indent:])
            self.pos += 1

        trailing_empty = 0
        while raw_lines and raw_lines[-1] == "":
            raw_lines.pop()
            trailing_empty += 1

        if not raw_lines:
            return "\n" * trailing_empty if chomp == "keep" else ""

        if folded:
            paragraphs: list[str] = []
            buffer: list[str] = []
            for entry in raw_lines:
                if entry == "":
                    if buffer:
                        paragraphs.append(" ".join(buffer))
                        buffer = []
                    paragraphs.append("")
                else:
                    buffer.append(entry)
            if buffer:
                paragraphs.append(" ".join(buffer))
            text = "\n".join(paragraphs)
        else:
            text = "\n".join(raw_lines)

        if chomp == "strip":
            return text
        if chomp == "keep":
            return text + "\n" + ("\n" * trailing_empty)
        return text + "\n"

    def parse_node(self, min_indent: int, depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise YamlError("YAML nesting depth exceeded.")
        info = self._peek_significant()
        if info is None:
            return None
        index, indent, content = info
        if indent < min_indent:
            return None
        self.pos = index
        if content == "-" or content.startswith("- "):
            return self._parse_sequence(indent, depth)
        if _split_key_value(content) is not None:
            return self._parse_mapping(indent, depth)
        self.pos += 1
        return _parse_scalar(content, depth)

    def _parse_sequence(self, seq_indent: int, depth: int) -> list[Any]:
        if depth > MAX_DEPTH:
            raise YamlError("YAML nesting depth exceeded.")
        items: list[Any] = []
        while True:
            info = self._peek_significant()
            if info is None:
                break
            index, indent, content = info
            if indent < seq_indent:
                break
            if indent > seq_indent:
                raise YamlError(f"Unexpected indentation on line {index + 1}.")
            if not (content == "-" or content.startswith("- ")):
                break
            self.pos = index + 1
            after_dash = content[1:].lstrip(" ") if len(content) > 1 else ""
            if not after_dash:
                items.append(self.parse_node(seq_indent + 1, depth + 1))
            elif after_dash in ("|", "|-", "|+", ">", ">-"):
                items.append(self._parse_block_scalar(seq_indent, after_dash))
            elif _split_key_value(after_dash) is not None:
                item_indent = seq_indent + (len(content) - len(after_dash))
                items.append(
                    self._parse_inline_mapping(
                        after_dash, item_indent, seq_indent, depth + 1
                    )
                )
            else:
                items.append(_parse_scalar(after_dash, depth + 1))
        return items

    def _parse_inline_mapping(
        self, first_pair_text: str, item_indent: int, seq_indent: int, depth: int
    ) -> dict[str, Any]:
        if depth > MAX_DEPTH:
            raise YamlError("YAML nesting depth exceeded.")
        mapping: dict[str, Any] = {}
        pair = _split_key_value(first_pair_text)
        if pair is None:
            raise YamlError("Invalid mapping inside sequence item.")
        key_raw, val_raw = pair
        key = _parse_key(key_raw)
        mapping[key] = self._parse_value(val_raw, seq_indent, depth + 1)
        while True:
            info = self._peek_significant()
            if info is None:
                break
            index, indent, content = info
            if indent < item_indent:
                break
            if indent > item_indent:
                raise YamlError(f"Unexpected indentation on line {index + 1}.")
            next_pair = _split_key_value(content)
            if next_pair is None:
                break
            self.pos = index + 1
            next_key = _parse_key(next_pair[0])
            if next_key in mapping:
                raise YamlError(f"Duplicate mapping key: {next_key}")
            mapping[next_key] = self._parse_value(next_pair[1], indent, depth + 1)
        return mapping

    def _parse_mapping(self, map_indent: int, depth: int) -> dict[str, Any]:
        if depth > MAX_DEPTH:
            raise YamlError("YAML nesting depth exceeded.")
        mapping: dict[str, Any] = {}
        while True:
            info = self._peek_significant()
            if info is None:
                break
            index, indent, content = info
            if indent < map_indent:
                break
            if indent > map_indent:
                raise YamlError(f"Unexpected indentation on line {index + 1}.")
            pair = _split_key_value(content)
            if pair is None:
                raise YamlError(f"Expected mapping entry on line {index + 1}.")
            self.pos = index + 1
            key = _parse_key(pair[0])
            if key in mapping:
                raise YamlError(f"Duplicate mapping key: {key}")
            mapping[key] = self._parse_value(pair[1], map_indent, depth + 1)
        return mapping

    def _parse_value(self, val_raw: str, parent_indent: int, depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise YamlError("YAML nesting depth exceeded.")
        if val_raw in ("|", "|-", "|+", ">", ">-"):
            return self._parse_block_scalar(parent_indent, val_raw)
        if val_raw:
            return _parse_scalar(val_raw, depth)
        info = self._peek_significant()
        if info is None:
            return None
        _, next_indent, next_content = info
        if next_indent < parent_indent:
            return None
        if next_indent == parent_indent and not (
            next_content == "-" or next_content.startswith("- ")
        ):
            return None
        return self.parse_node(next_indent, depth)


def loads(text: str) -> Any:
    """Safely parse a bounded YAML subset into Python dicts, lists, and scalars."""
    if not isinstance(text, str):
        raise YamlError("YAML input must be a string.")
    if len(text.encode("utf-8")) > MAX_YAML_BYTES:
        raise YamlError("YAML input exceeds maximum allowed size.")
    parser = _Parser(text)
    result = parser.parse_node(0, 0)
    if parser._peek_significant() is not None:
        raise YamlError("Unexpected trailing YAML content.")
    return result


def _format_key(key: str) -> str:
    if (
        not key
        or key.lower() in _RESERVED_SCALARS
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", key)
    ):
        return json.dumps(key, ensure_ascii=False)
    return key


def _format_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise YamlError("Cannot serialize non-finite float to YAML.")
        return str(value)
    if isinstance(value, str):
        if (
            not value
            or value.strip() != value
            or value.lower() in _RESERVED_SCALARS
            or _INT_RE.fullmatch(value)
            or (_FLOAT_RE.fullmatch(value) and ("." in value or "e" in value.lower()))
            or not _PLAIN_SAFE_RE.fullmatch(value)
            or ": " in value
            or " #" in value
            or value.startswith(
                (
                    "-",
                    "?",
                    ":",
                    ",",
                    "[",
                    "]",
                    "{",
                    "}",
                    "#",
                    "&",
                    "*",
                    "!",
                    "|",
                    ">",
                    "'",
                    '"',
                    "%",
                    "@",
                    "`",
                )
            )
        ):
            return json.dumps(value, ensure_ascii=False)
        return value
    raise YamlError(f"Unsupported YAML value type: {type(value).__name__}")


def _can_emit_block_scalar(value: str) -> bool:
    if "\r" in value:
        return False
    body = value[:-1] if value.endswith("\n") else value
    lines = body.split("\n")
    first_non_empty = next((line for line in lines if line), None)
    if first_non_empty is None:
        return False
    if first_non_empty[0].isspace():
        return False
    return all(ch.isprintable() or ch == "\n" for ch in value)


def _dump_lines(value: Any, indent: int, depth: int) -> list[str]:
    if depth > MAX_DEPTH:
        raise YamlError("YAML serialization depth exceeded.")
    prefix = " " * indent
    if isinstance(value, dict):
        if not value:
            return [f"{prefix}{{}}"]
        lines: list[str] = []
        for raw_key, item in value.items():
            if not isinstance(raw_key, str):
                raise YamlError("YAML mapping keys must be strings.")
            key = _format_key(raw_key)
            if isinstance(item, str) and "\n" in item and _can_emit_block_scalar(item):
                indicator = "|+" if item.endswith("\n") else "|-"
                body = item[:-1] if item.endswith("\n") else item
                lines.append(f"{prefix}{key}: {indicator}")
                for line in body.split("\n"):
                    lines.append(f"{prefix}  {line}" if line else "")
            elif isinstance(item, dict) and item:
                lines.append(f"{prefix}{key}:")
                lines.extend(_dump_lines(item, indent + 2, depth + 1))
            elif isinstance(item, list) and item:
                lines.append(f"{prefix}{key}:")
                lines.extend(_dump_lines(item, indent + 2, depth + 1))
            elif isinstance(item, dict):
                lines.append(f"{prefix}{key}: {{}}")
            elif isinstance(item, list):
                lines.append(f"{prefix}{key}: []")
            else:
                lines.append(f"{prefix}{key}: {_format_scalar(item)}")
        return lines
    if isinstance(value, list):
        if not value:
            return [f"{prefix}[]"]
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                child = _dump_lines(item, indent + 2, depth + 1)
                first = child[0][indent + 2 :]
                lines.append(f"{prefix}- {first}")
                lines.extend(child[1:])
            elif isinstance(item, list) and item:
                lines.append(f"{prefix}-")
                lines.extend(_dump_lines(item, indent + 2, depth + 1))
            elif (
                isinstance(item, str) and "\n" in item and _can_emit_block_scalar(item)
            ):
                indicator = "|+" if item.endswith("\n") else "|-"
                body = item[:-1] if item.endswith("\n") else item
                lines.append(f"{prefix}- {indicator}")
                for line in body.split("\n"):
                    lines.append(f"{prefix}  {line}" if line else "")
            elif isinstance(item, dict):
                lines.append(f"{prefix}- {{}}")
            elif isinstance(item, list):
                lines.append(f"{prefix}- []")
            else:
                lines.append(f"{prefix}- {_format_scalar(item)}")
        return lines
    return [f"{prefix}{_format_scalar(value)}"]


def dumps(value: Any) -> str:
    """Serialize Python dicts, lists, and scalars to clean YAML."""
    return "\n".join(_dump_lines(value, 0, 0)) + "\n"
