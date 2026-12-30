"""What went wrong in a run, in plain words, and what the developer can do next.

Work that opens is always handed over; what is not right yet is listed with a way to go on (`_open_points`). A failed step never leaves the developer at a dead end: every stopped run gets a reason a newcomer can read
and actions that lead somewhere (retry, retry with a note to the agent, describe a change, start over with
a simpler goal). Computed from run events only, so it costs no model tokens and works for old runs too.
"""

from __future__ import annotations

import re

from . import delivery
from .domain import RunRecord
from .native import REFUSED

NAMES = {"project_manager": "Project Manager", "researcher": "Researcher", "designer": "Designer",
         "builder": "Builder", "tester": "Tester"}
ARTIFACTS = {"task_spec": "the task spec", "research_brief": "the research brief", "ui_spec": "the page and tab design",
             "design_spec": "the code design", "test_plan": "the test plan", "project_plan": "the plan"}

TRANSIENT = re.compile(r"overloaded|rate.?limit|timed? ?out|timeout|connection|temporar|529|503|502|500|internal server", re.I)


def _action(action: str, label: str, hint: str, **extra) -> dict:
    return {"action": action, "label": label, "hint": hint, **extra}


def _last(run: RunRecord, *types: str):
    return next((e for e in reversed(run.events) if e.type in types), None)


def _kept(run: RunRecord, failure) -> str:
    """What became of the module when a build, feature or change was stopped part way (empty while planning)."""
    start = _last(run, "plan.approved", "revision.requested")
    if start is None:
        return ""
    if any(e.type == "module.restored" and e.data.get("attempt") and start.sequence < e.sequence < failure.sequence for e in run.events):
        return " Your module is back to its previous version, and what was written so far is kept for the next try."
    return " The files written so far are kept." if any(e.type == "build.files_written" and e.sequence > start.sequence for e in run.events) else ""


def explain(run: RunRecord, can_retry: bool = False, can_spend: bool = False) -> dict | None:
    """{"kind", "title", "reason", "detail", "actions"} for a run that stopped on a failure or was handed over with open
    points (`open`: [{"test", "says", "before"}]), else None. There is always at least one action.

    `actions[].action` is one of: retry (POST /runs/{id}/retry, optional note), restart (the same with "restart": true), accept
    and undo (POST /runs/{id}/accept, /undo), change (send a change request; `prefill` is a suggested text), new_run (start
    again, `prefill` is a suggested goal), wait (nothing to do now). `can_spend`: the budget that stopped the run has room again."""
    if handed := delivery.open_work(run):
        return _open_points(run, handed, can_spend)
    failure = _last(run, "agent.failed", "run.interrupted", "build.failed", "revision.failed")
    if failure is None:
        return None
    later = [e.type for e in run.events if e.sequence > failure.sequence]
    if any(t in later for t in ("workflow.retried", "build.retried", "build.continued", "build.completed", "revision.requested",
                                "revision.completed", "plan.ready", "criterion.question", "build.accepted", "build.undone")):
        return None  # already recovered
    data = failure.data or {}

    if failure.type == "run.interrupted" and data.get("by") == "user":
        built = any(e.type in ("build.completed", "revision.completed") for e in run.events)
        return {"kind": "stopped", "title": "You stopped the agents", "detail": "",
                "reason": (_kept(run, failure) or " The work accepted so far is kept.").strip(),
                "actions": ([_action("retry", "Keep going", "The agents pick up where they stopped."),
                             _action("retry", "Keep going with a hint", "Tell the agents what to do differently.", note=True)] if can_retry else [])
                           + [_action("change", "Ask for something else", "Say what the module should do instead.") if built or run.kind == "change" else
                              _action("new_run", "Start again", "Write the request again; this one stays in the list.", prefill=run.goal)]}
    if failure.type == "run.interrupted":
        return {"kind": "closed", "title": "The platform was closed while the agents were working",
                "reason": "Nothing is wrong with your request." + (_kept(run, failure) or " The work accepted so far is kept."), "detail": "",
                "actions": [_action("retry", "Keep going", "The agents pick up where they stopped."),
                            _action("retry", "Keep going with a hint", "Tell the agents what to do differently.", note=True)] if can_retry else []}
    if failure.type == "agent.failed":
        agent = NAMES.get(data.get("agent_id"), "An agent")
        error = str(data.get("error", ""))
        if "budget reached" in error:
            if can_retry and can_spend:
                return {"kind": "budget", "title": "The spending limit was reached, and there is room again",
                        "reason": "The platform stopped when the budget ran out. It has been raised since." + _kept(run, failure), "detail": error,
                        "actions": [_action("retry", "Keep going", "The agents pick up where they stopped.")]}
            return {"kind": "budget", "title": "The spending limit was reached",
                    "reason": "The platform stopped calling the model because this project or the whole platform reached its budget." + _kept(run, failure),
                    "detail": error,
                    "actions": [_action("wait", "Ask the owner to raise the budget",
                                        "The limit is set by CLAUDE_MODULE_BUDGET_USD (per project) and CLAUDE_BUDGET_USD (total) in .env. "
                                        "Restart the platform after raising it, and the agents can keep going from here.")]}
        if error.startswith(("API key rejected", "No credit left", "Spending limit reached")):
            return _account(error, can_retry)
        if refused := REFUSED.search(error):
            return {"kind": "blocked", "title": "Windows blocked a file the platform needs",
                    "reason": f"Windows refused to load \u201c{refused.group(1)}\u201d, a part of a Python package. This is a security rule of this "
                              "computer (often Smart App Control). Your request and your key are fine, and work accepted before this step is kept.",
                    "detail": error,
                    "actions": [_action("wait", "Get the latest platform, then restart it",
                                        "Stop the platform with Ctrl+C, run git pull in its folder, and start it again: newer versions work around files "
                                        "known to be blocked. If this comes back, send the problem report to whoever looks after the platform.")]
                               + ([_action("retry", "Keep going", "After the restart, the agent picks up this step; nothing is lost.")] if can_retry else [])}
        if "output limit" in error:
            return {"kind": "too_long", "title": f"The {agent} ran out of room while writing",
                    "reason": "The answer was longer than the model may write at once, even after the platform kept what was complete and asked for the rest.",
                    "detail": error,
                    "actions": [_action("retry", "Keep going", "The agent picks up this step; everything accepted before it is kept."),
                                _action("retry", "Keep going with a hint", "For example: write it more compactly, or leave out a tab for now.",
                                        note=True, prefill="Write it more compactly.")] if can_retry else []}
        if TRANSIENT.search(error) and "rejected" not in error:
            return {"kind": "service", "title": "The model service did not answer",
                    "reason": "This is a temporary problem with the connection or the model service, not with your request.",
                    "detail": error,
                    "actions": [_action("retry", "Keep going", "The agent picks up this step when the service answers; nothing is lost.")] if can_retry else []}
        if "rejected after repair" in error:
            name = error.split(" rejected", 1)[0].strip()
            what = ARTIFACTS.get(name, name)
            first = error.split(":", 1)[1].split(";")[0].strip() if ":" in error else error
            return {"kind": "invalid_artifact", "title": f"The {agent} could not get {what} right in two tries",
                    "reason": (f"The platform checks every agent's work before the next step. {what[:1].upper() + what[1:]} still had a "
                               f"problem after its repairs and a fresh try: {first}. A short hint to the {agent} usually gets it past this."),
                    "detail": error,
                    "actions": [_action("retry", "Keep going", "The agent picks up this step and keeps the earlier agents' work."),
                                _action("retry", f"Keep going with a hint to the {agent}",
                                        "Your hint is added to the agent's instructions for this step.", note=True,
                                        prefill=f"Fix this: {first}")] if can_retry else []}
        return {"kind": "error", "title": f"The {agent} stopped with an error",
                "reason": "Something unexpected went wrong in this step. Work accepted before it is kept.",
                "detail": error,
                "actions": [_action("retry", "Keep going", "The agent picks up this step."),
                            _action("retry", "Keep going with a hint", "Tell the agent what to do differently.", note=True)]
                           if can_retry else []}

    if failure.type in ("build.failed", "revision.failed"):
        return _after_tests(run, failure, data, can_retry)
    return None


def _account(error: str, can_retry: bool) -> dict:
    """The key or its account was refused (providers.base.account_problem): someone has to act before the run can go on."""
    if error.startswith("API key rejected"):
        kind, title = "key", "The API key was rejected"
        reason = ("The model service does not accept the key in the platform's .env file: it was mistyped, switched off, or is not "
                  "allowed to use this model. Your request is fine, and work accepted before this step is kept.")
        wait = _action("wait", "Correct the key in .env and restart the platform",
                       "Open .env in the platform's folder, paste the whole key, stop the platform with Ctrl+C, start it again, then keep going here.")
    elif error.startswith("No credit left"):
        kind, title = "credit", "The account has no credit left"
        reason = ("The key works, but the account it belongs to has no credit left, so the model service refuses every call. "
                  "Work accepted before this step is kept.")
        wait = _action("wait", "Ask the owner of the account to add credit",
                       "Only an admin or billing member can, under Billing in the provider's console. No restart is needed afterwards.")
    else:
        kind, title = "credit", "The key reached its spending limit"
        reason = ("The key works, but its account has a spending limit for it, and that is used up. This is not the platform's own budget. "
                  "Work accepted before this step is kept.")
        wait = _action("wait", "Ask the owner of the account to raise the limit",
                       "An admin sets it under Limits in the provider's console. No restart is needed afterwards.")
    retry = _action("retry", "Keep going", "Once that is done, the agent picks up this step; nothing is lost.")
    return {"kind": kind, "title": title, "reason": reason, "detail": error, "actions": [wait] + ([retry] if can_retry else [])}


FAULT = {"code": "The module's code does not yet do what the plan says.",
         "test": "A test checks the wrong thing; the code may be fine.",
         "design": "The plan itself cannot work as written.",
         "request": "What was asked cannot be done this way with this data or method."}


def _presses(run: RunRecord) -> int:
    start = delivery.work_start(run)
    return sum(e.type == "build.continued" and not e.data.get("auto") and (start is None or e.sequence > start.sequence) for e in run.events)


def _open_points(run: RunRecord, handed, can_spend: bool) -> dict:
    """The module is there and can be used; what is not right yet is the person's to decide on."""
    points = handed.data["open"]
    mine, change = [p for p in points if not p.get("before")], handed.type == "revision.completed"
    what = "change" if change else "feature" if run.kind == "feature" else "module"
    title = f"The {what} is ready to open. {len(mine)} thing{'s are' if len(mine) != 1 else ' is'} not right yet" if mine else f"The {what} is ready. Some older checks still fail"
    presses, halted = _presses(run), str(handed.data.get("halted") or "")
    reason = "You can open and use it now." if mine else "What fails was wrong before this work, so it is not caused by it. You can open and use the module now."
    if halted:
        reason += (" The agents stopped repairing because the budget ran out." if "budget reached" in halted else " The agents stopped repairing because the model could not be used any longer.")
    elif presses >= 2 and mine:
        reason += f" The Builder has tried {presses} times. If the list stays the same, tell it what you know, write the part again, or keep it as it is."
    fix = _action("retry", "Fix these", "The Builder goes on from here. The module stays usable, and a try that makes it worse is undone.")
    if halted and "budget reached" in halted and not can_spend:
        fix = _action("wait", "To have them fixed, raise the budget", "The limit is set by CLAUDE_MODULE_BUDGET_USD (per project) and CLAUDE_BUDGET_USD (total) in .env. "
                      "Restart the platform after raising it, and the Builder can go on from here.")
    actions = [fix]
    choice = delivery.ways(run, points) if fix["action"] == "retry" else None
    if choice:  # the text of each can be changed before it is sent
        reason += f" What the agents could not mend: {choice['cause']}"
        actions = [_action("change", way["title"], way["means"], prefill=way["do"]) if way["asks_for_less"] else _action("retry", way["title"], way["means"], note=True, prefill=way["do"])
                   for way in choice["ways"]] + ([fix] if any(not p.get("test") for p in mine) or all(way["asks_for_less"] for way in choice["ways"]) else [])
    elif fix["action"] == "retry":
        actions.append(_action("retry", "Fix these with a hint", "Tell the Builder what you know, for example which value is right.", note=True))
    actions.append(_action("accept", "Keep it as it is", "The list goes away. You can still ask for a change at any time."))
    if handed.data.get("can_undo"):
        actions.append(_action("undo", f"Undo this {what}", "The module goes back to how it was before."))
    if presses >= 1 and fix["action"] == "retry":
        actions.append(_action("restart", "Write this part again", "The Builder starts this part over from the approved plan, knowing what went wrong."))
    return {"kind": "open_points", "title": title, "reason": reason, "detail": halted, "open": points, "actions": actions}


def _after_tests(run: RunRecord, failure, data: dict, can_retry: bool) -> dict:
    """The work did not end in something that opens (or, in older runs, that passed its tests): say why, and always offer a way on."""
    rolled_back = bool(data.get("rolled_back"))
    revision = failure.type == "revision.failed"
    start = delivery.work_start(run)
    diagnosis = next((e.data for e in reversed(run.events) if e.type == "build.diagnosed" and e.sequence < failure.sequence and e.data.get("available")
                      and (start is None or e.sequence > start.sequence)), None)
    failing, presses = _failing_tests(run), _presses(run)
    if revision:
        kind, title = "change_undone", "The change did not work out, so it was undone"
        state = "The module is back to its previous version; the attempt is kept, so nothing is lost."
    elif rolled_back:
        kind, title = "feature_rolled_back", "The new feature did not work out yet, so the module was put back"
        state = "Your module is exactly as it was before this feature; the attempt is kept, so nothing is lost."
    else:
        kind, title = "tests_fail", "The module is written, but it does not work yet"
        state = "All the files were written and kept."
    if diagnosis:
        reason = f"{state} The Builder looked into it: {diagnosis['cause']} {FAULT.get(diagnosis.get('at_fault'), '')}".strip()
    else:
        reason = state + (f" These tests still fail: {', '.join(failing[:4])}." if failing else "")
    fix = diagnosis.get("fix", "") if diagnosis else ""
    request = str(start.data.get("request") or "") if start is not None else ""
    actions = []
    if can_retry:
        actions.append(_action("retry", "Keep going", ("The Builder picks up the attempt and applies: " + fix) if fix else "The Builder picks up the attempt and repairs it."))
        actions.append(_action("retry", "Keep going with a hint", "Your hint goes to every agent that works on this.", note=True))
        if presses >= 1:
            actions.append(_action("restart", "Write this part again", "The Builder starts this part over from the approved plan, knowing what went wrong."))
    again = (f"{request or run.goal}\n\nAn earlier try at this did not work: {diagnosis['cause']} {'Make it so that: ' + fix if fix else ''}".strip() if diagnosis else request or run.goal)
    if revision:
        actions.append(_action("change", "Ask for it another way", "Sends a new change request; say it differently, or in smaller steps.", prefill=again))
    elif diagnosis and diagnosis.get("at_fault") in ("design", "request") or rolled_back and (presses >= 2 or not actions):
        actions.append(_action("new_run", "Plan it again with this finding",
                               "The team plans it again knowing why this try could not work; you approve the new plan.", prefill=again))
    if diagnosis and diagnosis.get("at_fault") in ("design", "request"):  # more repairs cannot fix a plan that is wrong
        actions.insert(0, actions.pop())
    if not actions:
        actions.append(_action("change", "Ask the Builder to fix it", "Sends a change request with the failing tests named.",
                               prefill="Make the failing tests pass without loosening them: " + (", ".join(failing[:4]) or "see the last test output") + "."))
    return {"kind": kind, "title": title, "reason": reason, "detail": str(data.get("reason", "")) or fix,
            "diagnosis": diagnosis, "actions": actions}


def _failing_tests(run: RunRecord) -> list[str]:
    checks = _last(run, "build.checks")
    output = str((checks.data or {}).get("output", "")) if checks else ""
    output = re.sub(r"\x1b\[[0-9;]*m", "", output)
    return list(dict.fromkeys(re.findall(r"(?:FAIL|ERROR): (test\w+)", output)))


def retry_note(run: RunRecord, step: int) -> str:
    """The developer's note for a planning step being retried (the latest `workflow.retried` for that step)."""
    for event in reversed(run.events):
        if event.type == "workflow.retried" and event.data.get("step") == step:
            note = str(event.data.get("note") or "").strip()
            if event.data.get("auto"):
                return f"{note}\n\n" if note else ""
            return f"The developer retried this step after it failed and adds: {note}\n\n" if note else ""
    return ""

