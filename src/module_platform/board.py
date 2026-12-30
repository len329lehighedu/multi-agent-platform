"""Where a project stands, for the pipeline board on the home page.

Everything is derived from the latest run's status, stage and events; nothing is stored twice.
"""

from __future__ import annotations

import re

from . import delivery
from .domain import RunRecord, RunStatus

COLUMNS = ("planning", "needs_you", "building", "ready", "failed")
STAGES = ("intake", "planning", "architecture", "building", "qa", "review")
PLANNING_STAGES = {"intake", "planning", "architecture"}


def has_module(run: RunRecord) -> bool:
    """A run produced a module the developer can use (a completed build, or a failed one that kept its files)."""
    if run.kind == "change":
        return True
    return any(e.type == "build.completed" or (e.type == "build.failed" and not e.data.get("rolled_back")) for e in run.events)


BOILERPLATE = re.compile(r"^(build|create|make|add)\s+(a|an)\s+(module|app|tab)\s+(where|that|which|for|to|in which)\s+(learners\s+)?", re.I)


def short_goal(goal: str, limit: int = 110) -> str:
    first = re.split(r"(?<=[.!?])\s", goal.strip(), maxsplit=1)[0]
    first = BOILERPLATE.sub("", first)
    first = first[:1].upper() + first[1:]
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def _title(run: RunRecord) -> str | None:
    for event in reversed(run.events):
        if event.type == "artifact.accepted" and event.data.get("name") == "task_spec":
            return (event.data.get("artifact") or {}).get("title")
    return None


# "I want to add the bootstrap tab" -> "Bootstrap tab"; "Ensemble SINDy feature for the SINDy module" -> "Ensemble SINDy".
WISH = re.compile(r"^(please\s+)?(can you\s+)?(i\s+(want|need|would like|'d like)\s+(you\s+)?to\s+)?(please\s+)?((add|create|build|implement)\s+((a|an|the)\s+)?|make\s+an?\s+)(new\s+)?", re.I)
NAME_TAIL = re.compile(r"\s+((feature|addition)\s+)?(for|to|in)\s+(the|this|an?)\s+([\w'-]+\s+){0,3}module\s*$", re.I)


def run_name(run: RunRecord) -> str:
    """What a run is called in a list: a few words for the feature, not the sentence that asked for it."""
    if run.kind == "module":
        return "First module build"
    title = _title(run) if run.kind == "feature" else None
    name = NAME_TAIL.sub("", title.strip()) if title else WISH.sub("", short_goal(run.goal, 80)).rstrip(".")
    return name[:1].upper() + name[1:] or "Feature"


def run_names(runs: list[RunRecord], project: str = "") -> dict[str, str]:
    """Names by run id, read under the project's name: "Split types for SINDy" is "Split types" in "SINDy rebuild".
    The same feature asked for again is told apart by its try."""
    words = set(re.findall(r"\w+", project.casefold()))

    def short(name: str) -> str:
        head, joint, tail = name.rpartition(" for ")
        return head if joint and set(re.findall(r"\w+", tail.casefold())) <= words else name

    named = [(run.id, short(run_name(run))) for run in sorted(runs, key=lambda r: r.created_at)]
    keys = [name.casefold() for _, name in named]
    return {run_id: f"{name}, try {keys[:i + 1].count(keys[i])}" if keys.count(keys[i]) > 1 else name for i, (run_id, name) in enumerate(named)}


def _waiting_reason(run: RunRecord) -> str | None:
    """Why the run waits for the developer, or None."""
    for event in reversed(run.events):
        if event.type in ("question.answered", "criterion.answered", "plan.approved", "brief.confirmed"):
            return None
        if event.type == "criterion.question":
            d = event.data
            return f"{d.get('criterion_id')}: measured {d.get('measured')}; proposed {d.get('proposed')}"
        if event.type == "brief.proposed":
            count = len(event.data["questions"])
            return f"Planning it with you: {count} question{'s' if count != 1 else ''} to look at" if count else "The brief is ready to confirm"
        if event.type == "question.asked":
            return str(event.data.get("question", ""))[:160]
        if event.type == "plan.ready":
            return "Plan ready for your approval"
    return None


def needs_you(run: RunRecord) -> bool:
    """The run waits for the developer: an answer, or a plan to approve (planned and stored as ready, but nothing is built)."""
    return run.status == RunStatus.AWAITING_USER or (run.status == RunStatus.READY_FOR_REVIEW and _waiting_reason(run) is not None)


def column_of(run: RunRecord | None, has_files: bool = False, points: int = 0) -> tuple[str, str]:
    """`points`: how many things are not right in the module as it is (`delivery.standing`)."""
    if run is None:
        if has_files:
            return "ready", "Existing module opened. Describe a change in the chat."
        return "planning", "No runs yet. Open it and describe the module."
    if needs_you(run):
        return "needs_you", _waiting_reason(run) or "Waiting for your answer"
    if run.status == RunStatus.ACTIVE:
        if run.stage.value in PLANNING_STAGES:
            return "planning", "Agents are planning"
        return "building", "Agents are building or changing the module"
    if run.status == RunStatus.READY_FOR_REVIEW:
        return "ready", f"Ready to open; {points} thing{'s' if points != 1 else ''} to look at" if points else "Module built and checked"
    if run.status == RunStatus.NEEDS_REVIEW:
        return "failed", "It does not open yet; keep going from the attempt"
    error = next((e.data.get("error") or e.data.get("message") for e in reversed(run.events) if e.type in ("agent.failed", "run.interrupted")), None)
    return "failed", (str(error)[:160] if error else "The run failed")


def strip(run: RunRecord | None, column: str) -> list[str]:
    """Six cells, intake to review: done, current, waiting, failed or todo."""
    if run is None:
        return ["todo"] * len(STAGES)
    stage = "qa" if run.stage.value == "repair" else run.stage.value
    at = STAGES.index(stage) if stage in STAGES else 0
    here = {"needs_you": "waiting", "failed": "failed", "ready": "done"}.get(column, "current")
    return ["done" if i < at else here if i == at else "todo" for i in range(len(STAGES))]


def project_state(runs: list[RunRecord], files: int, spent: float | None) -> dict:
    runs = sorted(runs, key=lambda r: r.created_at)
    latest = runs[-1] if runs else None
    points = len(delivery.standing(runs))
    column, reason = column_of(latest, files > 0, points)
    first = runs[0] if runs else None
    # A module opened from a folder starts with a feature: that feature's title and goal are not the module's.
    built_here = first is not None and first.kind not in ("feature", "change")
    specs = {}
    for run in runs:
        for event in run.events:
            if event.type == "artifact.accepted":
                specs[event.data.get("name")] = event.data.get("artifact") or {}
    task = specs.get("task_spec", {})
    method = specs.get("research_brief", {}).get("method") or {}
    return {
        "learning_objective": next(iter(task.get("learning_objectives") or []), ""),
        "method_name": method.get("name"),
        "audience": task.get("learner_audience"),
        "column": column,
        "reason": reason,
        "open_points": points if column == "ready" else 0,  # the list says "Ready" with these beside it
        "strip": strip(latest, column),
        "summary": short_goal(first.goal) if first else "",
        "title": _title(first) if built_here else None,
        "versions": sum(has_module(r) for r in runs),
        # An existing module opened in the platform is usable before any run (its first run is a feature).
        "has_module": files > 0 and (any(has_module(r) for r in runs) or not runs or runs[0].kind in ("feature", "change")),
        "last_activity": max((r.updated_at for r in runs), default=None),
        "spend_usd": round(spent, 4) if spent is not None else None,
    }
