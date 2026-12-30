"""What a run hands over, and what the agents must know about it.

A person asked for something and gets something they can open, even when a check still fails: what is not right yet is
listed in plain words, with a way to go on. A run is a failure only when there is nothing to open. Everything here is
read from the run's events, so it costs no model call.
"""

from __future__ import annotations

import re

from .artifacts import tests_of_cases
from .check_results import same_fault
from .domain import RunEvent, RunRecord

OPEN_LIMIT = 12
NOTE_LIMIT = 1500


def work_start(run: RunRecord) -> RunEvent | None:
    """What the Builder was last asked for: the approved build, or a change after it."""
    return next((e for e in reversed(run.events) if e.type in ("plan.approved", "revision.requested")), None)


def _since(run: RunRecord) -> list[RunEvent]:
    start = work_start(run)
    return [e for e in run.events if start is None or e.sequence > start.sequence]


def notes(run: RunRecord) -> list[str]:
    """What the person wrote while this work went on (keep going with a hint, an answer to a question), oldest first. A hint
    sent just as the card had filled it in is the Builder's own diagnosis, and must not come back as the person's word."""
    proposed = {" ".join(str(e.data.get("fix") or "").split()) for e in run.events if e.type == "build.diagnosed"}
    found = [str(e.data.get("note") or "").strip() for e in _since(run) if e.type in ("build.continued", "build.retried", "criterion.answered")]
    return [text[:NOTE_LIMIT] for text in found if text and " ".join(re.sub(r"^Fix( this)?:", "", text).split()) not in proposed]


def asked(run: RunRecord, decisions: list[str] | None = None) -> str:
    """What this work is for, in the person's words: for every agent that repairs, diagnoses or judges it. Without it the
    cheapest way to a green test was to undo the change that was asked for (audit, 2026-12-28)."""
    start, parts = work_start(run), []
    if start is not None and start.type == "revision.requested":
        parts.append("The change the user asked for (it must be there and work when you are done; do not undo it to make a test pass, and where "
                     f"it differs from the plan or an older test, the request counts):\n{start.data.get('request', '')}")
    if decisions:
        parts.append("Settled while planning (with the user, or in the team):\n" + "\n".join(f"- {line}" for line in decisions))
    if said := notes(run):
        parts.append("The user adds (the last one counts most; a value they give for a test is the requirement):\n" + "\n".join(f"- {text}" for text in said))
    return "\n\n".join(parts)


def just_before(run: RunRecord, number: int) -> str:
    """For a new message: what the one before it was about. "Still broken" alone says nothing."""
    events = [e for e in run.events if not (e.type == "revision.requested" and e.data.get("number") == number)]
    ended = next((e for e in reversed(events) if e.type in ("build.completed", "revision.completed", "build.failed", "revision.failed", "build.undone", "agent.failed")), None)
    if ended is None:
        return ""
    lines = []
    before = next((e for e in reversed(events) if e.type in ("revision.requested", "plan.approved") and e.sequence < ended.sequence), None)
    if before is not None and before.type == "revision.requested":
        lines.append(f"The message before this one asked: {str(before.data.get('request', ''))[:1500]}")
    if ended.type == "agent.failed" or ended.data.get("rolled_back") or ended.type == "build.undone":
        lines.append("That work was undone and is not in the files. Do it again only if the new message asks for it.")
        cause = next((e.data for e in reversed(events) if e.type == "build.diagnosed" and e.data.get("available") and before is not None and e.sequence > before.sequence), None)
        if cause:
            lines.append(f"Why it did not work: {cause.get('cause', '')} What would fix it: {cause.get('fix', '')}")
    points = [point for point in ended.data.get("open") or [] if isinstance(point, dict)]
    lines += [f"Not right yet: {point.get('says', '')}" + (f" ({point['test']})" if point.get("test") else "") for point in points[:OPEN_LIMIT]]
    told = {point.get("says") for point in points}
    lines += [f"Not finished yet: {line}" for line in (ended.data.get("unfinished") or [])[:OPEN_LIMIT] if line[:400] not in told]
    return "What happened just before (the new message may be about this, or about something else):\n" + "\n".join(f"- {line}" for line in lines) if lines else ""


def open_work(run: RunRecord) -> RunEvent | None:
    """The build or change that was handed over with open points and still waits for the person's word, or None."""
    answered = {e.data.get("number") for e in run.events if e.type == "revision.answered"}
    stopped = False  # inside a press that was stopped by an error: the module was put back, so what was handed over still stands
    for event in reversed(run.events):
        if event.type == "build.try_stopped" or stopped:
            stopped = event.type != "build.continued" or bool(event.data.get("auto"))
            continue
        if event.type in ("build.completed", "revision.completed"):
            return event if event.data.get("open") else None
        if event.type in ("build.accepted", "build.undone", "build.failed", "revision.failed", "agent.failed", "run.interrupted", "build.retried", "plan.approved"):
            return None
        if (event.type == "build.continued" and not event.data.get("auto")) or (event.type == "revision.requested" and event.data.get("number") not in answered):
            return None
    return None


def standing(runs: list[RunRecord]) -> list[dict]:
    """What is not right in the module as it is now, for the library: the open points of the last work that is still in it, in any of its runs. A
    later change that was put back says nothing about them, and the page used to call such a module "built and checked" (audit, 2026-12-29)."""
    events = sorted((e for run in runs for e in run.events), key=lambda e: e.created_at)
    undone = False  # passing over the work the person undid, back to where it was asked for
    edit = next((e for e in reversed(events) if e.type in ("file.edited", "file.edit_reverted", "build.completed", "revision.completed")), None)
    fails = edit is not None and edit.type.startswith("file.") and edit.data.get("checks_passed") is False
    unread = edit.data.get("app") or [] if fails else []  # the module works, and these plots are hard to read, perhaps since long before the edit
    broken = ([{"test": "", "says": fault[:400], "before": False} for fault in unread]
              or [{"test": "", "says": f"The checks fail since {edit.data.get('path')} was edited by hand.", "before": False}]) if fails else []
    for event in reversed(events):
        if event.type == "build.undone":
            undone = True
        elif undone:
            undone = event.type not in ("plan.approved", "revision.requested")
        elif event.type == "build.accepted":
            break
        elif event.type in ("build.completed", "revision.completed"):
            points = event.data.get("open") or []
            if edit is not None and edit.type.startswith("file.") and (not fails or unread):  # every test passes since: only what no test shows is left
                measured = {same_fault(fault[:400]) for e in events if e.type == "build.checks" for fault in e.data.get("app") or []}  # the checks after the edit looked at these again
                points = [point for point in points if not point.get("test") and same_fault(point.get("says") or "") not in measured]
                points += [point for point in broken if same_fault(point["says"]) not in {same_fault(p["says"]) for p in points}]
            return points or broken
    return broken


# A remark about the tests, not about the module. "Test" followed by one of the first words is a part of the data in machine learning.
_TEST = (r"(?<!and )(?<!or )(?<!/)\btests?\b(?![ -](?:sets?|data\w*|sizes?|splits?|rows?|points?|samples?|images?|parts?|folds?|scores?|errors?|loss|accuracy|curves?"
         r"|metrics?|predictions?|r2|r²|mae|mse|rmse)\b)")
ABOUT_TESTS = re.compile(rf"\btest_(?!size|set|data|split|score|error|loss|acc)\w+|\btraceback\b.{{0,120}}{_TEST}|{_TEST} output\b|\bin the (?:test )?run output\b|\bcase ids?\b|\bunevidenced\b|\bunverified\b"
                         rf"|\b(?:no|not|any) (?:\w+ ){{0,3}}{_TEST}|\bno(?:t in the)? evidence\b|\bw(?:as|ere) not checked\b|{_TEST} (?:\w+ ){{0,3}}(?:named|missing)\b", re.I)
ABOUT_LOOK = re.compile(r"designer|screenshot|browser|bokeh ?(?:js|error|raise|report)|rendered page|platform check", re.I)


def alike(one: str, other: str) -> bool:
    """Two remarks about the same thing, in other words or another language (then the measured numbers give it away)."""
    words = [set(re.findall(r"\b[^\W\d_]{4,6}", text.lower())) for text in (one, other)]
    numbers = [set(re.findall(r"\d\d+", text)) for text in (one, other)]
    # Half of the words was too little: one in eight pairs of different issues of one review passed for the same.
    shared = len(words[0] & words[1])
    return (shared >= 4 and shared >= 0.7 * min(map(len, words))) or len(numbers[0] & numbers[1]) >= 2


def defects(run: RunRecord, qa: dict | None) -> list[dict]:
    """The Tester's defects that are news. In the recorded builds (72 of them) nearly all repeated what the Designer had noted, also when it was
    fixed since (the visual review repairs that and hands over what is left), or only said that a test is missing or named after no case."""
    seen = [e for e in _since(run) if e.type in ("visual.captured", "visual.reviewed")]
    noted = [f"{issue.get('where', '')} {issue.get('problem', '')}" for e in seen for issue in e.data.get("issues") or []]
    news = []
    for defect in (qa or {}).get("defects") or []:
        said = str(defect.get("actual") or "")
        if not ABOUT_TESTS.search(said) and not (seen and ABOUT_LOOK.search(said)) and not any(alike(said, note) for note in noted):
            news.append(defect)
    return news


def _words(test: str) -> str:
    return re.sub(r"^test_", "", test).replace("_", " ").strip()


def _described(test: str, known: dict, docs: dict) -> str:
    """What a test checks, from the plan, when no agent has said what is wrong."""
    for items, key in ((known.get("task_spec", {}).get("acceptance_criteria", []), "statement"), ((known.get("test_plan") or {}).get("cases", []), "description")):
        items = [item for item in items if item.get("id") and item.get(key)]
        of = tests_of_cases(items, {test: docs.get(test, "")})
        if mine := next((item for item in items if of[item["id"]]), None):
            return f"This does not hold yet: {str(mine[key]).strip()}"
    return f"This check fails: {docs.get(test) or _words(test)}"


def open_points(failing: set[str], result: dict, known: dict, diagnosis: dict | None, before: set[str]) -> list[dict]:
    """[{"test", "says", "before"}]: each failing check, and each fault of the app itself, as a sentence for someone who does not
    program. `before`: what failed already when this work began."""
    said = {str(p.get("test")): str(p.get("says") or "").strip() for p in (diagnosis or {}).get("open") or [] if isinstance(p, dict)}
    docs = {t["name"]: t.get("doc", "") for t in result.get("tests") or []}
    points = [{"test": name, "says": (said.get(name) or _described(name, known, docs))[:400], "before": name in before} for name in sorted(failing, key=lambda n: (n in before, n))]
    points += [{"test": "", "says": fault[:400], "before": same_fault(fault) in before} for fault in result.get("app") or []]
    if not points:  # no test is named: a check of the whole module
        last = next((line.strip() for line in reversed(str(result.get("output", "")).splitlines()) if line.startswith("FAILED")), "")
        points = [{"test": "", "says": re.sub(r"^FAILED:?\s*", "", last)[:400] or "One of the module's checks does not pass yet.", "before": False}]
    return points[:OPEN_LIMIT]


def ways(run: RunRecord, points: list[dict]) -> dict | None:
    """The diagnosis of a check the repairs did not mend in this work, when it says between what the person can choose. A fault that is too hard is work of
    its own: what is wrong, how it could be solved, or where else to go (asked for by the users, 2026-12-30)."""
    last = next((e.data for e in reversed(_since(run)) if e.type == "build.diagnosed" and e.data.get("available")), {})
    return last if last.get("ways") and any(p.get("test") and not p.get("before") for p in points) else None


def render(what: str, points: list[dict], counts: dict | None = None, stopped: str = "", choice: dict | None = None) -> str:
    """The first lines of the message that hands over work with open points."""
    passed, total = (counts or {}).get("ok", 0), sum((counts or {}).values())
    mine, older = [p for p in points if not p["before"]], [p for p in points if p["before"]]
    text = f"{what} is ready to open and use." + (f" {passed} of {total} checks pass." if total else "")
    if mine:
        text += "\n\nNot right yet:\n" + "\n".join(f"- {p['says']}" for p in mine)
    if older:
        text += "\n\nAlready wrong before this work, so not caused by it:\n" + "\n".join(f"- {p['says']}" for p in older)
    if stopped:
        text += f"\n\nThe agents stopped repairing because the model could not be used any longer: {stopped.rstrip('.')}."
    if choice and not stopped:
        return (text + f"\n\nWhat the agents could not mend: {choice['cause']}\n\nWays to go on, the one they advise first:\n"
                + "\n".join(f"{n}. {way['title']}: {way['means']}" for n, way in enumerate(choice["ways"], 1)) + "\n\nChoose one below, or say in the chat what you want instead.")
    return text + "\n\nChoose Fix these and the Builder goes on from here, or say in the chat what you want instead."
