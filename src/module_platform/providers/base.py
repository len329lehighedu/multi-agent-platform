"""Vendor-neutral model-provider contract."""

import json
import re
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ModelRequest:
    run_id: str
    agent_id: str
    system_prompt: str
    messages: tuple[dict, ...]
    tools: tuple[dict, ...] = ()
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ModelResponse:
    text: str
    structured_output: dict | None = None
    tool_calls: tuple[dict, ...] = ()
    usage: dict = field(default_factory=dict)
    provider_metadata: dict = field(default_factory=dict)


class ModelProvider(Protocol):
    def generate(self, request: ModelRequest) -> ModelResponse: ...


class ProviderNotConfigured(RuntimeError):
    pass


class ProviderError(RuntimeError):
    """A provider call failed; the message is safe to show to the user.

    `partial` is the text received before the call stopped (an answer cut off at the output limit), so the caller can
    keep what was complete instead of asking for all of it again."""

    def __init__(self, message: str = "", partial: str = ""):
        super().__init__(message)
        self.partial = partial


class DisabledProvider:
    def generate(self, request: ModelRequest) -> ModelResponse:
        raise ProviderNotConfigured("No model provider is configured for this foundation build")


_ESCAPE = re.compile(r'\\(["\\/bfnrtu])|\\')  # a valid escape (kept whole, so `\\\\` stays a pair) or a lone backslash


def _fix_escapes(text: str) -> str:
    return _ESCAPE.sub(lambda m: m.group(0) if m.group(1) else "\\\\", text)


def loads_lenient(text: str):
    """json.loads for model output: raw control characters inside strings are allowed, and a backslash that starts no
    valid JSON escape (`\\d` in a regex written into a file's content) is read as a literal backslash.
    Tries the whole text, then its outermost {...}, then the first complete object with whatever follows it ignored
    (a stray closing brace after the object was the commonest unreadable reply), then the text with its last one to three
    closing brackets added (a live ruling was lost for one missing brace). Returns None when nothing parses."""
    text = (text or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    candidates = [text]
    if "{" in text:
        candidates.append(text[text.find("{"):text.rfind("}") + 1])
    for candidate in candidates:
        for attempt in (candidate, _fix_escapes(candidate)):
            try:
                return json.loads(attempt, strict=False)
            except (json.JSONDecodeError, ValueError):
                continue
    if "{" in text:
        decoder = json.JSONDecoder(strict=False)
        for attempt in (text, _fix_escapes(text)):
            try:
                return decoder.raw_decode(attempt, attempt.find("{"))[0]
            except (json.JSONDecodeError, ValueError):
                continue
        missing = _missing_brackets(text[text.find("{"):])
        if missing:
            for attempt in (text, _fix_escapes(text)):
                try:
                    return json.loads(attempt[attempt.find("{"):] + missing, strict=False)
                except (json.JSONDecodeError, ValueError):
                    continue
    return None


def _missing_brackets(text: str, most: int = 3) -> str:
    """The closing brackets a reply forgot at its very end; "" when it stops inside a string (it was cut off, not finished)
    or more than `most` are open."""
    open_, in_string, escaped = [], False, False
    for char in text:
        if in_string:
            in_string, escaped = (escaped or char != '"'), (char == "\\" and not escaped)
        elif char == '"':
            in_string = True
        elif char in "{[":
            open_.append("}" if char == "{" else "]")
        elif char in "}]":
            if not open_ or open_.pop() != char:
                return ""
    return "" if in_string or len(open_) > most else "".join(reversed(open_))
