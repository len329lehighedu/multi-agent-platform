"""What went wrong in a run, in plain words, and what the developer can do next.

A failed step never leaves the developer at a dead end: every stopped run gets a reason a newcomer can read
and actions that lead somewhere (retry, retry with a note to the agent, describe a change, start over with
a simpler goal). Computed from run events only, so it costs no model tokens and works for old runs too.
"""

from __future__ import annotations

import re

from .domain import RunRecord

NAMES = {"project_manager": "Project Manager", "researcher": "Researcher", "designer": "Designer",
         "builder": "Builder", "tester": "Tester"}
ARTIFACTS = {"task_spec": "the task spec", "research_brief": "the research brief", "ui_spec": "the page and tab design",
             "design_spec": "the code design", "test_plan": "the test plan", "project_plan": "the plan"}

TRANSIENT = re.compile(r"overloaded|rate.?limit|timed? ?out|timeout|connection|temporar|529|503|502|500|internal server", re.I)


def _action(action: str, label: str, hint: str, **extra) -> dict:
    return {"action": action, "label": label, "hint": hint, **extra}


def _last(run: RunRecord, *types: str):
    return next((e for e in reversed(run.events) if e.type in types), None)


def explain(run: RunRecord, can_retry: bool = False) -> dict | None:
    """{"kind", "title", "reason", "detail", "actions"} for a run that stopped on a failure, else None.

    `actions[].action` is one of: retry (POST /runs/{id}/retry, optional note), change (send a change
    request; `prefill` is a suggested text), new_run (start again, `prefill` is a suggested goal),
    wait (nothing to do now)."""
    failure = _last(run, "agent.failed", "build.failed", "revision.failed")
    if failure is None:
        return None
    later = [e.type for e in run.events if e.sequence > failure.sequence]
    if any(t in later for t in ("workflow.retried", "build.retried", "build.completed", "revision.completed", "plan.ready")):
        return None  # already recovered
    data = failure.data or {}

    if failure.type == "agent.failed":
        agent = NAMES.get(data.get("agent_id"), "An agent")
        error = str(data.get("error", ""))
        if "budget reached" in error:
            return {"kind": "budget", "title": "The spending limit was reached",
                    "reason": "The platform stopped calling the model because this project or the whole platform reached its budget.",
                    "detail": error,
                    "actions": [_action("wait", "Ask the owner to raise the budget",
                                        "The limit is set by CLAUDE_MODULE_BUDGET_USD (per project) and CLAUDE_BUDGET_USD (total).")]}
        if "output limit" in error:
            return {"kind": "too_long", "title": f"The {agent} ran out of room while writing",
                    "reason": "The answer was longer than the model may write at once. Retrying usually works; if it fails again, ask for less in one step.",
                    "detail": error,
                    "actions": [_action("retry", "Retry", "Runs the same step again; everything accepted before it is kept."),
                                _action("new_run", "Start with a smaller goal", "Build the core first, then add the rest as features.",
                                        prefill=_smaller(run))] if can_retry else []}
        if TRANSIENT.search(error) and "rejected" not in error:
            return {"kind": "service", "title": "The model service did not answer",
                    "reason": "This is a temporary problem with the connection or the model service, not with your request.",
                    "detail": error,
                    "actions": [_action("retry", "Retry", "Runs the same step again; nothing is lost.")] if can_retry else []}
        if "rejected after repair" in error:
            name = error.split(" rejected", 1)[0].strip()
            what = ARTIFACTS.get(name, name)
            first = error.split(":", 1)[1].split(";")[0].strip() if ":" in error else error
            return {"kind": "invalid_artifact", "title": f"The {agent} could not get {what} right in two tries",
                    "reason": (f"The platform checks every agent's work before the next step. {what[:1].upper() + what[1:]} still had a "
                               f"problem after one repair: {first}. Retrying often works; a short note to the {agent} works better."),
                    "detail": error,
                    "actions": ([_action("retry", "Retry", "Runs the step again and keeps the earlier agents' work."),
                                 _action("retry", f"Retry with a note to the {agent}",
                                         "Your note is added to the agent's instructions for this step.", note=True,
                                         prefill=f"Fix this: {first}")] if can_retry else [])
                               + [_action("new_run", "Start over with a simpler goal",
                                          "Fewer tabs or criteria in one build are easier; add the rest later as features.",
                                          prefill=_smaller(run))]}
        return {"kind": "error", "title": f"The {agent} stopped with an error",
                "reason": "Something unexpected went wrong in this step. Retrying is safe: work accepted before it is kept.",
                "detail": error,
                "actions": [_action("retry", "Retry", "Runs the same step again."),
                            _action("retry", "Retry with a note", "Tell the agent what to do differently.", note=True)]
                           if can_retry else [_action("new_run", "Start a new run", "Start again from the goal.", prefill=run.goal)]}

    if failure.type == "build.failed":
        reason = str(data.get("reason", ""))
        if data.get("rolled_back"):
            return {"kind": "feature_rolled_back", "title": "The new feature could not pass the tests, so the module was put back",
                    "reason": "Your module is exactly as it was before this feature. Describe the feature more specifically or in smaller parts.",
                    "detail": reason,
                    "actions": [_action("new_run", "Try the feature again", "Start a new feature with a narrower description.",
                                        prefill=run.goal)]}
        failing = _failing_tests(run)
        return {"kind": "tests_fail", "title": "The module was built, but some tests still fail",
                "reason": ("All the files were written and kept. After two repair rounds these tests still fail"
                           + (f": {', '.join(failing[:4])}" if failing else "") + ". Ask for a fix as a change, or open Files to look."),
                "detail": reason,
                "actions": [_action("change", "Ask the Builder to fix it", "Sends a change request with the failing tests named.",
                                    prefill="Make the failing tests pass without loosening them: " + (", ".join(failing[:4]) or "see the last test output") + ".")]}

    if failure.type == "revision.failed":
        return {"kind": "change_undone", "title": "The change could not be applied safely, so it was undone",
                "reason": "The module is back to its previous working version. Smaller, more specific changes succeed more often.",
                "detail": "",
                "actions": [_action("change", "Try a smaller change", "Describe one change at a time, naming the tab and the control or plot.")]}
    return None


def _failing_tests(run: RunRecord) -> list[str]:
    checks = _last(run, "build.checks")
    output = str((checks.data or {}).get("output", "")) if checks else ""
    output = re.sub(r"\x1b\[[0-9;]*m", "", output)
    return list(dict.fromkeys(re.findall(r"(?:FAIL|ERROR): (test\w+)", output)))


def _smaller(run: RunRecord) -> str:
    first = re.split(r"(?<=[.!?])\s", run.goal.strip(), maxsplit=1)[0]
    return first + " Start with the core tabs only; I will add the rest as features."


def retry_note(run: RunRecord, step: int) -> str:
    """The developer's note for a planning step being retried (the latest `workflow.retried` for that step)."""
    for event in reversed(run.events):
        if event.type == "workflow.retried" and event.data.get("step") == step:
            note = str(event.data.get("note") or "").strip()
            return f"The developer retried this step after it failed and adds: {note}\n\n" if note else ""
    return ""

