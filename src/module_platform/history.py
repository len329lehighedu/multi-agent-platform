"""What a finished run did, written by code from its records: a note the module carries, and the text of a pull request.

The platform's records stay on the computer of the member who ran the build. A teammate's agents would not know why the
module is as it is, so a linked module gets one short note per finished build or feature in `docs/history/`, and agents
that plan the next feature are given the latest ones.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path

from .board import short_goal
from .domain import RunRecord

FOLDER = "docs/history"
NOTE_LIMIT = 3_000
READ_NOTES, READ_LIMIT = 5, 5_000


def slug(text: str, limit: int = 40) -> str:
    """A name for files and branches that is the same on every system ("Bruit de Gauß ajouté" -> bruit-de-gauss-ajoute)."""
    plain = unicodedata.normalize("NFKD", text.replace("\u0111", "d").replace("\u0110", "D").replace("ß", "ss")).encode("ascii", "ignore").decode()
    out = ""
    for word in re.findall(r"[a-z0-9]+", plain.lower()):
        if out and len(out) + 1 + len(word) > limit:
            break
        out = f"{out}-{word}" if out else word[:limit]
    return out or "update"


def _line(text, limit: int = 220) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _foreign(text: str) -> bool:
    """Whether the words use letters English does not have (Greek ones are formulas)."""
    return any(c.isalpha() and not c.isascii() and not unicodedata.name(c, "").startswith(("GREEK", "MATHEMATICAL", "MICRO")) for c in text)


def _asked(run: RunRecord, event) -> str:
    """A change as the developer asked for it, or, when that was not in English, as the Builder reported it: these notes and pull
    requests are the module's, and the module is in English."""
    request = str(event.data.get("request") or "")
    if not _foreign(request):
        return request
    return next((e.data["summary"] for e in run.events if e.sequence > event.sequence and e.type == "handoff.returned"
                 and e.data.get("from") == "builder" and e.data.get("summary")), "A change to the module")


def summary(run: RunRecord) -> dict:
    """The facts of a finished run that a teammate needs, from its events."""
    found = {e.data.get("name"): e.data.get("artifact") or {} for e in run.events if e.type == "artifact.accepted"}
    task, brief, plan, qa = (found.get(name, {}) for name in ("task_spec", "research_brief", "project_plan", "qa_report"))
    now = {e.data.get("criterion_id"): e.data.get("statement") for e in run.events if e.type == "criterion.changed"}  # as it reads at the end
    if now:
        task = {**task, "acceptance_criteria": [{**c, "statement": now.get(c.get("id")) or c.get("statement")} for c in task.get("acceptance_criteria") or []]}
    method = brief.get("method") or {}
    checks = next((e.data for e in reversed(run.events) if e.type == "build.checks"), {})
    seen = next((e.data for e in reversed(run.events) if e.type == "visual.captured"), None)
    confirmed = next((e.data.get("brief") or e.data for e in reversed(run.events) if e.type == "brief.confirmed"), {})
    decisions = [f"Method: {method['name']}. {method.get('rationale', '')}"] if method.get("name") else []
    decisions += [f"Not used: {r['name']} ({r['reason']})" for r in (method.get("rejected") or [])[:3]]
    decisions += [f"Asked: {question} Answer: {answer}" for question, answer in _answers(run)]
    results = [r.get("status") for r in qa.get("results", [])]
    checked = []
    if checks:
        passed = (checks.get("counts") or {}).get("ok")
        checked.append(f"Automated tests: {'passed' if checks.get('passed') else 'FAILED'}" + (f" ({passed} tests)" if passed else ""))
    if results:
        checked.append(f"Planned test cases: {results.count('passed')} of {len(results)} passed; verdict: {str(qa.get('verdict', '')).replace('_', ' ')}")
    if seen:
        checked.append("Opened in a browser: " + ("the app draws" if seen.get("app_rendered") else "the app does NOT draw")
                       + (f"; tabs missing: {', '.join(map(str, seen['missing_tabs']))}" if seen.get("missing_tabs") else ""))
    done = {e.data.get("number") for e in run.events if e.type == "revision.completed"}
    return {
        "title": _line(task.get("title") or (short_goal(run.goal, 90) if not _foreign(run.goal) else "Update the module"), 90),
        "goal": run.goal.strip() if not _foreign(run.goal) else "; ".join(map(str, task.get("learning_objectives") or [])) or task.get("title") or "A change to the module",
        "planned": bool(task),
        "what": [_line(item) for item in (plan.get("what_it_does") or [])[:6]],
        "features": [_line(f.get("title")) for f in confirmed.get("features") or [] if isinstance(f, dict) and f.get("selected")],
        "criteria": [f"{c.get('id')}: {_line(c.get('statement'))}" for c in task.get("acceptance_criteria") or []],
        "decisions": [_line(d, 300) for d in decisions],
        "checked": checked,
        "expectations": list(dict.fromkeys(_line(f"{name}: {why}", 300) for e in run.events if e.type == "tests.judged"
                                           for name, why in (e.data.get("fair") or {}).items())),
        "amended": [_line(f"{e.data.get('criterion_id')}: {e.data.get('current')} -> {e.data.get('proposed')} (measured {e.data.get('measured')})", 300)
                    for e in run.events if e.type == "criterion.amended"],
        "changes": [_line(_asked(run, e), 300) for e in run.events if e.type == "revision.requested" and e.data.get("number") in done],
        "files": sorted({p for e in run.events if e.type == "build.files_written" for p in e.data.get("files") or []}),
    }


def _answers(run: RunRecord) -> list[tuple[str, str]]:
    """The questions agents asked while planning, with the developer's answers."""
    asked, out = None, []
    for event in run.events:
        if event.type == "question.asked":
            asked = _line(event.data.get("question"), 140)
        elif event.type == "message.created" and asked and event.data.get("role") == "user":
            out.append((asked, _line(next((m.content for m in run.messages if m.id == event.data.get("message_id")), ""), 120)))
            asked = None
    return out[:4]


def _section(title: str, lines: list[str]) -> str:
    return f"## {title}\n\n" + "\n".join(f"- {line}" for line in lines) + "\n" if lines else ""


def note_text(run: RunRecord, author: str, version: str) -> str:
    facts = summary(run)
    parts = [f"# {facts['title']}\n\n{datetime.now():%Y-%m-%d}, {author}. {'New module' if run.kind == 'module' else 'Feature'} ({version}), "
             "built with Module Foundry.\n",
             f"## Goal\n\n{_line(facts['goal'], 700)}\n", _section("Features", facts["features"]), _section("Acceptance criteria", facts["criteria"][:12]),
             _section("Main decisions", facts["decisions"]), _section("What was checked", facts["checked"]),
             _section("Criteria changed during the build", facts["amended"]), _section("Test expectations corrected during the build", facts["expectations"])]
    text = "\n".join(part for part in parts if part)
    return text if len(text) <= NOTE_LIMIT else text[:NOTE_LIMIT].rsplit("\n", 1)[0] + "\n- …\n"


def write_note(module: Path, run: RunRecord, author: str, version: str) -> str:
    """Write the note as a file of its own (an existing one, a teammate's, is never replaced). Returns its path in the module."""
    folder = Path(module) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y-%m-%d}-{slug(summary(run)['title'])}"
    for n in range(1, 100):
        path = folder / (f"{stem}.md" if n == 1 else f"{stem}-{n}.md")
        try:
            with path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(note_text(run, author, version))
            return path.relative_to(module).as_posix()
        except FileExistsError:
            continue
    raise OSError("too many notes with the same name")


def is_note(path: str) -> bool:
    return path.startswith(FOLDER + "/")


def latest_notes(module: Path) -> str:
    """The latest notes for agents that plan a feature, newest first, within a small limit."""
    folder = Path(module) / FOLDER
    blocks, room = [], READ_LIMIT
    for path in sorted(folder.glob("*.md"), key=lambda p: p.name, reverse=True)[:READ_NOTES] if folder.is_dir() else []:
        if room < 200:
            break
        text = path.read_text(encoding="utf-8", errors="replace").strip()[:NOTE_LIMIT]
        if len(text) > room:
            text = text[:room].rsplit("\n", 1)[0] + "\n…"
        room -= len(text)
        blocks.append(f"[{path.name}]\n{text}")
    return ("Notes the team keeps about earlier work on this module (why it is as it is; keep to these decisions unless the request "
            "changes them):\n" + "\n\n".join(blocks) + "\n") if blocks else ""


def draft(runs: list[RunRecord], changes: list[dict]) -> dict:
    """The text of a commit and a pull request for the changes, from the finished runs that wrote those files (oldest first)."""
    paths = [c["path"] for c in changes if not c.get("blocked")]
    changed = {c["path"] for c in changes}
    facts = [s for s in map(summary, runs) if set(s["files"]) & changed]
    files = _section("Files", paths[:40] + ([f"… and {len(paths) - 40} more"] if len(paths) > 40 else []))
    if not facts:
        named = [p for p in paths if not is_note(p)] or paths
        title = (f"Update {named[0]}" + (f" and {len(named) - 1} more" if len(named) > 1 else "")) if named else "Update the module"
        return {"message": title, "title": title, "description": files.strip(), "paths": paths}
    last = facts[-1]
    title = last["title"] if last["planned"] or not last["changes"] else _line(last["changes"][-1], 90)
    if len(facts) > 1:
        title = f"{_line(title, 70)} (and {len(facts) - 1} more)"
    parts = []
    for fact in reversed(facts):
        parts.append("\n".join(part for part in (
            f"# {fact['title']}\n" if len(facts) > 1 else "", f"## Goal\n\n{_line(fact['goal'], 900)}\n",
            _section("What it does", fact["features"] or fact["what"]), _section("Changes asked for after the build", fact["changes"]),
            _section("Acceptance criteria", fact["criteria"]), _section("What was checked", fact["checked"]),
            _section("Please look at: criteria changed during the build", fact["amended"]),
            _section("Please look at: test expectations that changed", fact["expectations"])) if part))
    return {"message": title, "title": title, "description": ("\n".join(parts) + "\n" + files).strip(), "paths": paths}
