"""Orchestrator-driven planning workflow.

The Project Manager orchestrates; a specialist asks a colleague when its part depends on theirs (colleagues.py). Each step
hands a task to one agent, which returns a schema-validated artifact. Deterministic
checks (schema, cross-artifact consistency) run in code; a failure triggers a
targeted repair request, then fresh attempts. An artifact that still fails is made
usable by code where it can be (usable.py) and accepted with open remarks; only one
that lacks something essential ends the run. Downstream agents receive artifacts,
not chat history.

A run created with a guided setup first agrees on a brief with the user (brief.py) and
plans from it.

A specialist may ask the user one question; that pauses the run in a persisted
`awaiting_user` state and the answer resumes the same step. This workflow produces
a plan only: no agent writes code or runs tools yet.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import re
import time
from pathlib import Path
from threading import Condition, Thread

from . import artifacts as checks
from . import brief as setup
from . import colleagues
from . import gitinfo
from . import healing
from . import history
from . import test_edits
from . import usable
from .activity import Activity, tool_line
from .recovery import retry_note
from .artifacts import ArtifactSchemas
from .domain import Message, RunRecord, RunStage, RunStatus
from .environment import module_environment_note
from .orchestrator import Orchestrator
from .providers.base import ModelProvider, ModelRequest, loads_lenient
from .skills import SkillLibrary
from .layout import entry_stem
from .workspaces import file_index, fingerprint, module_files, provided_files, provided_files_note, repeated_rows_note

MANAGER = "project_manager"
PLANNED_FROM = "module-at-plan.json"  # in the run's records: the commit and the files the planning agents worked from
RELEASE_WAIT = 3.0  # seconds a request waits for a run that is finishing

REPLY_FORMAT = """
Plan-only mode: do not write code, use tools, or claim anything was built, tested or run.
Reply with one JSON object and nothing else:
{"message": "plain text for the user, at most 120 words", "question": "one question or null", "handoff_summary": "at most 60 words for the next agent", "artifact": <object described below, or null>}
"""

SIZES_NOTE = ("These plots have no entry in `magnitudes`, so a curve of the right shape but the wrong size would pass. For each give "
              "{plot, case_id, at, expression, expected, tolerance}, the case that pins its value at a known point (`expression` is the formula with its numbers, worked out by the platform), or {plot, skip_reason}. "
              "It guards against a value ten times off, so the tolerance is wide (within a factor of two, or 20%), never tight agreement of two different methods: ")


@dataclass(frozen=True, slots=True)
class Step:
    agent_id: str
    stage: RunStage
    task: str
    artifact: str | None = None
    needs: tuple[str, ...] = ()
    may_ask: bool = False
    only_skills: tuple[str, ...] | None = None
    digest: bool = False  # receive condensed design_spec / test_plan instead of the full artifacts
    ask_about: str = ""  # what this step may ask the user about (one question at most)


STEPS = (
    Step(MANAGER, RunStage.PLANNING, "Turn the user's request into a task_spec for an interactive teaching module (machine learning, or the physics, chemistry or mathematics of the request; train, test and predict only when something is learned from data).", artifact="task_spec", may_ask=True,
         ask_about="the request is ambiguous about the goal or scope (what the module is for, who uses it); leave scientific and technical choices to the specialists"),
    Step("researcher", RunStage.ARCHITECTURE, "Decide the model, inputs, hyperparameters, algorithm, packages and the independent scientific oracle.", artifact="research_brief", needs=("task_spec",), may_ask=True,
         ask_about="the depth of the science changes the module: how advanced the method should be, which advanced hyperparameters learners should control, or a number in the task spec that the method cannot reach for this data"),
    Step("designer", RunStage.ARCHITECTURE, "Design what the learner sees: the page sections that teach around the app (an outline for each), and each tab's controls, plots and reading order. Write the ui_spec only, no code.", artifact="ui_spec", needs=("task_spec", "research_brief"), may_ask=True,
         ask_about="a presentation choice that is the user's: how much theory the page should carry, or which comparison or plot matters most to the lesson"),
    Step("builder", RunStage.BUILDING, "Design the system that implements the ui_spec: files, engine API, train/test/predict separation (when something is learned from data), performance. The ui_spec already fixes tabs, controls, plots and page sections; do not repeat them. Design only.", artifact="design_spec", needs=("task_spec", "research_brief", "ui_spec"), may_ask=True,
         ask_about="a code or system design choice the user must make: how tabs share state, what runs on a button versus live on a slider, or a performance trade-off (speed against accuracy)"),
    Step("tester", RunStage.QA, "Create the test plan: cases per layer, edge cases, and oracle checks. Nothing has been run yet.", artifact="test_plan", needs=("task_spec", "research_brief", "ui_spec", "design_spec"), digest=True),
    Step(MANAGER, RunStage.REVIEW, "First lead the review of the plan: take each thing the user asked for, in their own words (what they want to see, do and understand), and find the tab, control, plot or function that gives it. When one is missing, half done or contradicted by another part, ask its owner to correct it (`ask_colleague`, one owner at a time) before you write anything. Check the claims too: a number or a comparison the module must show has to be true. What computes for more than a moment (training, a fit, a sweep of settings) starts from a button, also when the user speaks of sliders: a slider sets its value, so never ask for such a button to go. When that corrects a criterion of ours (never a number the user gave), return it whole in a top-level field `changed_criteria`: [{\"criterion_id\", \"statement\", \"why\"}]. Then synthesize the accepted artifacts into the project_plan the user will approve before any build: what the module does, the algorithm, how success is defined, and what the user can do with the MVP.",
         artifact="project_plan", needs=("task_spec", "research_brief", "ui_spec", "design_spec", "test_plan"), only_skills=("plan-synthesis", "stage-gating-and-handoff"), digest=True),
)


class ArtifactRejected(RuntimeError):
    """An artifact that still fails its checks. `usable`: (the reply with the artifact made usable, what stays open), if it can be."""

    def __init__(self, message: str, usable: tuple[dict, list[str]] | None = None):
        super().__init__(message)
        self.usable = usable


def condense(name: str, artifact: dict) -> dict:
    """Compact view of the large artifacts for the final synthesis (fewer input tokens)."""
    if name == "ui_spec":
        return {
            "sections": [f"{s['name']} ({s['label']}): {s['purpose']}" for s in artifact["sections"]],
            "tabs": [{"id": t["id"], "title": t["title"], "controls": [f"{c['id']}:{c['type']}" + (f"->{c['hyperparameter']}" if c.get("hyperparameter") else "") for c in t["controls"]],
                      "plots": [f"{p['id']} [{p['role']}]: {p['question_answered']}" for p in t["plots"]]} for t in artifact["tabs"]],
        }
    if name == "design_spec":
        return {
            "files": [f"{f['path']} ({f['role']})" for f in artifact["files"]],
            "engine_api": [f"{e['function']} -> {e['outputs']}" for e in artifact.get("engine_api", [])],
            **({"tabs": [{"id": t["id"], "title": t["title"], "controls": [c["id"] for c in t["controls"]],
                          "plots": [p["question_answered"] for p in t["plots"]]} for t in artifact["tabs"]]} if artifact.get("tabs") else {}),
            "performance": artifact["performance"]["strategy"],
        }
    if name == "test_plan":
        return {
            "cases": [f"{c['id']} [{c['layer']}{', edge' if c['edge_case'] else ''}] covers {','.join(c['criterion_ids'])}" for c in artifact["cases"]],
            "oracle_checks": [f"{o['id']}: {o['description']} (tolerance {o['tolerance']})" for o in artifact["oracle_checks"]],
            "not_runnable": artifact["not_runnable"],
        }
    return artifact


def parse_agent_reply(response) -> dict:
    data = response.structured_output
    if data is None:
        # A reply sometimes wraps the object in a sentence or a code fence, or writes `\d` from a regex unescaped.
        parsed = loads_lenient(response.text)
        data = parsed if isinstance(parsed, dict) else None
    if data and not str(data.get("message") or "").strip():
        # The work without the sentence about it, or without its envelope, was thrown away and paid for again. An object in the middle of prose is only a quote.
        bare = re.fullmatch(r"\s*(?:```\w*\s*)?\{.*\}\s*(?:```)?\s*", response.text, re.S) and not {"artifact", "question", "handoff_summary", "message"} & set(data)
        data = {"artifact": data} if bare else dict(data)
        data["message"] = str(data.get("handoff_summary") or data.get("question") or "").strip() or ("Here is my part." if data.get("artifact") else "")
    if not data or not str(data["message"]).strip():
        return {"message": response.text.strip(), "question": None, "summary": response.text.strip()[:300], "artifact": None}
    artifact = data.get("artifact")
    if isinstance(artifact, str) and artifact.strip().startswith("{"):  # the object sent as a JSON string
        try:
            data = {**data, "artifact": json.loads(artifact)}
        except json.JSONDecodeError:
            pass
    question = data.get("question")
    return {
        "message": str(data["message"]).strip(),
        "question": str(question).strip() if question else None,
        "summary": str(data.get("handoff_summary") or data["message"]).strip()[:400],
        "artifact": data.get("artifact"),
        "changed_criteria": data.get("changed_criteria"),
        "ask_colleague": data.get("ask_colleague"),
    }


def _answered(run: RunRecord) -> list[tuple[str, Message]]:
    """What the agents asked while planning, each with the person's answer. The question is the whole message they read: a
    recommendation often stands before the question itself."""
    messages, last, asked, found = {m.id: m for m in run.messages}, None, None, []
    for event in run.events:
        if event.type == "question.asked":
            question = str(event.data.get("question", ""))
            asked = last.content if last and last.content.endswith(question) else question
        elif event.type == "message.created" and (message := messages.get(event.data.get("message_id"))):
            if message.role == "agent":
                last = message
            elif asked and message.role == "user":
                found.append((asked, message))
                asked = None
    return found


CHANGED_CRITERIA = ("If the answer changes an acceptance criterion of the task_spec, also return a top-level field `changed_criteria`: "
                    '[{"criterion_id": "AC1", "statement": "the whole new statement, with the numbers agreed", "why": "one sentence"}]. '
                    "Only what the answer changes, nothing else.")


def _add_usage(total: dict, usage: dict) -> None:
    for key, value in usage.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total[key] = total.get(key, 0) + value
        else:
            total[key] = value


class StoppedByUser(BaseException):
    """The person pressed Stop. Not an Exception: the many places that go on when one model call fails must not go on after this."""


class Stoppable:
    """A provider that asks before and after each model call, and before each tool, whether the person has stopped the run,
    and says what is being done (`activity`)."""

    def __init__(self, provider, check, activity: Activity | None = None):
        self._provider, self._check, self._activity = provider, check, activity or Activity()

    def __getattr__(self, name):  # everything else, and `work` only when the provider has it
        found = getattr(self._provider, name)
        if name != "work":
            return found

        def work(request, call, **limits):
            def checked(tool, given):
                self._check(request.run_id)
                doing = tool_line(tool, given)
                if doing:
                    self._activity.say(request.run_id, request.agent_id, doing)
                try:
                    return call(tool, given)
                finally:
                    self._activity.say(request.run_id, request.agent_id, "Thinking about the next step", passing=True)
            self._check(request.run_id)
            return found(self._activity.follow_work(request), checked, **limits)
        return work

    def generate(self, request):
        self._check(request.run_id)
        try:
            return self._provider.generate(self._activity.follow(request))
        finally:  # also when the call failed: the next step must not begin
            self._check(request.run_id)


class PlanningWorkflow:
    def __init__(self, orchestrator: Orchestrator, providers: dict[str, ModelProvider], default_provider: str,
                 skills: SkillLibrary, schemas: ArtifactSchemas):
        self.orchestrator = orchestrator
        self.activity = Activity()
        self.providers = {name: Stoppable(provider, self._check_stopped, self.activity) for name, provider in providers.items()}
        self._stopping: set[str] = set()
        self.default_provider = default_provider
        self.skills = skills
        self.schemas = schemas
        self._lock = Condition()  # also signalled when a run is released
        self._active: set[str] = set()
        self.setup = setup.GuidedSetup(self, skills.root.parent / "agents" / "guided-setup.md")

    # -- entry point -------------------------------------------------------

    def submit(self, run_id: str, content: str) -> RunRecord:
        """Start the workflow with the first message, or answer a pending question."""
        if not content.strip():
            raise ValueError("content is required")
        if setup.in_setup(self.orchestrator.store.get(run_id)):
            return self.setup.chat(run_id, content)
        with self._lock:
            if not self._lock.wait_for(lambda: run_id not in self._active, timeout=RELEASE_WAIT):
                raise ValueError("this run is already working")
            run = self.orchestrator.store.get(run_id)
            paused = self._pending_pause(run)
            if paused is not None:
                start = paused["step"]
            elif not any(e.type == "workflow.started" for e in run.events):
                start = 0
            else:
                raise ValueError("the plan is ready: approve it to start the build, or press Plan it again" if any(e.type == "plan.ready" for e in run.events) else "this run has finished; start a new run")
            provider_id = self._provider_id(run)
            if provider_id not in self.providers:
                raise ValueError(f"provider is not available: {provider_id}")
            self._active.add(run_id)
        try:
            run = self.orchestrator.receive_message(run_id, content)
            if paused is not None:
                run.append_event("question.answered", {"agent_id": STEPS[start].agent_id, "step": start})
            else:
                self.begin(run)
            run.status = RunStatus.ACTIVE
            self.orchestrator.store.save(run)
            Thread(target=self._execute, args=(run_id, start), daemon=True).start()
        except Exception:
            with self._lock:
                self._active.discard(run_id)
                self._lock.notify_all()
            raise
        return run

    def begin(self, run: RunRecord) -> None:
        """Record that planning starts (at once, or from a confirmed brief)."""
        run.append_event("workflow.started", {"steps": [s.agent_id for s in STEPS], "provider": self._provider_id(run)})

    def can_retry(self, run: RunRecord) -> bool:
        """A planning step that failed (a provider error, or an artifact rejected after its repair) can run again,
        keeping every artifact accepted before it."""
        types = {e.type for e in run.events}
        if not (run.status == RunStatus.FAILED and "workflow.started" in types and not types & {"plan.ready", "plan.approved"}):
            return False
        # A run made before a step was added to STEPS (e.g. the Designer) has later artifacts but not that one:
        # the missing step cannot run after them, so such a run is started again instead.
        accepted = set(self.artifacts(run))
        start = next((i for i, step in enumerate(STEPS) if step.artifact not in accepted), None)
        return start is not None and not any(step.artifact in accepted for step in STEPS[start + 1:])

    def retry(self, run_id: str, note: str = "") -> RunRecord:
        """`note` is the developer's guidance for the failed step's agent (shown to it on this retry only)."""
        with self._lock:
            if not self._lock.wait_for(lambda: run_id not in self._active, timeout=RELEASE_WAIT):
                raise ValueError("this run is already working")
            run = self.orchestrator.store.get(run_id)
            if not self.can_retry(run):
                raise ValueError("only a run whose planning step failed can be retried")
            accepted = set(self.artifacts(run))
            start = next(index for index, step in enumerate(STEPS) if step.artifact not in accepted)
            self._active.add(run_id)
        try:
            run.append_event("workflow.retried", {"step": start, "agent_id": STEPS[start].agent_id,
                                                  **({"note": note.strip()[:1000]} if note.strip() else {})})
            run.status = RunStatus.ACTIVE
            self.orchestrator.store.save(run)
            Thread(target=self._execute, args=(run_id, start), daemon=True).start()
        except Exception:
            with self._lock:
                self._active.discard(run_id)
                self._lock.notify_all()
            raise
        return run

    def claim(self, run_id: str) -> None:
        with self._lock:
            # A run that has just settled is released a moment after its last event: wait for that, not refuse.
            if not self._lock.wait_for(lambda: run_id not in self._active, timeout=RELEASE_WAIT):
                raise ValueError("this run is already working")
            self._active.add(run_id)

    def _check_stopped(self, run_id: str) -> None:
        if run_id in self._stopping:
            raise StoppedByUser()

    def stop(self, run_id: str) -> RunRecord:
        """Stop the agents after the call or the check they are in. The run can go on later from what was accepted."""
        with self._lock:
            if run_id not in self._active:
                raise ValueError("nobody is working on this run right now")
            if run_id not in self._stopping:
                self._stopping.add(run_id)
                self._emit(run_id, "run.stopping", {})
        return self.orchestrator.store.get(run_id)

    def stopped(self, run_id: str) -> None:
        run = self.orchestrator.store.get(run_id)
        agent = next((e.data.get("agent_id") for e in reversed(run.events) if e.type == "agent.started"), None) or MANAGER
        run.status = RunStatus.FAILED
        run.append_event("run.interrupted", {"agent_id": agent, "by": "user", "message": "You stopped the agents."})
        self.orchestrator.store.save(run)

    def release(self, run_id: str) -> None:
        self.activity.clear(run_id)  # nobody works: the next stretch begins with an empty report
        with self._lock:
            self._active.discard(run_id)
            self._stopping.discard(run_id)
            self._lock.notify_all()

    def artifacts(self, run: RunRecord) -> dict[str, dict]:
        """The accepted artifacts, with every criterion as it reads now. The accepted event is history and stays as it was."""
        found, changed = {}, {}
        for event in run.events:
            if event.type == "artifact.accepted":
                found[event.data["name"]] = event.data["artifact"]
                if event.data["name"] == "task_spec":
                    changed = {}
            elif event.type == "criterion.changed":
                changed[event.data["criterion_id"]] = event.data
        if changed and "task_spec" in found:
            task = found["task_spec"] = deepcopy(found["task_spec"])
            for criterion in task.get("acceptance_criteria", []):
                if criterion.get("id") in changed:
                    change = changed[criterion["id"]]
                    criterion.pop("quote", None)
                    # What a person agreed to is theirs, word for word; what an agent corrected stays an estimate.
                    criterion.update(statement=change["statement"], **({"source": "planner"} if self._is_agent(change.get("by"))
                                                                       else {"source": "user", "quote": change.get("quote") or change["statement"]}))
        return found

    def _is_agent(self, name) -> bool:
        return name in self.orchestrator.agents.ids()

    def amend_criterion(self, run_id: str, criterion_id: str, statement: str, why: str, by: str, quote: str = "") -> RunRecord:
        """Change what a criterion says from now on; everything that reads `artifacts` follows. `by` is the person who agreed
        (their numbers then bind the Builder) or the id of the agent that corrected an estimate. `quote`: the words the person
        agreed to, when that was not the whole statement."""
        run, statement = self.orchestrator.store.get(run_id), " ".join(str(statement or "").split())
        criterion = next((c for c in self.artifacts(run).get("task_spec", {}).get("acceptance_criteria", []) if c.get("id") == criterion_id), None)
        if criterion is None:
            raise ValueError(f"this plan has no criterion {criterion_id}")
        if not statement:
            raise ValueError("write what the criterion should say")
        if statement == criterion.get("statement"):
            return run
        run.append_event("criterion.changed", {"criterion_id": criterion_id, "before": criterion.get("statement", ""), "statement": statement,
                                               "why": str(why or "").strip()[:600], "by": by, **({"quote": quote} if quote else {})})
        return self.orchestrator.store.save(run)

    def edit_criterion(self, run_id: str, criterion_id: str, statement: str) -> RunRecord:
        """The person rewords a criterion in the plan before approving it: no model call, and it counts as theirs."""
        self.claim(run_id)
        try:
            run = self.orchestrator.store.get(run_id)
            types = {e.type for e in run.events}
            if "plan.ready" not in types or "plan.approved" in types:
                raise ValueError("a criterion can be changed while the plan waits for your approval")
            changes = len(run.events)
            run = self.amend_criterion(run_id, criterion_id, statement[:1000], "changed by the person in the plan", run.created_by)
            if len(run.events) > changes:
                run.append_message(Message.create("agent", f"{criterion_id} now reads: {run.events[-1].data['statement']}\n\nThis replaces what the plan above "
                                                           "says about it, and the module is built and tested against it.", agent_id=MANAGER))
                run = self.orchestrator.store.save(run)
            return run
        finally:
            self.release(run_id)

    def decisions(self, run: RunRecord) -> list[str]:
        """What the person decided on the way, for every later step and for the build."""
        return ([f"You were asked: {asked} The person answered: {message.content}" for asked, message in _answered(run)]
                + [f"Settled in the team, {line}" for line in colleagues.agreed(run)]
                + [f"The person changed {e.data['criterion_id']} from \"{e.data['before']}\" to \"{e.data['statement']}\". An older number elsewhere in the plan no longer counts."
                   for e in run.events if e.type == "criterion.changed" and not self._is_agent(e.data.get("by"))])

    # -- execution ---------------------------------------------------------

    def _execute(self, run_id: str, start: int) -> None:
        agent_id = MANAGER
        try:
            for index in range(start, len(STEPS)):
                agent_id = STEPS[index].agent_id
                if self._run_healing(run_id, index, STEPS[index]):
                    return
            run = self.orchestrator.store.get(run_id)
            run.status = RunStatus.READY_FOR_REVIEW
            run.append_event("workflow.completed", {"outcome": "plan_ready", "built": False, "artifacts": sorted(self.artifacts(run))})
            self.orchestrator.store.save(run)
        except StoppedByUser:
            self.stopped(run_id)
        except Exception as error:
            run = self.orchestrator.store.get(run_id)
            run.status = RunStatus.FAILED
            run.append_event("agent.failed", {"agent_id": agent_id, "error": str(error)[:400]})
            self.orchestrator.store.save(run)
        finally:
            self.release(run_id)

    def _run_healing(self, run_id: str, index: int, step: Step) -> bool:
        """Run a step; when its answer is rejected even after its repair, or the call fails in a way a new try can get past,
        run it once more on its own with a fresh conversation that says what went wrong. The developer never has to retry.
        When the last try fails too, the best answer so far is used if it can be, with what is open said in the plan."""
        best = None
        for turn in range(healing.AUTO_RETRIES + 1):
            try:
                return self._run_step(run_id, index, step)
            except Exception as error:
                found = getattr(error, "usable", None)
                if found and (best is None or len(found[1]) <= len(best[1])):
                    best = found
                if turn == healing.AUTO_RETRIES or not healing.retryable(error):
                    if best is None:
                        raise
                    return self._finish_step(run_id, index, step, best[0], notes=best[1])
                self._emit(run_id, "workflow.retried", {"step": index, "agent_id": step.agent_id, "auto": True,
                                                        "error": str(error)[:400], **({"note": healing.note(error)} if healing.note(error) else {})})
                healing.pause(error, turn)
        return False

    def _run_step(self, run_id: str, index: int, step: Step) -> bool:
        """Run one step. Returns True when the run paused to ask the user."""
        store = self.orchestrator.store
        run = store.get(run_id)
        resumed = any(e.type == "question.answered" and e.data.get("step") == index for e in run.events)
        delegated = step.agent_id != MANAGER
        known = self.artifacts(run)
        tags = tuple(known.get("task_spec", {}).get("tags", ()))
        agent = self.orchestrator.agents.get(step.agent_id)
        agreed = setup.confirmed(run)
        composed = self.skills.compose(agent, tags, step.only_skills)

        if run.stage != step.stage:
            run.transition(step.stage, f"{step.agent_id} assigned")
        first = run.events[-1].sequence if run.events else 0
        if delegated and not resumed:
            run.append_event("handoff.requested", {"from": MANAGER, "to": step.agent_id, "task": step.task})
        run.append_event("agent.started", {
            "agent_id": step.agent_id, "step": index, "skills": list(composed.skills),
            "references": list(composed.references), "prompt_tokens_est": composed.tokens_est,
        })
        store.save(run)

        system_prompt = f"{composed.text}\n\n{REPLY_FORMAT}"
        if step.artifact:
            system_prompt += f"\nThe `artifact` is a {step.artifact} with these fields (`?` = optional):\n{self.schemas.describe(step.artifact, () if agreed else ('feature_criteria',))}\n"
        existing = self._existing(run)
        teamwork = index > 0  # the first step has nobody's part to ask about
        if teamwork:
            system_prompt += f"\n{colleagues.ASK_NOTE}\n"
        self._note_version(run_id)
        prefix = module_environment_note(run.module_path) if agent.id in ("researcher", "builder") else ""
        if existing is None and run.module_path and agent.id == "builder":
            prefix += (f"New module. Name the Bokeh entry file {entry_stem(Path(run.module_path).name)}.py. Every path is relative "
                       f"to the module folder: write `engine/model.py`, never `{Path(run.module_path).name}/engine/model.py`.\n\n")
        if existing is None and run.module_path:
            prefix += provided_files_note(Path(run.module_path), provided_files(run))
        if agent.id == "researcher" and run.module_path:
            prefix += repeated_rows_note(Path(run.module_path))
        prefix += retry_note(run, index)
        messages = [{"role": "user", "content": prefix + self._feature_note(run, existing) + self._context(run, step, resumed, known, self.decisions(run))}]
        usage: dict = {}
        started = time.monotonic()
        attempts = 0
        foreign = None  # an answer whose only fault was its language: better than none, should the second one be worse
        asked_sizes, before_asking = any(e.type == "magnitudes.asked" for e in run.events), None  # the Tester is asked once which size each plot must have
        while True:
            attempts += 1
            request = ModelRequest(run_id, agent.id, system_prompt, tuple(messages), metadata={"json": True, "tier": agent.tier, "key": step.artifact, "project_id": run.project_id,
                                                                                                         **({"guided": True} if agreed else {}), **({"think": True} if step.artifact == "project_plan" else {})})
            try:
                response = self.providers[self._provider_id(run)].generate(request)
            except Exception:
                if before_asking is None and foreign is None:
                    raise
                reply = before_asking or foreign  # the extra question never costs the plan
                break
            _add_usage(usage, response.usage)
            reply = parse_agent_reply(response)
            if before_asking is not None:
                merged = checks.merge_magnitudes(before_asking["artifact"], reply["artifact"])
                reply = {**before_asking, "artifact": before_asking["artifact"] if self._validate(step, merged, known, existing) else merged}
                break
            asks = colleagues.wanted(reply, agent.id) if teamwork else None
            exchanges = colleagues.asked_so_far(store.get(run_id), agent.id, index)
            if asks and exchanges < colleagues.limit(agent.id) and colleagues.asked_so_far(store.get(run_id)) < colleagues.PER_RUN:
                exchanges, attempts = exchanges + 1, attempts - 1
                answer = colleagues.ask(self, run_id, agent.id, *asks, step=index)
                known = self.artifacts(store.get(run_id))
                messages += [{"role": "assistant", "content": response.text},
                             {"role": "user", "content": f"The {asks[0].replace('_', ' ')} answers:\n{answer}\n\nGo on with your part and return the JSON object with your `artifact`."
                                                         + (" That was the last question for this step." if exchanges == colleagues.limit(agent.id) else "")}]
                continue
            question = reply["question"] if step.may_ask and not resumed else None
            if question or not step.artifact:
                break
            if step.artifact == "project_plan":
                checks.tidy_short(reply["artifact"])
            if step.artifact == "design_spec":
                checks.strip_folder_prefix(reply["artifact"], Path(run.module_path).name if run.module_path else None)
                if isinstance(reply["artifact"], dict) and isinstance(reply["artifact"].get("files"), list):
                    # A folder placeholder (data/.gitkeep) is noise: drop it rather than reject the design.
                    reply["artifact"]["files"] = [f for f in reply["artifact"]["files"]
                                                  if not (isinstance(f, dict) and checks.hidden_placeholder(str(f.get("path", ""))))]
            tidied = self.schemas.settle(step.artifact, reply["artifact"]) + checks.tidy_names(step.artifact, reply["artifact"])
            if tidied:
                self._emit(run_id, "artifact.tidied", {"agent_id": agent.id, "name": step.artifact, "changes": tidied[:12]})
            chosen = agreed if step.artifact == "task_spec" and isinstance(reply["artifact"], dict) else None
            if chosen:
                setup.link_features(chosen, reply["artifact"])
            if step.artifact == "design_spec":
                same = checks.match_part_names(reply["artifact"], known.get("ui_spec"), existing)
                if same:
                    self._emit(run_id, "artifact.tidied", {"agent_id": agent.id, "name": step.artifact, "changes": same})
            errors = self._validate(step, reply["artifact"], known, existing)
            if chosen and attempts == 1:
                errors += setup.feature_gaps(chosen, reply["artifact"])
            elif chosen and not errors:  # asked once already: a feature the user chose gets its criterion from code
                added = setup.add_criteria(chosen, reply["artifact"])
                if added:
                    self._emit(run_id, "artifact.tidied", {"agent_id": agent.id, "name": step.artifact, "changes": [f"added {a}" for a in added]})
            abroad = checks.plan_language(reply["artifact"]) if attempts == 1 else []  # sent back once; a plan is never refused for its language
            if abroad:
                foreign, errors = None if errors else reply, errors + abroad
            if step.artifact == "design_spec" and errors:
                added = checks.add_missing_files(reply["artifact"], errors)
                if added:
                    self._emit(run_id, "artifact.tidied", {"agent_id": agent.id, "name": step.artifact, "changes": [f"added the file {path}" for path in added[:12]]})
                    errors = self._validate(step, reply["artifact"], known, existing)
            sizes = ""
            if step.artifact == "test_plan" and not asked_sizes and isinstance(reply["artifact"], dict) and (not errors or attempts < 2):
                try:
                    missing = [plot for plot, why in checks.unchecked_magnitudes(known.get("ui_spec"), reply["artifact"]) if not why]
                except (KeyError, TypeError, AttributeError):  # a plan its own errors already send back
                    missing = []
                if missing:
                    asked_sizes = True
                    self._emit(run_id, "magnitudes.asked", {"agent_id": agent.id, "plots": missing})
                    sizes = SIZES_NOTE + ", ".join(missing) + "."
            if not errors and not sizes:
                break
            if not errors:
                before_asking = reply
                messages += [{"role": "assistant", "content": response.text},
                             {"role": "user", "content": f"The plan is accepted. {sizes} Return the same JSON object with an `artifact` holding ONLY "
                                                         "`magnitudes` for these plots and `cases` with any new case they need."}]
                continue
            self._emit(run_id, "artifact.rejected", {"agent_id": agent.id, "name": step.artifact, "attempt": attempts, "errors": errors[:8],
                                                     "path": self._keep_rejected(run_id, step.artifact, attempts, reply["artifact"] if reply["artifact"] is not None else {"unread_reply": response.text})})
            if attempts >= 2 and foreign:
                reply = foreign
                break
            if attempts >= 2:
                # The calls were paid for even though the step failed: record them so usage reports match the spend.
                self._emit(run_id, "agent.billed", {"agent_id": agent.id, "step": index, "usage": usage, "outcome": "rejected"})
                raise ArtifactRejected(f"{step.artifact} rejected after repair: {'; '.join(errors[:3])}", self._usable(run, step, reply, known, existing, chosen))
            messages += [
                {"role": "assistant", "content": response.text},
                {"role": "user", "content": "The artifact failed these checks. Return the full corrected JSON object.\n- " + "\n- ".join(errors[:8] + ([sizes] if sizes else []))},
            ]
        if step.artifact == "project_plan" and not question:  # what the review changed reaches the criteria and those who wrote their part before
            self._own_criteria(run_id, known["task_spec"], reply.get("changed_criteria"))
            colleagues.follow(self, run_id, first)
        abroad = step.artifact and not question and checks.plan_language(reply["artifact"])
        return self._finish_step(run_id, index, step, reply, question, [f"The {step.artifact.replace('_', ' ')} is not written in English."] if abroad else [], usage=usage, attempts=attempts, latency_ms=int((time.monotonic() - started) * 1000))

    def _finish_step(self, run_id: str, index: int, step: Step, reply: dict, question: str | None = None, notes: list[str] = (), **cost) -> bool:
        """Record a step's answer: its message, and its artifact or the question it asks. Returns True when the run pauses.
        `notes`: what is still open in an artifact that was accepted although it failed a check."""
        store, agent = self.orchestrator.store, self.orchestrator.agents.get(step.agent_id)
        run = store.get(run_id)
        known = self.artifacts(run)
        if step.artifact == "ui_spec" and not question:
            notes = [*notes, *checks.ui_remarks(reply["artifact"], self._existing(run))]
        if step.artifact == "task_spec" and isinstance(reply["artifact"], dict) and not question:
            setup.mark_sources(reply["artifact"], setup.persons_words(run))
        if not question and "task_spec" in known:
            self._apply_answer(run, index, known["task_spec"], reply.get("changed_criteria"))
            run = store.get(run_id)
            known = self.artifacts(run)
        if step.artifact == "test_plan" and isinstance(reply["artifact"], dict):
            reply["artifact"].setdefault("magnitudes", [])
            if run.kind == "feature" and run.module_path:
                moved = checks.renumber_cases(reply["artifact"], test_edits.module_tests(Path(run.module_path)))
                if moved:
                    run.append_event("artifact.tidied", {"agent_id": agent.id, "name": step.artifact,
                                                         "changes": [f"{old} is {new}: the module has a test of that name" for old, new in list(moved.items())[:12]]})
        text = reply["message"] + (f"\n\n{question}" if question else "")
        if step.artifact == "project_plan":
            text += "\n\n" + checks.render_plan(known["task_spec"], reply["artifact"], checks.magnitude_lines(known.get("ui_spec"), known["test_plan"]),
                                               [note for e in run.events if e.type == "artifact.accepted_with_notes" for note in e.data["notes"]] + list(notes))
        run.append_message(Message.create("agent", text, agent_id=agent.id))
        run.append_event("agent.completed", {"agent_id": agent.id, "step": index, "artifact": step.artifact,
                                             **{"latency_ms": 0, "usage": {}, "attempts": 0, **cost}})  # calls of a rejected answer are already billed
        if question:
            run.append_event("question.asked", {"agent_id": agent.id, "step": index, "question": question})
            run.status = RunStatus.AWAITING_USER
            run.append_event("workflow.paused", {"step": index, "agent_id": agent.id})
            store.save(run)
            return True
        if step.artifact:
            path = Path(run.workspace_path) / "artifacts" / f"{step.artifact}.json"
            path.write_text(json.dumps(reply["artifact"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            run.append_event("artifact.accepted", {"agent_id": agent.id, "name": step.artifact, "step": index,
                                                   "path": f"artifacts/{step.artifact}.json", "summary": reply["summary"], "artifact": reply["artifact"]})
        if notes:
            run.append_event("artifact.accepted_with_notes", {"agent_id": agent.id, "name": step.artifact, "step": index, "notes": list(notes)})
        if step.artifact == "project_plan":
            run.append_event("plan.ready", {"plan": reply["artifact"], "built": False})
        if step.agent_id != MANAGER:
            run.append_event("handoff.returned", {"from": agent.id, "to": MANAGER, "summary": reply["summary"]})
        store.save(run)
        return False

    # -- helpers -----------------------------------------------------------

    def _usable(self, run: RunRecord, step: Step, reply: dict, known: dict, existing: set[str] | None, agreed: dict | None) -> tuple[dict, list[str]] | None:
        """A rejected answer made usable by code, with what stays open in plain words; None when something essential is missing."""
        try:
            found = usable.settle(step.artifact, reply["artifact"], self.schemas.schema(step.artifact), known, existing, run.goal,
                                  f"{entry_stem(Path(run.module_path).name if run.module_path else 'Module')}.py")
            if found is None:
                return None
            artifact, notes = found
            if step.artifact == "task_spec" and agreed:
                setup.link_features(agreed, artifact)
                setup.add_criteria(agreed, artifact)
            notes += [usable.remark(error) for error in self._consistency(step, artifact, known, existing)]
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):  # too far off to use: another try, or the hint card
            return None
        return {**reply, "artifact": artifact, "message": reply["message"][:2000] or f"Here is {step.artifact}."}, notes

    def _own_criteria(self, run_id: str, task: dict, changes) -> None:
        """Criteria the Project Manager corrects after a colleague showed that they are wrong. A number the user gave stays."""
        run = self.orchestrator.store.get(run_id)
        criteria = {c["id"]: c for c in task["acceptance_criteria"]}
        for change in changes if isinstance(changes, list) else []:
            if not isinstance(change, dict) or change.get("criterion_id") not in criteria or not str(change.get("statement") or "").strip():
                continue
            before = criteria[change["criterion_id"]]
            if change["statement"].strip() != before["statement"] and checks.binding_numbers(before) <= checks.statement_numbers(change["statement"]):
                self.amend_criterion(run.id, before["id"], change["statement"].strip(), str(change.get("why") or "agreed in the team"), MANAGER, quote=before.get("quote"))

    def _apply_answer(self, run: RunRecord, index: int, task: dict, changes) -> None:
        """Write what the person's answer changed into the criteria. The agent that asked says what it is; code checks that the
        answer was about it, so a number the person gave is never moved on the side."""
        answered = _answered(run)
        if not isinstance(changes, list) or not answered or not any(e.type == "question.answered" and e.data.get("step") == index for e in run.events):
            return
        asked, answer = answered[-1]
        talked = f"{asked} {answer.content}"
        criteria = {c["id"]: c for c in task["acceptance_criteria"]}
        for change in changes:
            if not isinstance(change, dict) or change.get("criterion_id") not in criteria or not isinstance(change.get("statement"), str) or not change["statement"].strip():
                continue
            before = criteria[change["criterion_id"]]
            old, new, said = checks.binding_numbers(before), checks.statement_numbers(change["statement"]), checks.said_numbers(talked)
            if old - new and not (new <= old | said and (before["id"] in talked or old - new <= said)):
                continue
            # Only what was new in the question was agreed to: an estimate it repeats ("within 1e-6") stays an estimate.
            fresh = new - checks.statement_numbers(before["statement"])
            agreed = [s for s in re.split(r"(?<=[.!?;])\s+|\n", asked) if checks.said_numbers(s) & fresh]
            self.amend_criterion(run.id, before["id"], change["statement"], str(change.get("why") or f"answered: {answer.content[:200]}"),
                                 run.created_by, quote=" ... ".join(filter(None, [before.get("quote"), *agreed, answer.content])))

    def _keep_rejected(self, run_id: str, name: str, attempt: int, artifact) -> str:
        """Keep a rejected artifact in the run's records, so a recurring rejection can be read and turned into a skill rule."""
        relative = f"artifacts/rejected/{name}-{attempt}.json"
        path = Path(self.orchestrator.store.get(run_id).workspace_path) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return relative

    @staticmethod
    def _existing(run: RunRecord) -> set[str] | None:
        """The files of the module a feature extends; None for a new module."""
        return {f["path"] for f in module_files(Path(run.module_path))} if run.kind == "feature" and run.module_path else None

    def _emit(self, run_id: str, event_type: str, data: dict) -> None:
        run = self.orchestrator.store.get(run_id)
        run.append_event(event_type, data)
        self.orchestrator.store.save(run)

    def _validate(self, step: Step, artifact, known: dict[str, dict], existing: set[str] | None = None) -> list[str]:
        if not isinstance(artifact, dict):
            return [f"artifact: a {step.artifact} object is required (your reply was not one JSON object with an `artifact` field; "
                    "reply with the JSON object only, no text around it)"]
        errors = self.schemas.validate(step.artifact, artifact)
        return errors or self._consistency(step, artifact, known, existing)

    @staticmethod
    def _consistency(step: Step, artifact: dict, known: dict[str, dict], existing: set[str] | None) -> list[str]:
        task, brief = known.get("task_spec"), known.get("research_brief")
        if step.artifact == "research_brief":
            return checks.check_research(task, artifact)
        if step.artifact == "ui_spec":
            return checks.check_ui(task, brief, artifact, existing)
        if step.artifact == "design_spec":
            return checks.check_design(task, brief, artifact, existing, known.get("ui_spec"))
        if step.artifact == "test_plan":
            return checks.check_test_plan(task, brief, artifact)
        if step.artifact == "project_plan":
            return checks.check_plan(task, brief, artifact)
        return []

    def _feature_note(self, run: RunRecord, existing: set[str] | None) -> str:
        """Tells every planning agent that this run extends a working module instead of starting one."""
        if existing is None:
            return ""
        earlier = [r.goal for r in self.orchestrator.store.list()
                   if r.project_id == run.project_id and r.id != run.id and any(e.type == "build.completed" for e in r.events)]
        listing = file_index(Path(run.module_path), limit=80)
        earlier_goals = "\n".join(f"- {goal[:160]}" for goal in reversed(earlier)) or "- (none: an existing module opened in the platform)"
        return ("This run adds a NEW FEATURE to an existing, working module. Scope, research and design only the addition: reuse "
                "the existing code and its conventions, do not redesign or rebuild what exists, and list in the design only files "
                "you add or change. What a tab has now (controls, buttons, plots) stays with its name unless the request says "
                f"otherwise: name what stays next to what you add.\nExisting module files:\n{listing}\nWhat was built before:\n{earlier_goals}\n{self._team_notes(run)}\n")

    def _team_notes(self, run: RunRecord) -> str:
        """What teammates' builds left in a linked module about why it is as it is (their run records are on their computers)."""
        return history.latest_notes(Path(run.module_path)) if self.orchestrator.is_external(self.orchestrator.projects.get(run.project_id)) else ""

    def _note_version(self, run_id: str) -> None:
        """What a linked module looked like when its planning began, so approval can say that it changed since (a pull)."""
        run, projects = self.orchestrator.store.get(run_id), self.orchestrator.projects
        if not run.project_id or not self.orchestrator.is_external(projects.get(run.project_id)) or any(e.type == "module.version" for e in run.events):
            return
        head, module = gitinfo.head(Path(run.module_path)), Path(run.module_path)
        if head:
            files = {f["path"]: (fingerprint(module / f["path"]) or "")[:16] for f in module_files(module)}
            (Path(run.workspace_path) / "artifacts" / PLANNED_FROM).write_text(json.dumps({"head": head, "files": files}), encoding="utf-8")
            self._emit(run_id, "module.version", {"head": head})

    def _provider_id(self, run: RunRecord) -> str:
        created = next((e for e in run.events if e.type == "run.created"), None)
        return (created.data.get("provider") if created else None) or self.default_provider

    @staticmethod
    def _pending_pause(run: RunRecord) -> dict | None:
        if run.status != RunStatus.AWAITING_USER:
            return None
        paused = [e for e in run.events if e.type == "workflow.paused"]
        return paused[-1].data if paused else None

    @staticmethod
    def _context(run: RunRecord, step: Step, resumed: bool, known: dict[str, dict], decisions: list[str] = ()) -> str:
        answers = {message.id for _, message in _answered(run)}  # an answer without its question says nothing: `decisions` has both
        users = [m.content for m in run.messages if m.role == "user" and m.id not in answers]
        parts = [f"Goal: {run.goal}", "User messages:\n" + "\n".join(f"- {text}" for text in users)]
        agreed = setup.confirmed(run)
        if agreed:
            parts.append(setup.compact(agreed))
        if decisions:
            parts.append("Decided with the person. Where an artifact below says otherwise, this counts:\n" + "\n".join(f"- {d}" for d in decisions))
        for name in step.needs:
            artifact = condense(name, known[name]) if step.digest else known[name]
            parts.append(f"{name} (accepted):\n{json.dumps(artifact, separators=(',', ':'))}")
        parts.append(f"Your task: {step.task}" + (f" {setup.MAP_FEATURES}" if agreed and step.artifact == "task_spec" else ""))
        if step.may_ask and agreed and not resumed:
            parts.append(setup.ASK_ONLY_CONFLICTS)
        elif step.may_ask:
            parts.append("The user has answered your question; do not ask another. Set question to null and return the artifact." + (f" {CHANGED_CRITERIA}" if "task_spec" in known else "") if resumed
                         else f"Ask the user exactly one question (and set artifact to null) only if {step.ask_about or 'one decision would materially change the data source, required output or an acceptance criterion'}. Give the reason and your recommended answer in the question. Otherwise set question to null and return the artifact.")
        else:
            parts.append("Set question to null.")
        parts.append("Reply in English with the JSON object described in your instructions.")
        return "\n\n".join(parts)
