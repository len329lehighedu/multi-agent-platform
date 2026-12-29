"""Two people changed the same lines: an agent writes the version that holds both, and code checks nobody lost anything.

Git can only say "conflict". A student who has never resolved one is stuck there, while the platform has agents that read
code. The agent sees the common start and both versions of each file; it never runs git and never touches the member's
folder (`team.py` works in a copy and takes the result over only when the module's checks pass).

The commonest clash needs no agent: both only added something in the same place. Live (2026-12-27) three people each added a method at the
end of one class and a name to one import line, and Git called all of it a conflict. `both_added` keeps both, without a call."""

from __future__ import annotations

import ast
import re
import subprocess
import tempfile
import textwrap
from html.parser import HTMLParser
from pathlib import Path

from . import test_edits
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
- After a failed check you may also get a test file, where START, MINE and THEIRS are the same. A test may have said something about the whole module that is no longer
  so since the other's part came in (which tab is the last, how many there are): correct that line so that the test still checks its own part as strictly, and name it in
  `choices`. Where the test is right, repair the code and return the test file as it is. Never remove a test.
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


def same_test(before: str, after: str, broken: set[str]) -> bool:
    """A test file that came back may differ in the tests that fail, with no fewer assertions; everything else in it is as it was."""
    changed = test_edits.changed_tests(before, after, None)
    count = lambda text: len(re.findall(r"\bassert|\.fail\(", text))
    return (all(c["test"] in broken and not c.get("broken") and not c["after"].startswith("(re") and count(c["after"]) >= count(c["before"]) for c in changed)
            and test_edits.test_names(before) <= test_edits.test_names(after))


VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
CLASH = re.compile(r"^<{7} MINE\n(.*?)^\|{7} START\n(.*?)^={7}\n(.*?)^>{7} THEIRS\n", re.M | re.S)


class _Balance(HTMLParser):
    """Whether a piece of a page opens and closes its own elements."""

    def __init__(self, text: str):
        super().__init__()
        self.open, self.whole = [], True
        self.feed(text)
        self.close()
        self.whole = self.whole and not self.open

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.whole = False


def _defined(piece: str) -> set[str] | None:
    """What a piece of Python defines, when it is nothing but whole functions, classes and constants; else None."""
    try:
        body = ast.parse(textwrap.dedent(piece)).body
    except SyntaxError:
        return None
    names = set()
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) and t.id.isupper() for t in node.targets):
            names |= {t.id for t in node.targets}
        else:
            return None
    return names


def _imports(piece: str) -> list[tuple] | None:
    """[("from engine import", name)] of a piece that is nothing but one-line imports at the left edge; else None."""
    found = []
    for line in filter(str.strip, piece.splitlines()):
        try:
            body = ast.parse(line).body
        except SyntaxError:
            return None
        if len(body) != 1 or not isinstance(body[0], (ast.Import, ast.ImportFrom)) or "#" in line:
            return None
        node = body[0]
        start = "import" if isinstance(node, ast.Import) else f"from {'.' * node.level}{node.module or ''} import"
        found += [(start, a.name + (f" as {a.asname}" if a.asname else "")) for a in node.names]
    return found


def _both(path: str, mine: str, start: str, theirs: str) -> str | None:
    if start.strip():  # the same import lines, each with a name more
        parts = [_imports(piece) for piece in (start, mine, theirs)] if path.endswith(".py") else [None]
        if any(part is None for part in parts) or not set(parts[0]) <= set(parts[1]) & set(parts[2]):
            return None
        lines: dict[str, list[str]] = {}
        for begin, name in dict.fromkeys(parts[1] + parts[2]):
            lines.setdefault(begin, []).append(name)
        return "".join(f"import {name}\n" for name in lines.pop("import", [])) + "".join(f"{begin} {', '.join(names)}\n" for begin, names in lines.items())
    if not mine.strip() or not theirs.strip():
        return None
    if path.endswith(".py"):
        names = _defined(mine), _defined(theirs)
        if None in names or names[0] & names[1]:
            return None
    elif path.endswith((".html", ".htm")):
        if not (_Balance(mine).whole and _Balance(theirs).whole):
            return None
    elif not path.endswith(".md"):
        return None
    apart = "" if mine.endswith("\n\n") or theirs.startswith("\n") else "\n"
    return mine + apart + theirs


def both_added(path: str, start: str, mine: str, theirs: str) -> str | None:
    """The file with what both added, when in every place that clashes both only added something whole (functions, constants,
    imported names, parts of a page) and nothing either did is lost. None when someone has to decide."""
    if "\r" in start + mine + theirs or any(text and not text.endswith("\n") for text in (start, mine, theirs)):
        return None
    with tempfile.TemporaryDirectory() as folder:
        for name, text in (("mine", mine), ("start", start), ("theirs", theirs)):
            (Path(folder) / name).write_text(text, encoding="utf-8", newline="")
        done = subprocess.run(["git", "merge-file", "-p", "--diff3", "-L", "MINE", "-L", "START", "-L", "THEIRS", "mine", "start", "theirs"],
                              cwd=folder, capture_output=True, encoding="utf-8")
    if not 0 <= done.returncode < 128:
        return None
    pieces, at = [], 0
    for clash in CLASH.finditer(done.stdout):
        both = _both(path, clash[1], clash[2], clash[3])
        if both is None:
            return None
        pieces += [done.stdout[at:clash.start()], both]
        at = clash.end()
    combined = "".join(pieces) + done.stdout[at:]
    return None if lost(path, start, mine, theirs, combined) else combined


def ask(provider, project_id: str, files: list[dict], history: str, failure: str = "") -> tuple[dict[str, str], list[str], list[str]]:
    """({path: combined content}, choices, errors). `files`: {"path", "start", "mine", "theirs"}. Two tries; the second is told what
    the first missed. `failure`: the output of the module's checks on an earlier combination."""
    text = "\n\n".join([f"What the two did, from their commits:\n{history}",
                        *(f"=== {f['path']}\n--- START\n{f['start']}\n--- MINE\n{f['mine']}\n--- THEIRS\n{f['theirs']}" for f in files),
                        *([f"An earlier combination failed the module's checks. Combine again so that both parts work together:\n{failure}"] if failure else []),
                        "Reply in English with the JSON object described in your instructions."])
    messages, errors, combined, choices = [{"role": "user", "content": text}], [], {}, []
    for _ in range(2):
        response = provider.generate(ModelRequest("team", "builder", FORMAT, tuple(messages),
                                                  metadata={"json": True, "tier": "strong", "key": "combine_versions", "project_id": project_id}))
        artifact = parse_agent_reply(response).get("artifact")
        artifact = artifact if isinstance(artifact, dict) else {}
        combined = {f["path"]: f["content"] for f in artifact.get("files", []) if isinstance(f, dict) and isinstance(f.get("content"), str) and "path" in f}
        combined = {**{f["path"]: f["start"] for f in files if f["start"] == f["mine"] == f["theirs"]}, **combined}  # a test it left alone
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
