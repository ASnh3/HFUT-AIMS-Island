"""Extract token usage from OpenAI/Anthropic-compatible responses."""

from __future__ import annotations

import json
from typing import Any


def _as_non_negative_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def normalize_usage(usage: Any) -> tuple[int, int, int] | None:
    """Return (input, output, total) for a usage-like mapping."""
    if not isinstance(usage, dict):
        return None
    recognized = any(
        key in usage
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "input_tokens",
            "output_tokens",
            "total_tokens",
        )
    )
    if not recognized:
        return None
    input_tokens = _as_non_negative_int(
        usage.get("prompt_tokens", usage.get("input_tokens", 0))
    )
    output_tokens = _as_non_negative_int(
        usage.get("completion_tokens", usage.get("output_tokens", 0))
    )
    raw_total = _as_non_negative_int(usage.get("total_tokens", 0))
    total_tokens = raw_total if raw_total > 0 else input_tokens + output_tokens
    return input_tokens, output_tokens, total_tokens


def _candidate_usages(obj: Any) -> list[dict[str, Any]]:
    """Collect usage blocks from common response/event shapes."""
    found: list[dict[str, Any]] = []
    if not isinstance(obj, dict):
        return found
    for key in ("usage",):
        value = obj.get(key)
        if isinstance(value, dict):
            found.append(value)
    for parent_key in ("response", "message"):
        parent = obj.get(parent_key)
        if isinstance(parent, dict) and isinstance(parent.get("usage"), dict):
            found.append(parent["usage"])
    return found


def extract_usage_json(payload: Any) -> tuple[int, int, int] | None:
    """Extract usage from a completed JSON response."""
    for candidate in _candidate_usages(payload):
        normalized = normalize_usage(candidate)
        if normalized is not None:
            return normalized
    return None


class UsageAccumulator:
    """Combine cumulative usage snapshots across streaming events."""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.explicit_total = 0
        self.found = False

    def consider(self, usage: Any) -> None:
        normalized = normalize_usage(usage)
        if normalized is None:
            return
        input_tokens, output_tokens, total_tokens = normalized
        self.found = True
        self.input_tokens = max(self.input_tokens, input_tokens)
        self.output_tokens = max(self.output_tokens, output_tokens)
        self.explicit_total = max(self.explicit_total, total_tokens)

    def result(self) -> tuple[int, int, int] | None:
        if not self.found:
            return None
        combined = self.input_tokens + self.output_tokens
        total = max(self.explicit_total, combined)
        return self.input_tokens, self.output_tokens, total


class SSEUsageParser:
    """Incremental Server-Sent Events parser that ignores non-JSON frames."""

    def __init__(self) -> None:
        self._buffer = b""
        self._data_lines: list[bytes] = []
        self._accumulator = UsageAccumulator()

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        self._buffer += chunk
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                break
            line = self._buffer[:newline]
            self._buffer = self._buffer[newline + 1 :]
            if line.endswith(b"\r"):
                line = line[:-1]
            self._handle_line(line)

    def _handle_line(self, line: bytes) -> None:
        if line == b"":
            self._dispatch_event()
            return
        if line.startswith(b":"):
            return
        if line.startswith(b"data:"):
            value = line[5:]
            if value.startswith(b" "):
                value = value[1:]
            self._data_lines.append(value)

    def _dispatch_event(self) -> None:
        if not self._data_lines:
            return
        data = b"\n".join(self._data_lines).strip()
        self._data_lines = []
        if not data or data == b"[DONE]":
            return
        try:
            obj = json.loads(data.decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            return
        if isinstance(obj, dict):
            for candidate in _candidate_usages(obj):
                self._accumulator.consider(candidate)

    def finish(self) -> tuple[int, int, int] | None:
        if self._buffer:
            line = self._buffer
            if line.endswith(b"\r"):
                line = line[:-1]
            self._buffer = b""
            self._handle_line(line)
            self._handle_line(b"")
        else:
            self._dispatch_event()
        return self._accumulator.result()


def is_inference_path(relative_path: str) -> bool:
    """Whether a /v1 request can consume billable model tokens."""
    clean = relative_path.split("?", 1)[0].strip("/")
    if clean in ("models", "model") or clean.startswith("models/"):
        return False
    prefixes = (
        "chat/",
        "completions",
        "responses",
        "messages",
        "embeddings",
        "images/",
        "audio/",
        "rerank",
        "score",
        "moderations",
        "videos/",
        "complete",
    )
    return clean.startswith(prefixes)
