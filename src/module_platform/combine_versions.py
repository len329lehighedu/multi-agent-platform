"""Two people changed the same lines: an agent writes the version that holds both, and code checks nobody lost anything.

Git can only say "conflict". A student who has never resolved one is stuck there, while the platform has agents that read
code. The agent sees the common start and both versions of each file; it never runs git and never touches the member's
folder (`team.py` works in a copy and takes the result over only when the module's checks pass)."""

from __future__ import annotations

import ast
import re

from .providers.base import ModelRequest
from .workflow import parse_agent_reply

MAX_CHARS = 160_000  # all versions of all files together
MARKER = re.compile(r"^(<{7}|={7}|>{7})( |$)", re.M)
FORMAT = """
You combine two people's work on the same files of a teaching module (Python, Bokeh, HTML). For each file you get the version both
started from (START) and what each made of it (MINE and THEIRS).
- Keep everything both of them added or changed. Where both added something in the same place, keep both, in a sensible order.
- Where they changed the very same thing in different ways, choose the version that fits the rest of the code and the purpose in the
  commit messages, and say so in `choices`, so the people can object. Never invent a third behaviour.
- Update what depends on both, for example a count, a list or an import. Change nothing else.
Reply with one JSON object and nothing else:
{"message": "at most 40 words", "question": null, "handoff_summary": "at most 20 words", "artifact": {
  "files": [{"path": "as given", "content": "the complete combined file"}],
  "choices": ["one plain sentence for each place where one version had to win: what, and whose"]}}
"""


def _names(text: str) -> set[str]:
    """Functions, classes and methods of a Python file."""
    try:
        return {node.name for node in ast.walk(ast.parse(text)) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    except SyntaxError:
        return set()


def _lines(text: str) -> set[str]:
    return {re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if len(line.strip()) > 8}


def lost(path: str, start: str, mine: str, theirs: str, combined: str) -> list[str]:
    """What the combined file must not miss: names either side added, and most of the lines each side added."""
    errors = []
    if MARKER.search(combined):
        errors.append(f"{path}: conflict markers are left in the file")
    if path.endswith(".py"):
        try:
            ast.parse(combined)
        except SyntaxError as error:
            return errors + [f"{path}: not valid Python (line {error.lineno}: {error.msg})"]
    for who, version, other in (("MINE", mine, theirs), ("THEIRS", theirs, mine)):
        if path.endswith(".py"):
            missing = sorted((_names(version) - _names(start)) - _names(combined))
            if missing:
                errors.append(f"{path}: {', '.join(missing[:6])}, which {who} added, {'is' if len(missing) == 1 else 'are'} missing")
        added = _lines(version) - _lines(start)
        kept = added & _lines(combined)
        if len(added) >= 4 and len(kept) < len(added) / 2:
            errors.append(f"{path}: most of what {who} added is missing (kept {len(kept)} of {len(added)} lines)")
    return errors


def ask(provider, project_id: str, files: list[dict], history: str, failure: str = "") -> tuple[dict[str, str], list[str], list[str]]:
    """({path: combined content}, choices, errors). `files`: {"path", "start", "mine", "theirs"}. Two tries; the second is told what
    the first missed. `failure`: the output of the module's checks on an earlier combination."""
    text = "\n\n".join([f"What the two did, from their commits:\n{history}",
                        *(f"=== {f['path']}\n--- START\n{f['start']}\n--- MINE\n{f['mine']}\n--- THEIRS\n{f['theirs']}" for f in files),
                        *([f"An earlier combination failed the module's checks. Combine again so that both parts work together:\n{failure}"] if failure else []),
                        "Reply with the JSON object described in your instructions."])
    messages, errors, combined, choices = [{"role": "user", "content": text}], [], {}, []
    for _ in range(2):
        response = provider.generate(ModelRequest("team", "builder", FORMAT, tuple(messages),
                                                  metadata={"json": True, "tier": "strong", "key": "combine_versions", "project_id": project_id}))
        artifact = parse_agent_reply(response).get("artifact")
        artifact = artifact if isinstance(artifact, dict) else {}
        combined = {f["path"]: f["content"] for f in artifact.get("files", []) if isinstance(f, dict) and isinstance(f.get("content"), str) and "path" in f}
        choices = [str(c)[:300] for c in artifact.get("choices", []) if str(c).strip()][:8]
        errors = [f"{f['path']}: the combined file is missing" for f in files if f["path"] not in combined]
        for f in files:
            if f["path"] in combined:
                errors += lost(f["path"], f["start"], f["mine"], f["theirs"], combined[f["path"]])
        if not errors:
            break
        messages += [{"role": "assistant", "content": response.text or "{}"},
                     {"role": "user", "content": "This is not complete yet. Return the full JSON object again.\n- " + "\n- ".join(errors[:8])}]
    return {f["path"]: combined.get(f["path"], "") for f in files}, choices, errors
