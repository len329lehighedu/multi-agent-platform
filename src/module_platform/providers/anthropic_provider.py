"""Anthropic (Claude) adapter for the vendor-neutral ModelProvider contract.

Models by tier: the agent manifest marks each agent "fast" or "strong".
  fast   -> CLAUDE_MODEL_FAST   (default claude-haiku-5-5)
  strong -> CLAUDE_MODEL_STRONG, else CLAUDE_MODEL (default claude-sonnet-5-5)
Fixing a build (request metadata `purpose`) uses the agent's own tier unless one of these names a model, at
CLAUDE_EFFORT_REPAIR (default low):
  diagnosis   -> CLAUDE_MODEL_DIAGNOSIS    why tests still fail, and whether a criterion is reachable
  hard_repair -> CLAUDE_MODEL_HARD_REPAIR  repairs after the first rounds did not help (default: the strong model)
  any of them -> CLAUDE_MODEL_REPAIR       every repair, the first ones too

Every call is priced from its real usage and added to a persistent ledger. Calls stop with a
clear error once the ledger reaches the total budget (CLAUDE_BUDGET_USD, default 90) or one
project reaches its module budget (CLAUDE_MODULE_BUDGET_USD, default 1.00), so a runaway loop
cannot overspend the agreed API credit.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import nullcontext
from pathlib import Path
from threading import Lock

from ..files import locked, replace_file
from ..native import use_plain_jiter
from .base import ModelRequest, ModelResponse, ProviderError, account_problem, loads_lenient, system_text

# USD per 1M tokens: (input, output, cache read). Cache writes (5 min) cost 1.25x input.
# Haiku has a higher price above 100K prompt tokens.
PRICES = {
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache": 0.01, "big_in": 0.50, "big_out": 2.50},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache": 0.10},
    "claude-sonnet-5-6": {"in": 2.00, "out": 10.00, "cache": 0.10},
    "claude-opus-5-5": {"in": 4.00, "out": 20.00, "cache": 0.20},
}
DEFAULTS = {"fast": "claude-haiku-5-5", "strong": "claude-sonnet-5-5"}
EFFORT = {"fast": "medium", "strong": "medium"}
PURPOSES = ("repair", "hard_repair", "diagnosis")
WORK_TURNS, WORK_USD, WORK_SECONDS = 30, 0.40, 480  # limits of one conversation with tools (`work`)
LAST_TURNS = 4  # steps before the end at which the model is told to come to one


def model_label(model: str) -> str:
    """claude-sonnet-5-5 -> Sonnet 5.5"""
    parts = model.removeprefix("claude-").split("-")
    if len(parts) >= 2 and all(p.isdigit() for p in parts[1:]):
        return f"{parts[0].capitalize()} {'.'.join(parts[1:])}"
    return model


def price_of(model: str) -> dict:
    # Unknown model: price it like the most expensive one so the budget guard fails safe.
    return PRICES.get(model) or PRICES["claude-opus-5-5"]


def cost_usd(model: str, usage: dict) -> float:
    price = price_of(model)
    fresh = usage.get("input_tokens") or 0
    written = usage.get("cache_creation_input_tokens") or 0
    read = usage.get("cache_read_input_tokens") or 0
    out = usage.get("output_tokens") or 0
    big = fresh + written + read > 100_000 and "big_in" in price
    rate_in = price["big_in"] if big else price["in"]
    rate_out = price["big_out"] if big else price["out"]
    return (fresh * rate_in + written * rate_in * 1.25 + read * price["cache"] + out * rate_out) / 1_000_000


LONGEST_TEXT = 200_000  # characters of one text in a request that was refused as too long


def shortened(messages: list[dict]) -> list[dict]:
    """The same messages with the middle of every very long text left out."""
    def cut(text):
        if not isinstance(text, str) or len(text) <= LONGEST_TEXT:
            return text
        head, tail = LONGEST_TEXT * 2 // 3, LONGEST_TEXT // 3
        return f"{text[:head]}\n\n(... {len(text) - head - tail} characters left out: the request was too long ...)\n\n{text[-tail:]}"

    return [{**m, "content": cut(m["content"]) if isinstance(m["content"], str)
             else [{**part, "text": cut(part["text"])} if isinstance(part, dict) and "text" in part else part for part in m["content"]]} for m in messages]


class SpendLedger:
    """Running total of API spend, persisted so a restart does not reset the budget.

    The file is the record, not this object: it is read again before each use and changed under a lock, because two copies
    of the platform on the same data each wrote their own total over the other's, and both budgets were then wrong."""

    def __init__(self, path: Path | None, budget: float, module_budget: float | None = None):
        self.path, self.budget, self.module_budget = path, budget, module_budget
        self.by_project: dict[str, float] = {}
        self._lock = Lock()
        self.total = 0.0
        self.calls = 0
        self.by_model: dict[str, float] = {}
        self.elsewhere: list[dict] = []
        self._read()

    def _read(self) -> None:
        """What the file says now; an unreadable or missing one leaves the figures known here."""
        if not self.path:
            return
        self.elsewhere = self._spent_elsewhere()
        try:
            saved = json.loads(Path(self.path).read_text(encoding="utf-8"))
            total, calls = float(saved.get("total_usd", 0)), int(saved.get("calls", 0))
            by_model, by_project = dict(saved.get("by_model", {})), dict(saved.get("by_project", {}))
        except (OSError, ValueError, TypeError, AttributeError):
            return
        self.total, self.calls, self.by_model, self.by_project = total, calls, by_model, by_project

    def _spent_elsewhere(self) -> list[dict]:
        """Money spent with the same key outside this copy (test rounds on scratch data), written down by hand in
        `spend-elsewhere.json` beside the ledger: [{"label", "usd"}]. It counts against the budget like the rest."""
        try:
            listed = json.loads(Path(self.path).with_name("spend-elsewhere.json").read_text(encoding="utf-8"))
            return [{"label": str(item["label"]), "usd": float(item["usd"])} for item in listed]
        except (OSError, ValueError, TypeError, KeyError):
            return []

    def _all(self) -> float:
        return self.total + sum(item["usd"] for item in self.elsewhere)

    def check(self, project_id: str | None = None) -> None:
        with self._lock:
            self._read()
            if self._all() >= self.budget:
                raise ProviderError(f"API budget reached: ${self._all():.2f} spent of ${self.budget:.2f}. Raise CLAUDE_BUDGET_USD to continue.")
            spent = self.by_project.get(project_id, 0.0) if project_id else 0.0
            if self.module_budget is not None and spent >= self.module_budget:
                raise ProviderError(f"Module budget reached: ${spent:.2f} spent of ${self.module_budget:.2f} on this project. Raise CLAUDE_MODULE_BUDGET_USD to continue.")

    def left(self, project_id: str | None = None) -> float:
        """What can still be spent, on this project and in all."""
        with self._lock:
            self._read()
            own = [] if self.module_budget is None else [self.module_budget - self.by_project.get(project_id, 0.0)]
            return max(0.0, min([self.budget - self._all(), *own]))

    def add(self, model: str, amount: float, project_id: str | None = None) -> float:
        with self._lock, (locked(Path(f"{self.path}.lock")) if self.path else nullcontext()):
            self._read()
            self.total += amount
            if project_id:
                self.by_project[project_id] = round(self.by_project.get(project_id, 0.0) + amount, 6)
            self.calls += 1
            self.by_model[model] = round(self.by_model.get(model, 0.0) + amount, 6)
            if self.path:
                replace_file(Path(self.path), json.dumps(self.snapshot_unlocked(), indent=2))
            return self.total

    def snapshot_unlocked(self) -> dict:
        return {"total_usd": round(self.total, 6), "budget_usd": self.budget, "calls": self.calls, "by_model": self.by_model,
                "module_budget_usd": self.module_budget, "by_project": self.by_project}

    def snapshot(self) -> dict:
        with self._lock:
            self._read()
            return {**self.snapshot_unlocked(), "elsewhere": self.elsewhere, "all_usd": round(self._all(), 6)}


def _listen(stream, request) -> None:
    """Tell `metadata["progress"]` what arrives, piece by piece (see activity). The stream collects the final message as before."""
    progress = request.metadata.get("progress")
    if progress is None or not hasattr(stream, "__iter__"):
        return
    tool = ""
    for event in stream:
        kind = getattr(event, "type", "")
        if kind == "content_block_start":
            tool = getattr(event.content_block, "name", "") if getattr(event.content_block, "type", "") == "tool_use" else ""
            progress("", tool)
        elif kind == "text":
            progress(event.text, "")
        elif kind == "input_json":
            progress(event.partial_json, tool)


class AnthropicProvider:
    def __init__(self, api_key: str | None = None, model: str | None = None, ledger_path: Path | None = None,
                 budget: float | None = None, client=None, debug_dir: Path | None = None, module_budget: float | None = None):
        self._api_key = api_key or os.getenv("CLAUDE_API_KEY")
        self.model = model or os.getenv("CLAUDE_MODEL") or DEFAULTS["strong"]
        self._client = client
        self.debug_dir = Path(debug_dir) if debug_dir else None
        limit = budget if budget is not None else float(os.getenv("CLAUDE_BUDGET_USD", "90"))
        per_module = module_budget if module_budget is not None else float(os.getenv("CLAUDE_MODULE_BUDGET_USD", "1.00"))
        self.ledger = SpendLedger(ledger_path, limit, per_module)

    def _model_for(self, tier: str | None) -> str:
        tier = tier if tier in DEFAULTS else "strong"
        override = os.getenv(f"CLAUDE_MODEL_{tier.upper()}")
        if override:
            return override
        if tier == "fast":
            return DEFAULTS["fast"]
        return self.model if self.model.startswith("claude") else DEFAULTS["strong"]

    def describe(self, tier: str | None) -> dict:
        tier = tier if tier in DEFAULTS else "strong"
        model = self._model_for(tier)
        return {"model": model, "model_label": model_label(model), "effort": os.getenv(f"CLAUDE_EFFORT_{tier.upper()}", EFFORT[tier])}

    def _get_client(self):
        if self._client is None:
            if not self._api_key:
                raise ProviderError("CLAUDE_API_KEY is not set")
            use_plain_jiter()
            from anthropic import Anthropic

            # The SDK backs off and retries overloaded/rate-limited/5xx answers itself; give a busy service a little longer.
            self._client = Anthropic(api_key=self._api_key, max_retries=int(os.getenv("CLAUDE_MAX_RETRIES", "4")))
        return self._client

    def _chosen(self, request: ModelRequest) -> tuple[str, str, str]:
        """(tier, model, effort) for this request."""
        tier = request.metadata.get("tier")
        tier = tier if tier in DEFAULTS else "strong"
        model = self._model_for(tier)
        effort = os.getenv(f"CLAUDE_EFFORT_{tier.upper()}", EFFORT[tier])
        purpose = request.metadata.get("purpose")
        repair_model = (os.getenv(f"CLAUDE_MODEL_{purpose.upper()}") or os.getenv("CLAUDE_MODEL_REPAIR")
                        or (self._model_for("strong") if purpose == "hard_repair" else None)) if purpose in PURPOSES else None
        return (tier, repair_model, os.getenv("CLAUDE_EFFORT_REPAIR", "low")) if repair_model else (tier, model, effort)

    def work(self, request: ModelRequest, call, turns: int = WORK_TURNS, usd: float = WORK_USD, seconds: float = WORK_SECONDS) -> ModelResponse:
        """One conversation in which the model uses `request.tools`; `call(name, input)` answers each tool call with text,
        or with None when the work is done. Stops at whichever limit comes first (`provider_metadata["ended"]`)."""
        project_id = request.metadata.get("project_id")
        _, model, effort = self._chosen(request)
        messages = [{"role": m["role"], "content": m["content"]} for m in request.messages]
        used = dict.fromkeys(("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"), 0)
        spent, total, started, said, ended = 0.0, 0.0, time.monotonic(), "", "limit"
        for turn in range(1, turns + 1):
            self.ledger.check(project_id)
            try:
                with self._get_client().messages.stream(
                        model=model, max_tokens=32000, messages=messages, tools=list(request.tools), output_config={"effort": effort},
                        system=[{"type": "text", "text": system_text(request), "cache_control": {"type": "ephemeral"}}],
                        cache_control={"type": "ephemeral"}) as stream:
                    _listen(stream, request)
                    message = stream.get_final_message()
            except Exception as error:  # vendor exceptions never cross this boundary
                raise ProviderError(account_problem(error, "Claude", "CLAUDE_API_KEY") or f"Claude request failed: {str(error)[:200]}") from error
            counts = {name: getattr(message.usage, name, 0) or 0 for name in used}
            used = {name: used[name] + counts[name] for name in used}
            cost = cost_usd(model, counts)
            spent, total = spent + cost, self.ledger.add(model, cost, project_id)
            if message.stop_reason == "refusal":
                raise ProviderError("Claude declined this request")
            said = "".join(block.text for block in message.content if getattr(block, "type", "") == "text").strip() or said
            messages.append({"role": "assistant", "content": message.content})
            answers, done = [], False
            for block in message.content:
                if getattr(block, "type", "") != "tool_use":
                    continue
                if message.stop_reason == "max_tokens":  # the last call may be cut off: nothing half-written is carried out
                    answer = "NOT DONE: your answer was cut off at the output limit. Do it in smaller steps (edit_file)."
                else:
                    answer = call(block.name, block.input if isinstance(block.input, dict) else {})
                done = done or answer is None
                answers.append({"type": "tool_result", "tool_use_id": block.id, "content": answer or "Done."})
            if done:
                ended = "finished"
                break
            if turn == turns - LAST_TURNS and answers:
                answers.append({"type": "text", "text": f"{LAST_TURNS} steps are left: bring the module to its best state and call finish."})
            messages.append({"role": "user", "content": answers or "Go on with the tools, and call finish when you are done."})
            if spent >= usd or time.monotonic() - started >= seconds:
                break
        return ModelResponse(text=said, usage={**used, "cost_usd": round(spent, 6), "total_spent_usd": round(total, 4), "model": model, "turns": turn},
                             provider_metadata={"provider": "claude", "model": model, "ended": ended})

    def generate(self, request: ModelRequest) -> ModelResponse:
        project_id = request.metadata.get("project_id")
        self.ledger.check(project_id)
        tier, model, effort = self._chosen(request)
        big = str(request.metadata.get("key", "")).startswith("file_set")
        params = dict(
            model=model,
            max_tokens=32000 if big else 16000,
            system=[{"type": "text", "text": system_text(request), "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": m["role"], "content": m["content"]} for m in request.messages],
            output_config={"effort": effort},
            cache_control={"type": "ephemeral"},
        )
        # Fast-tier models write JSON files directly; hidden thinking only burns the output budget.
        # Only Haiku: Sonnet 5.5 and Opus 5.5 refuse disabled thinking.
        # A step that judges asks for it (`think`): shown new pictures and its old notes, Haiku without thinking said three times in four
        # that a bar was still at 0 which stood at 1 in the picture; with thinking, never (2026-12-28; $0.001 more a look).
        if tier == "fast" and "haiku" in model and not request.metadata.get("think") and os.getenv("CLAUDE_THINKING_FAST", "off") == "off":
            params["thinking"] = {"type": "disabled"}
        def ask():
            with self._get_client().messages.stream(**params) as stream:
                _listen(stream, request)
                return stream.get_final_message()

        try:
            try:
                message = ask()
            except Exception as error:
                if "prompt is too long" not in str(error):
                    raise
                params["messages"] = shortened(params["messages"])  # the same request would be refused each time
                message = ask()
        except ProviderError:
            raise
        except Exception as error:  # vendor exceptions never cross this boundary
            raise ProviderError(account_problem(error, "Claude", "CLAUDE_API_KEY") or f"Claude request failed: {str(error)[:200]}") from error
        usage = message.usage
        counts = {
            "input_tokens": getattr(usage, "input_tokens", 0) or 0,
            "output_tokens": getattr(usage, "output_tokens", 0) or 0,
            "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
        }
        spent = cost_usd(model, counts)
        total = self.ledger.add(model, spent, project_id)
        if getattr(message, "stop_reason", None) == "refusal":
            raise ProviderError("Claude declined this request")
        text = "".join(block.text for block in message.content if getattr(block, "type", "") == "text").strip()
        if getattr(message, "stop_reason", None) == "max_tokens":
            self._dump_truncated(request, model, counts, text)
            raise ProviderError("Claude hit the output limit before finishing; shorten the request or split the work", partial=text)
        if not text:
            raise ProviderError("Claude returned no text")
        structured = None
        if request.metadata.get("json"):
            parsed = loads_lenient(text)
            structured = parsed if isinstance(parsed, dict) else None
            if structured is None:  # keep it: an answer that is not JSON must be readable, not guessed at
                self._dump_truncated(request, model, counts, text, kind="unparsed")
        return ModelResponse(
            text=text,
            structured_output=structured,
            usage={**counts, "cost_usd": round(spent, 6), "total_spent_usd": round(total, 4), "model": model},
            provider_metadata={"provider": "claude", "model": model},
        )

    def _dump_truncated(self, request: ModelRequest, model: str, counts: dict, text: str, kind: str = "truncated") -> None:
        """Keep the cut-off reply on disk so the cause (loop, huge file, thinking) can be read, not guessed."""
        if not self.debug_dir:
            return
        try:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            name = f"{request.run_id}-{request.agent_id}-{str(request.metadata.get('key', 'call')).replace(':', '_')}-{kind}.txt"
            (self.debug_dir / name).write_text(f"model={model}\nusage={json.dumps(counts)}\nchars={len(text)}\n\n{text}", encoding="utf-8")
        except OSError:
            pass
