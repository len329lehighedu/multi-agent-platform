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


# The people of a team may write to the agents in any language; what the agents write is read by all of them, and by the next agents.
ENGLISH = ("\n\nLanguage: write everything in English, whatever language the user or an earlier message uses: messages, questions and their "
           "options, titles, artifacts, code, comments, file names and every text a learner sees.")


def system_text(request: ModelRequest) -> str:
    """The system prompt a provider sends: every agent and every step works in English."""
    return request.system_prompt + ENGLISH


class ModelProvider(Protocol):
    def generate(self, request: ModelRequest) -> ModelResponse: ...


class ProviderError(RuntimeError):
    """A provider call failed; the message is safe to show to the user.

    `partial` is the text received before the call stopped (an answer cut off at the output limit), so the caller can
    keep what was complete instead of asking for all of it again."""

    def __init__(self, message: str = "", partial: str = ""):
        super().__init__(message)
        self.partial = partial


def account_problem(error: Exception, vendor: str, key_name: str) -> str | None:
    """The message for a refusal that only a person can end, or None for any other error.

    An empty balance, a spending limit and a wrong key looked alike ("Error code: 400 ...") and were shown as something
    unexpected. The words here are what healing.py (never retry) and recovery.py (which card) look for. The vendor's own
    text is left out for a wrong key (OpenAI's repeats part of it) and kept for a 403, which can also mean a blocked country."""
    text, status = str(error), getattr(error, "status_code", None)
    if re.search(r"credit balance is too low|insufficient_quota|billing_error", text, re.I):
        return f"No credit left on the {vendor} account that {key_name} belongs to (HTTP {status})."
    limit = re.search(r"reached your [\w ]*usage limits?[^'\"}]*", text, re.I)
    if limit:
        return f"Spending limit reached for {key_name}, set in the {vendor} account: you have {limit.group(0).strip()}"
    if status in (401, 403):
        why = f" ({re.sub(r'sk-[^ ]+', 'the key', text)[:200]})" if status == 403 else ""
        return f"API key rejected by {vendor} (HTTP {status}): check {key_name} in the .env file.{why}"
    return None


_ESCAPE = re.compile(r'\\(["\\/bfnrtu])|\\')  # a valid escape (kept whole, so `\\\\` stays a pair) or a lone backslash


def _fix_escapes(text: str) -> str:
    return _ESCAPE.sub(lambda m: m.group(0) if m.group(1) else "\\\\", text)


# A string (kept whole, also one that never ends: tried again from every quote in it, a file of 100,000 characters took half a minute) or a
# comma before a closing bracket.
_SPARE_COMMA = re.compile(r'("(?:\\.|[^"\\])*+"?)|,(?=\s*[}\]])', re.S)


def loads_lenient(text: str):
    """The object a model's answer holds, or None. After `_loads` it is tried without commas before a closing bracket, and from each
    brace on, for an answer that begins with a sentence such as "I kept {x} as it is" or "The default is {"rate": 0.1}"."""
    text, other = text or "", None
    for version in dict.fromkeys((text, _SPARE_COMMA.sub(lambda m: m[1] or "", text))):
        found = _loads(version)
        if isinstance(found, dict) and "message" in found:
            return found
        other = other or found
        for whole in dict.fromkeys((version, _fix_escapes(version))):
            for brace in re.finditer(r'\{(?=\s*")', whole):
                try:
                    found = json.JSONDecoder(strict=False).raw_decode(whole, brace.start())[0]
                except (json.JSONDecodeError, ValueError):
                    continue
                if "message" in found and found.keys() & {"artifact", "question"}:  # an agent's whole reply, not an object inside one
                    return found
    return other


def _loads(text: str):
    """json.loads for model output: raw control characters inside strings are allowed, and a backslash that starts no
    valid JSON escape (`\\d` in a regex written into a file's content) is read as a literal backslash.
    Tries the whole text, then its outermost {...}, then the first complete object with whatever follows it ignored
    (a stray closing brace after the object was the commonest unreadable reply), then the text with its last one to three
    closing brackets added (a live ruling was lost for one missing brace). Returns None when nothing parses."""
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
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
