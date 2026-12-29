"""What the agents do at this moment, for the person who waits.

A run's events say what is finished. Between two of them an agent can write or repair for minutes (127 live runs, 2026-12-29:
often 40 to 90 seconds, up to 6 minutes), and "Working" does not tell whether anything happens. This is the line in between:
the file being written, the test being run. It costs no tokens: it is read off the answer while it arrives and off the tools
the Builder uses. Kept in memory only and never saved with the run: the record of the work stays the events (the tools of a
repair are in its `agent.completed`), and nothing here may ever stop the work."""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import replace
from threading import Lock

KEPT = 30  # lines of one run
RUNS = 50  # runs remembered
EVERY = 1.0  # seconds between two updates of one line
PLATFORM = "platform"  # checks and browser: code, no agent

PARTS = {"task_spec": "the task spec", "research_brief": "the research brief", "ui_spec": "the page spec", "design_spec": "the system spec",
         "test_plan": "the test plan", "project_plan": "the project plan", "qa_report": "the test report", "setup_brief": "the brief"}
JUDGING = {"colleague": "Answering a colleague", "acceptance": "Comparing the code with what you asked", "visual_review": "Looking at pictures of the page",
           "test_judgement": "Checking whether a changed test is fair", "diagnosis": "Finding out why it fails", "criterion_proposal": "Checking a success criterion against the results",
           "file_request": "Choosing which files to read", "limit_judgement": "Checking whether a guessed limit can be met", "plot_judgement": "Checking what the plots show", "gone_controls": "Checking which controls you wanted gone",
           "combine_versions": "Combining both versions"}
TOOL = {"read_file": "Reading {path}", "search": "Searching the code for \u201c{text}\u201d", "edit_file": "Changing {path}", "write_file": "Writing {path}",
        "delete_file": "Deleting {path}", "run_python": "Trying something out in Python", "finish": "Handing the work over"}

_PATH = re.compile(r'"path"\s*:\s*"([^"\\]{1,120})"')
_PART = re.compile(r'"([a-z][a-z_]{2,40})"\s*:\s*\[')


def tool_line(name: str, given: dict) -> str | None:
    """What one tool call of the Builder is, in words; None for a call that is shown another way (a question to a colleague)."""
    if name == "run_tests":
        only = given.get("only") or []
        return f"Running {len(only)} {'test' if len(only) == 1 else 'tests'}" if only else "Running all tests"
    if name not in TOOL:
        return None
    return TOOL[name].format(path=str(given.get("path") or "a file")[:90], text=str(given.get("text") or "")[:50])


class Activity:
    def __init__(self):
        self._runs: dict[str, deque] = {}
        self._version = 0
        self._lock = Lock()

    def say(self, run_id: str, agent_id: str, text: str, passing: bool = False) -> None:
        """A new line. A `passing` one ("Thinking") goes when the next comes."""
        with self._lock:
            lines = self._runs.pop(run_id, None) or deque(maxlen=KEPT)
            self._runs[run_id] = lines  # the latest run last
            while len(self._runs) > RUNS:
                self._runs.pop(next(iter(self._runs)))
            if lines and lines[-1]["passing"]:
                lines.pop()
            if lines and lines[-1]["whole"] != lines[-1]["text"]:  # finished: where in the document it was no longer matters
                self._version += 1
                lines[-1].update(text=lines[-1]["whole"], version=self._version)
            if lines and (lines[-1]["agent_id"], lines[-1]["text"]) == (agent_id, text):
                return
            self._version += 1
            lines.append({"id": self._version, "version": self._version, "agent_id": agent_id, "text": text, "whole": text.split(": ")[0], "passing": passing, "at": time.time()})

    def update(self, run_id: str, text: str) -> None:
        """The line of now with other words: the same thing, further on."""
        with self._lock:
            lines = self._runs.get(run_id)
            if lines and lines[-1]["text"] != text:
                self._version += 1
                lines[-1].update(text=text, version=self._version)

    def clear(self, run_id: str) -> None:
        with self._lock:
            self._runs.pop(run_id, None)

    def since(self, run_id: str, version: int) -> tuple[int, list[dict]]:
        """The lines that are new or changed after `version`, each with its age in seconds (the browser's clock may differ)."""
        with self._lock:
            fresh = [dict(line) for line in self._runs.get(run_id, ()) if line["version"] > version]
        now = time.time()
        return (max((line["version"] for line in fresh), default=version),
                [{"id": line["id"], "agent_id": line["agent_id"], "text": line["text"], "passing": line["passing"], "age": round(now - line["at"], 1)} for line in fresh])

    # -- what a provider call tells ------------------------------------------

    def follow(self, request):
        """The same request, whose answer reports itself here while it arrives (`metadata["progress"]`, called with each piece of text)."""
        key = str(request.metadata.get("key") or "")
        part, files = PARTS.get(key), key.startswith("file_set")
        if not part and not files:
            self.say(request.run_id, request.agent_id, JUDGING.get(key, "Thinking"), passing=key not in JUDGING)
            return request
        self.say(request.run_id, request.agent_id, f"Thinking about {part or 'the code'}", passing=True)
        seen = {"tail": "", "path": "", "section": "", "at": 0.0}

        def progress(piece: str, tool: str = "") -> None:
            seen["tail"] = (seen["tail"] + piece)[-400:]
            if files:
                path = (_PATH.findall(seen["tail"]) or [""])[-1]
                if path and path != seen["path"]:
                    seen["path"] = path
                    self.say(request.run_id, request.agent_id, f"Writing {path}")
                return
            section, now = (_PART.findall(seen["tail"]) or [seen["section"]])[-1], time.monotonic()
            if seen["at"] and (section == seen["section"] or now - seen["at"] < EVERY):
                return
            text = f"Writing {part}" + (f": {section.replace('_', ' ')}" if section else "")
            if seen["at"]:
                self.update(request.run_id, text)
            else:
                self.say(request.run_id, request.agent_id, text)
            seen.update(at=now, section=section)

        return _with(request, progress)

    def follow_work(self, request):
        """As `follow`, for a conversation with tools: a file is named while it is still being written, which can take a minute."""
        self.say(request.run_id, request.agent_id, "Thinking about what is wrong", passing=True)
        seen = {"tail": "", "tool": ""}

        def progress(piece: str, tool: str = "") -> None:
            if tool != seen["tool"] or not piece:
                seen.update(tool=tool, tail="")
            seen["tail"] = (seen["tail"] + piece)[-400:]
            path = _PATH.search(seen["tail"])
            if path and tool in ("write_file", "edit_file"):
                self.say(request.run_id, request.agent_id, tool_line(tool, {"path": path[1]}))

        return _with(request, progress)


def _with(request, progress):
    def safely(piece: str, tool: str = "") -> None:
        try:
            progress(piece, tool)
        except Exception:  # a line for the reader never costs the answer
            pass
    return replace(request, metadata={**request.metadata, "progress": safely})
