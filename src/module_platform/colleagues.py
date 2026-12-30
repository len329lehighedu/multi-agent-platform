"""How the agents work together: one asks another, who answers from the part they are responsible for, and corrects that part when the
question shows that it is wrong.

Until 2026-12-28 every agent did its part and passed it on; nobody could say "this does not fit" to the one who could change it, and a
module about an outbreak that students should "see happen" was planned, built and tested without anything that moves. Every exchange is
an event of the run, so the person can read who asked whom, what was answered and what changed because of it."""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import artifacts as checks
from .providers.base import ModelRequest
from .reports import shortened

MANAGER = "project_manager"
OWNS = {MANAGER: "task_spec", "researcher": "research_brief", "designer": "ui_spec", "builder": "design_spec", "tester": "test_plan"}
FOR = {MANAGER: "what the user wants and the scope", "researcher": "the science: method, data, formulas, tolerances",
       "designer": "what the learner sees: tabs, controls, plots, page", "builder": "the code design: files, engine functions", "tester": "tests, criteria and evidence"}
PER_STEP, PER_REVIEW, PER_RUN = 2, 4, 14  # questions of a specialist in a step, of the Project Manager in the review, and in all
FOLLOWS = {"builder": "the files, engine functions, inputs and packages it needs", "tester": "the cases and sizes for what is new or different, and none for what is gone"}

ASK_NOTE = ("You work in a team. When your part cannot be right because of somebody else's (a contradiction, something missing, something the user asked for that no "
            "part has), do not guess and do not pass it on (a sentence such as \"somebody should confirm this\" means that you should have asked): set `ask_colleague` to {\"to\": \"" + "|".join(OWNS) + "\", \"question\": \"what you need, why, and what you "
            "propose\"} and `artifact` to null. They answer or correct their part, and you go on. Ask only what changes your work; otherwise `ask_colleague` is null.")

ANSWER_FORMAT = """
A colleague asks you something about the part you are responsible for. Answer it so that they can go on at once: decide, give the number, name or formula,
and say why in a sentence. Hold it against what the user asked for, in their own words. When the question shows that your part is wrong or incomplete,
say so and correct it. When the colleague is wrong, say that as plainly.
Reply with one JSON object and nothing else:
{"message": "your answer to the colleague, at most 120 words", "question": null, "handoff_summary": "one sentence: what was decided",
 "artifact": {"corrected": {only the top-level fields of your own artifact that change, each complete; {} when nothing changes}}}
"""


def wanted(reply: dict, asker: str) -> tuple[str, str] | None:
    """(colleague, question) when an answer asks one."""
    ask = reply.get("ask_colleague")
    if not isinstance(ask, dict):
        return None
    to, question = str(ask.get("to", "")).strip().lower().replace(" ", "_"), str(ask.get("question", "")).strip()
    return (to, question[:1500]) if to in OWNS and to != asker and question else None


def agreed(run) -> list[str]:
    """What colleagues settled among themselves, for every later step. What was said during a repair ("it blocks 11 tests", "it stays at 6 of 10") is
    about the code of that moment and ends when the checks pass: the Project Manager sent repaired work back for it, twice in one run (live, 2026-12-29)."""
    built = next((e.sequence for e in run.events if e.type == "plan.approved"), None)
    passed = max((e.sequence for e in run.events if e.type == "build.checks" and e.data.get("passed")), default=-1)
    return [f"{e.data['to']} to {e.data['from']}: {e.data['decided']}" for e in run.events if e.type == "team.answered" and e.data.get("decided")
            and (e.sequence > passed or (built is not None and e.sequence < built))]


def asked_so_far(run, asker: str | None = None, step=None) -> int:
    """Questions of the whole run, or of one agent in one step (also when the step was tried again)."""
    return sum(e.type == "team.asked" and (asker is None or (e.data["from"], e.data.get("step")) == (asker, step)) for e in run.events)


def limit(asker: str) -> int:
    return PER_REVIEW if asker == MANAGER else PER_STEP


def follow(workflow, run_id: str, since: int) -> None:
    """Tell those who wrote their part before a correction. The Designer moved a plot and said "the test case is for its owner", whom nobody
    told (live, 2026-12-28). `since`: the event after which corrections count."""
    run = workflow.orchestrator.store.get(run_id)
    news = [f"- {e.data['to']}: {e.data['decided'] or e.data['answer'][:300]}" for e in run.events if e.sequence > since and e.type == "team.answered" and e.data.get("changed")]
    news += [f"- {e.data['criterion_id']} now reads: {e.data['statement']}" for e in run.events if e.sequence > since and e.type == "criterion.changed"]
    changed = {e.data["to"] for e in run.events if e.sequence > since and e.type == "team.answered" and e.data.get("changed")}
    if not news:
        return
    for to, what in FOLLOWS.items():
        if OWNS[to] in workflow.artifacts(run) and changed != {to}:
            ask(workflow, run_id, MANAGER, to, "After you wrote your part, the team agreed on this:\n" + "\n".join(news)
                + f"\nBring your part in line: {what}. Correct it, or say that nothing has to change.", evidence=_parts(workflow, run_id, changed))


def _parts(workflow, run_id: str, owners: set[str]) -> str:
    known = workflow.artifacts(workflow.orchestrator.store.get(run_id))
    return shortened("\n".join(f"{OWNS[to]} as it is now:\n{json.dumps(known[OWNS[to]], separators=(',', ':'))}" for to in sorted(owners) if OWNS[to] in known), 40_000)


def ask(workflow, run_id: str, asker: str, to: str, question: str, evidence: str = "", may_correct: bool = True, step=None) -> str:
    """The colleague's answer, always as text. A correction of their own artifact is taken when it passes the same checks as the artifact did."""
    from .workflow import _add_usage, parse_agent_reply
    store = workflow.orchestrator.store
    run, name = store.get(run_id), OWNS[to]
    known = workflow.artifacts(run)
    agent = workflow.orchestrator.agents.get(to)
    composed = workflow.skills.compose(agent, tuple(known.get("task_spec", {}).get("tags", ())))
    workflow._emit(run_id, "team.asked", {"from": asker, "to": to, "question": question, "step": step})
    workflow._emit(run_id, "agent.started", {"agent_id": to, "step": "colleague", "skills": [], "references": [], "prompt_tokens_est": composed.tokens_est})
    may_correct = may_correct and name in known and to != MANAGER and not any(e.type == "plan.ready" for e in run.events)  # an approved plan is the user's
    persons = [f"Goal: {run.goal}", *(f"- {m.content}" for m in run.messages if m.role == "user")]
    context = "\n\n".join([
        "What the user asked for:\n" + "\n".join(dict.fromkeys(persons)),
        *([f"What the team agreed:\n" + "\n".join(agreed(run)[-6:])] if agreed(run) else []),
        *([f"task_spec:\n{json.dumps(known['task_spec'], separators=(',', ':'))}"] if "task_spec" in known and to != MANAGER else []),
        *([f"Your part, {name}:\n{json.dumps(known[name], separators=(',', ':'))}"] if name in known else []),
        *([f"What {asker} shows you:\n{evidence}"] if evidence else []),
        f"{asker} asks you:\n{question}",
        ("You may correct your part." if may_correct else "The plan is approved: answer, and leave `corrected` empty.") + " Reply in English with the JSON object described in your instructions."])
    started, usage, answer, decided, changed, errors = time.monotonic(), {}, "", "", [], []
    messages = [{"role": "user", "content": context}]
    try:
        for _turn in range(2):  # a correction that its own checks refuse is given back once, as any part is
            response = workflow.providers[workflow._provider_id(run)].generate(ModelRequest(
                run_id, to, f"{composed.text}\n\n{ANSWER_FORMAT}" + (f"\nYour artifact has these fields (`?` = optional):\n{workflow.schemas.describe(name)}\n" if may_correct else ""),
                tuple(messages), metadata={"json": True, "tier": agent.tier, "key": "colleague", "think": True, "project_id": run.project_id}))
            _add_usage(usage, response.usage)
            reply = parse_agent_reply(response)
            answer, decided = str(reply["message"] or "").strip(), str(reply["summary"] or "").strip()[:300]
            corrected = (reply.get("artifact") or {}).get("corrected") if isinstance(reply.get("artifact"), dict) else None
            if not may_correct or not isinstance(corrected, dict) or not corrected:
                errors = []
                break
            changed, errors = _correct(workflow, run_id, to, name, corrected, asker)
            if not errors:
                break
            messages += [{"role": "assistant", "content": response.text},
                         {"role": "user", "content": "Your correction is not taken yet, because it fails these checks:\n- " + "\n- ".join(errors[:8]) + "\nReturn the full JSON object again."}]
    except Exception as error:  # a question never costs the work
        answer = answer or f"(no answer: {str(error)[:200]}) Decide it yourself and say what you assumed."
    workflow._emit(run_id, "agent.completed", {"agent_id": to, "step": "colleague", "usage": usage, "attempts": 1, "latency_ms": int((time.monotonic() - started) * 1000)})
    workflow._emit(run_id, "team.answered", {"from": asker, "to": to, "answer": answer, "decided": decided, "changed": changed,
                                             **({"refused": errors[:8]} if errors else {})})
    if errors:  # what they say they changed is not in their part: the asker must know
        return (f"{answer}\n\nThis is agreed, but {name} could not be changed: the correction failed its checks ({'; '.join(errors[:3])}). "
                "Put what was agreed into your own part, in words the Builder can follow.")
    if not changed:
        return answer
    now = workflow.artifacts(store.get(run_id))[name]
    return f"{answer}\n\nCorrected in {name}, and it counts from now on:\n" + shortened(json.dumps({key: now.get(key) for key in changed}, separators=(",", ":")), 40_000)


def _correct(workflow, run_id: str, to: str, name: str, corrected: dict, asker: str) -> tuple[list[str], list[str]]:
    """(the fields that changed, the checks the correction fails and the present part does not). What code can put right (a control type of
    another name, a missing field) it puts right first."""
    from . import usable
    from .workflow import STEPS
    run = workflow.orchestrator.store.get(run_id)
    known = workflow.artifacts(run)
    fields = workflow.schemas.schema(name).get("properties", {})
    new = {**known[name], **{key: value for key, value in corrected.items() if key in fields}}
    changed = [key for key in new if new[key] != known[name].get(key)]
    step = next(step for step in STEPS if step.artifact == name)
    workflow.schemas.settle(name, new)
    checks.tidy_names(name, new)
    existing = workflow._existing(run)
    if not changed:
        return [], []
    before = set(workflow._validate(step, known[name], known, existing))
    errors = [error for error in workflow._validate(step, new, known, existing) if error not in before]
    if errors:
        settled = usable.settle(name, new, workflow.schemas.schema(name), known, existing, run.goal)
        left = [error for error in workflow._validate(step, settled[0], known, existing) if error not in before] if settled else errors
        if left:
            return [], errors
        new = settled[0]
    (Path(run.workspace_path) / "artifacts" / f"{name}.json").write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    workflow._emit(run_id, "artifact.accepted", {"agent_id": to, "name": name, "step": STEPS.index(step), "path": f"artifacts/{name}.json",
                                                 "summary": f"Corrected after a question from {asker}: {', '.join(changed)}", "artifact": new})
    if name == "ui_spec" and "design_spec" in known:  # a tab or a section that is new needs its file in the code design
        design = json.loads(json.dumps(known["design_spec"]))
        now = {**known, "ui_spec": new}
        errors = workflow._validate(next(s for s in STEPS if s.artifact == "design_spec"), design, now, existing)
        added = checks.add_missing_files(design, errors) if errors else []
        if added:
            (Path(run.workspace_path) / "artifacts" / "design_spec.json").write_text(json.dumps(design, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            workflow._emit(run_id, "artifact.accepted", {"agent_id": "builder", "name": "design_spec", "step": 3, "path": "artifacts/design_spec.json",
                                                         "summary": f"Files added for the corrected ui_spec: {', '.join(added)}", "artifact": design})
    return changed, []
