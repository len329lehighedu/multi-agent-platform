"""Build and revision phases that follow an approved plan.

The Builder answers a build, a feature or a change with whole files as a schema-validated
`file_set`; the orchestrator writes them into the module, runs the module's own tests as a
subprocess (deterministic, no model tokens; see check_results) and lets the Builder repair with
tools on a copy (see workbench). The Tester rules on changed tests and reports evidence per planned
case. Whatever opens is handed over, with what is not right yet listed (see delivery); a feature or
change after which nothing opens is put back, and its attempt kept.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import shutil
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from threading import Condition, Thread
from uuid import uuid4

from . import artifacts as checks
from . import brief
from . import delivery
from . import colleagues
from . import design_kit
from . import drawn
from . import gitinfo
from . import healing
from . import history
from . import layout
from . import limits
from . import loose_ends, static_pass
from . import reports
from . import shared_files
from . import test_edits
from . import usable
from . import visual
from .activity import PLATFORM
from .artifacts import case_test_name
from .check_results import (_counts, _tail, _timeout_report, another_tab, app_faults, drawn_numbers, failing_names, failing_set, failure_digest, opens, other_seeds, rerun_alone, run_checks, same_fault, works,  # noqa: F401
                            slow_stack, slow_tests, test_results, TESTS_READ)
from .domain import Message, Refused, RunEvent, RunRecord, RunStage, RunStatus
from .environment import LIBRARY_PATH, UTF8_ENV, UTF8_TEXT, module_env, module_environment_note
from .providers.base import ModelRequest, ModelResponse, ProviderError, _fix_escapes
from .reports import shortened
from .shared_files import ModuleChanged
from .visual import layout_problems, layout_questions, raw_formulas
from .workbench import TOOLS, Workbench, copied
from .workspaces import (Baseline, Snapshot, file_index, fingerprint, importers, module_files, provided_files, provided_files_note,
                         related_files)
from .workflow import MANAGER, PLANNED_FROM, ArtifactRejected, PlanningWorkflow, StoppedByUser, _add_usage, condense, parse_agent_reply

MAX_REPAIRS = 2
UNREADABLE_ANSWER = "The Builder's answer was not valid JSON"  # healing.retryable knows the words
UNREADABLE = "Python cannot read this file"  # as artifacts.check_file_set says it

BUILD_FORMAT = """
Build mode: you write real files. Reply with one JSON object and nothing else:
{"message": "at most 80 words: what you wrote or changed. Never claim it works; the orchestrator runs the tests and reports results", "question": null, "handoff_summary": "at most 40 words", "artifact": <file_set described below>}
Every file is complete (never a diff or a fragment). Paths are relative to the module root.
`unfinished`: one line for each thing this answer still needs in a file you did not write, without which what was asked does not work
(a key no other file stores yet, a setting the engine does not read), with that file's path. Say it here, not only in `notes`: you are
then given those files to finish it. [] when nothing is missing.
"""
WORK_FORMAT = """
Repair mode: the module's checks fail and you fix it with tools, on a private copy. Read the failure and the line it names. When the cause is
not plain, measure it (run_python) before you change anything. Change as few lines as possible. Run the failing tests, then all of them, then
call finish. This conversation is your memory: do not try again what did not help. Write nothing between tool calls.
You are not alone: when two attempts did not help, or the test, the plan and the user's request pull in different directions, use ask_colleague.
When a test fails, first decide which of the two is wrong:
- the code does not do what the plan and the user ask for: fix the code;
- the test expects something else than the plan, the criterion or the user's request (a slip in its own formula or helper, or behaviour that this
  or an earlier change replaced): correct the test so that it checks what is right now.
A test keeps the seed, threshold, sample size and inputs its criterion states, and still fails when the science is wrong. The Tester reads
every change to a test when you call finish. Leave the platform's own files alone (flask_app.py, module_tabs.py, base.html); in module_theme.py you may
add or change values when the task needs it, but keep every name it has.
"""
PROPOSAL_FORMAT = """
Criterion check: tests tied to an acceptance criterion still fail after a repair. Decide honestly, from the real output, whether the
code is wrong (verdict "code_bug") or the code is right and the threshold cannot be reached for this data and method (verdict
"threshold"). Choose "threshold" only with a scientific reason, never to make a test pass. Reply with one JSON object and nothing else:
{"message": "at most 60 words", "question": null, "handoff_summary": "at most 30 words", "artifact": <criterion proposal described below>}
`measured` must be the value exactly as it appears in the test output. `current` is the threshold now; `proposed` a reachable one with margin.
"""
JUDGE_FORMAT = """
You review changes to failing tests in a science teaching module. The Builder, who must make these tests pass, edited them. Decide
for each test whether the change is fair, from the mathematics and the real output, not from the Builder's explanation.
Fair: the old number was wrong for the case tested and the new one follows from theory you can state; or the test still checks the
same claim, at least as strictly, another way; or the same repair changes the module's own default (see "Changes to the module") and
the test follows it, so what a student sees by default now meets the same limit; or the test could not run and only its way to
the result is corrected (the signature the code has, the action it checks performed first, a widget found another way) while it
asserts the same claim as strictly.
Not fair: a test removed while what it tests is still in the module, or skipped, expected to fail, left before its assertions, or with its failure caught; a wider tolerance, a longer or shorter run, a smaller step, another seed, input or sample size, or a dropped assertion that
makes the check easier while the module itself still behaves as before; a test "at the defaults" that no longer uses the module's defaults.
After a time-out, fewer iterations or a coarser grid is fair only when no criterion states that size and the limit stays as strict.
A measured value just outside the old limit is no reason by itself. When unsure, it is not fair.
An expected value that is plainly wrong (an index, a count, an arithmetic slip in the test) is corrected fairly when you get the new
value yourself from the definition, even if the module returned it too.
What the user asked for comes first: when their request, or what they add, names the behaviour a test pins (another unit, default, name,
a control that goes away), a test that follows it is fair, with the new value derived from the request; and when the request takes a part
out of the module, the tests of that part go with it, which is fair. A request that does not name it
("make it faster") excuses nothing.
Where a number comes from matters. One the user gave (it stands in the words quoted behind a criterion) stays. Every other number, in
a criterion, the test plan or the test itself, is an estimate made before anything ran, and it can be impossible: two things that
differ by definition (ridge with a small penalty and least squares) do not agree to 1e-6. Then work out what a correct implementation
gives here; when it misses the old limit too, a new limit of that order is fair. The same holds for a direction, an index or an order
that was guessed.
When the old expectation does not hold and the new one is right and checks the same claim, the change is fair: that the module returns it too is no objection.
Reply with one JSON object and nothing else:
{"message": "at most 40 words", "question": null, "handoff_summary": "at most 20 words", "artifact": {
  "verdicts": [{"tests": ["names"] (one entry for all tests with the same ruling for the same reason; every changed test is in one entry), "correct_value": "what is right here, worked out by you from the definition or from what the user asked for",
    "old_expectation_holds": true | false, "new_expectation_right": true | false,
    "same_claim_checked": true | false (at least as strictly as before),
    "reason": "one or two sentences with the theory or the number that decides it", "fair": true | false}],
  "advice": "when something is not fair: what to change in the module (estimator, default, algorithm) so the original test passes, or
   that the original limit cannot be met and why (at most 60 words)",
  "criteria": [] or [{"criterion_id": "AC2", "statement": "the whole statement with the right number"}] only when you ruled a change
   fair because a criterion's own number, one the user did not give, was wrong}}
"""
LIMIT_FORMAT = """
Tests of a science teaching module that was just written fail, each close to a limit that was guessed before anything ran; the user did not give it.
Before anybody changes the module or the test, decide which of the two is wrong. Work out from the mathematics, the method, the grid, the sample
size and the code what a correct implementation reaches here.
"holds": true when a correct implementation meets the limit: the module is wrong then, and `reason` names the function and what is wrong in it.
"holds": false only when you can say why a correct implementation with this method and these settings does not meet it; `right_limit` is then the
strictest limit that it meets with a small margin. That the module measures a value is no reason by itself. When unsure, "holds" is true.
Reply with one JSON object and nothing else:
{"message": "at most 30 words", "question": null, "handoff_summary": "at most 20 words", "artifact": {
  "verdicts": [{"test": "name", "holds": true | false, "right_limit": number or null, "reason": "one or two sentences with the theory or the number that decides it"}],
  "criteria": [] or [{"criterion_id": "AC2", "statement": "the whole statement with the right number"}] only when a criterion states a limit that does not hold}}
"""
DRAWN_FORMAT = """
A fix for the look of a page in a science teaching module changed how something it plots is computed, or the numbers it draws with the default
settings. Every test already passed before the fix, and the tests may not look at the plot itself, so you decide whether the change may stand.
Judge the code: compare BEFORE with AFTER as mathematics. The problem list says what was asked for, which is not always what was done.
Allowed: the same quantity written another way or drawn at other points; another default setting, when a problem asks for it; a quantity that was missing, empty or raised an error and is now drawn; realistic example
data in place of an exact or constant one; another choice where no criterion says which.
Not allowed: another formula, estimator, line or data than an acceptance criterion states or than the plot's label says it is; a value
clipped, rescaled or invented so that it looks better.
Reply with one JSON object and nothing else:
{"message": "at most 30 words", "question": null, "handoff_summary": "at most 20 words", "artifact": {
  "allowed": true | false, "reason": "one or two sentences naming the plotted quantity and the criterion that decides it"}}
"""
DIAGNOSE_FORMAT = """
Diagnosis: the module's tests still fail after the repair rounds. Find the real cause from the output and the code, the way a senior
developer would before trying again. Reply with one JSON object and nothing else:
{"message": "at most 40 words", "question": null, "handoff_summary": "at most 20 words", "artifact": {
  "open": [{"test": "name of a failing test", "says": "one plain sentence for someone who does not program: what in the module is not as it should be yet"}],
  "cause": "one or two plain sentences a scientist who does not program can follow: what goes wrong, and where",
  "at_fault": "code" | "test" | "design" | "request",
  "fix": "the concrete change: which file and function, and what it must do instead (at most 80 words)",
  "files": ["paths to change"],
  "ways": [{"title": "at most 6 words: what the person gets", "means": "one plain sentence: what the learner will then see, and what is lost or uncertain", "do": "what the agents have to do, as an instruction", "asks_for_less": true | false}]}}
ways: what the person can choose between if this cannot be mended; they do not program. Two or three that really differ, the one you advise first: to mend it (only when
you know how, `asks_for_less` false); to show the same idea in a simpler or other way; to leave that part out and say so on the page (`asks_for_less` true for these).
[] when at_fault is "test": there is nothing for the person to decide.
at_fault: "code" when the module's code does not do what the design says; "test" when a test contradicts the design or never performs
the action it checks; "design" when the plan itself cannot work as written, including a test that expects what the mathematics rules
out (a minimum of a quantity that never rises by construction, equality of two things that differ by definition): say what would show
the intended effect; "request" when what was asked cannot be done with this data or method (say what can). Never propose weakening
a scientific check.
"""
UNNAMED_WAIT = 900  # seconds after which an active run that names no server (saved by an earlier version) counts as stopped
RELEASE_WAIT = 3.0  # seconds a request waits for a run of the same project that is finishing
FULL_AGAIN_MS = 20_000  # a suite this quick runs whole after every repair, so what a repair breaks is seen at once
SECOND_OPINIONS = 2  # strong-model readings of a criterion per run; after that the developer is asked
SALVAGE_LIMIT = 5  # calls one file set may take while a cut-off answer keeps adding complete files
GAP_LIMIT = 15  # planned test cases the Builder is asked to cover after QA, at most
FILE_GONE = "its file is deleted"
JUDGED_CHARS = 10_000  # of one changed test shown to the Tester
BROKEN_LOOK = ("Repair only what that error names and keep the rest of the fix. BokehJS refuses what Python lets through: the x and y of a Label, Span or "
               "Arrow are numbers (on an axis of names draw the text with a glyph from a data source), a colour column holds colours, and every "
               "column of one source has the same length.")
ALONE = 4  # things a look showed that are tried one at a time after the fix for all of them failed
VISUAL_ROUNDS = 2  # fixes of what the browser shows before the build reports what is still wrong
AUTO_CONTINUES_MAX = 6  # ... more while each round changes what fails
REPAIR_USD = 0.75  # spent on repairs since the last request or click; what is still open then is handed over as it is
REFUSALS = 2  # times one repair conversation is told that a changed test is not accepted
AUTO_CONTINUES = 2  # times the Builder diagnoses a failing attempt and repairs again on its own before a run fails
QA_FORMAT = """
Verification mode: you cannot run anything yourself. The orchestrator already ran the module's automated tests; their real output is in your context. Reply with one JSON object and nothing else:
{"message": "at most 80 words", "question": null, "handoff_summary": "at most 40 words", "artifact": <qa_report described below>}
Report one result per test_plan case. Mark a case passed only when the test output supports it; a case the automated tests do not exercise (browser, oracle) is not_run with the reason as evidence. Never invent evidence.
"""


GONE_FORMAT = """
A module was changed for a user, and some controls it had before are gone. Decide for each one whether the user wanted it gone: the request (in any
language) or what was agreed for it asks to remove, replace or simplify it, or it belonged only to a part they asked to remove (a menu about the air
resistance they wanted out). A control the request has nothing to do with was lost by accident: not wanted gone. When unsure, not wanted gone.
Reply with one JSON object and nothing else:
{"message": "one short sentence", "question": null, "handoff_summary": "one short sentence", "artifact": {"wanted_gone": [the numbers of the controls the user wanted gone]}}
"""


ACCEPT_FORMAT = """
You are the Project Manager and you accept or refuse work. A user asked for a change; the Builder says it is done. Do not take anybody's word: the module's code (a
diff, or all of it when it is new) is the only evidence. Split the request into the separate things it asks for (each control, picture, behaviour, fix). For each, look there
for the code that does it, in every place the user named. It is delivered only when that code is there and is connected (a slider with a callback that
redraws, a button that starts something). Missing means: not in the code, only in a comment or a text, or done in one of two places asked for. Judge what was
asked, not how you would have done it; a thing the module had already is delivered. Name everything that is missing now: a gap you see only the next
time costs another round. The tests and their data are the Tester's: you get their result, not their files, and a test, a fixture or a limit in a test is never what is missing.
The module loads and those tests ran on it, so an import or a name that a diff does not show is there: name what you see is absent, never what you would like confirmed.
Reply with one JSON object and nothing else:
{"message": "one short sentence", "question": null, "handoff_summary": "one short sentence", "artifact": {"missing": ["one line for each thing that is missing: what, and in which file it belongs; [] when all is delivered"]}}
"""
REVIEW_FORMAT = """
Visual review: you see screenshots of the module just built, as a learner sees it, and the ui_spec it implements. Report only
problems a learner would notice: the app or a plot missing or empty, text overlapping or cut off, axes without labels or units,
a plot that does not answer its question, two series you cannot tell apart, measured data that is hard to see or drawn only as a
line, training and held-out points that look the same, a model line you cannot tell from the data, controls scattered over the page, a broken layout,
equations shown as raw $...$ or plain text, raw long floats in tables, an app that is not centered or leaves the page width
unused (plots pushed to one side), a time-series plot too narrow to follow the trajectory or whose x-axis stops before the data
ends. Each tab was captured after pressing its buttons with the
default settings (the caption says which): a plot that is still empty, or shows only a flat line where the lesson is that something
changes, means a default or a callback is wrong, and that is an issue (name the default to change). A tab whose caption names no button pressed may wait for another tab's result.
The browser draws a file input's button and placeholder text itself: never an issue. You judge the look, not the mathematics: the
acceptance criteria are settled, so never ask for another formula, estimator or reference line than they state, and leave the
starting values of parts the request did not ask for. Values around 1e-16 mean the example data is exact (points on a perfect
line, no noise): ask for realistic example data, not for another axis or formula. Use verdict "fix" only for such problems, at most 6 issues, most important first; each `fix` names the file to change.
Reply with one JSON object and nothing else:
{"message": "at most 60 words", "question": null, "handoff_summary": "at most 30 words", "artifact": <visual_review described below>}
"""


NATIVE_TEXT = re.compile(r"(file input|file picker|file upload|choose file|upload).{0,120}(language|locale|vietnamese|translat|english)"
                         r"|(language|locale|vietnamese).{0,120}(file input|file picker|file upload|upload)", re.I | re.S)


# Up to this much of the module's own source (about 25k tokens; the platform's kit files not counted), the
# Builder reads the whole module: picking files misses callers and helpers. Above it, it picks from a file map.
READ_ALL_LIMIT = 100_000
READ_PICK_LIMIT = 90_000
NOT_DONE = "(the change was not made)"
FINISHES = 3  # rounds in which the Builder adds what the Project Manager finds missing
LOOK = ("\nWhen the user asks for another look of the page (dark, other colours, larger text), put a <style> with the rules in "
        "`{% block head %}` of templates/index.html, which comes after the kit's stylesheet; the colours and text sizes of plots are in module_theme.py.")
DATA_FILES, SHOWN_OF_DATA = checks.WRITABLE_SUFFIXES - checks.ALLOWED_SUFFIXES, 1_500  # characters
CODE_FILES = {".py", ".html", ".css", ".js", ".sh"}
SHOWN_AS_TEXT = checks.WRITABLE_SUFFIXES | {".xml", ".yaml", ".yml", ".svg", ".tex", ".log", ".ipynb"}
# Written by the platform and identical in every module: never worth the Builder's reading.
UNREAD = checks.PLATFORM_FILES - {"module_theme.py", "module_tabs.py"}
# Live (2026-12-27): "enable ensemble on uploaded data" passed 70 tests and failed for every upload, because each test handed
# the engine its data directly and none uploaded a file, trained, and opened the other tab.
FLOW_TEST = ("When the change lets the user do something new, or something that was refused before, add a test under tests/ that does it "
             "the way the user does: build the tabs with one shared storage, start where the user starts (for an upload: give the file to the "
             "FileInput, press Fit on the training tab, then open the tab that was changed; `value` is read-only in Python, so the test sets "
             "`file_input._property_values[\"value\"] = base64_text`, and the tab needs no way in for tests), call the tabs' own actions, and assert on the "
             "result that is shown (a tab has several Divs: search the text of all of them, not the first). Do not call the engine directly or put data into the storage by hand in that test: that hides a missing "
             "connection between two tabs. A change of wording, colour or layout needs no test.")
PICK_FORMAT = """
File choice: the module is too large to read whole. From the file map, choose only the files you must read to do the task
(the files you will change, the ones they depend on, and the ones that make or store the data the change uses, such as the tab
where the user uploads or trains). Reply with one JSON object and nothing else:
{"message": "at most 30 words", "question": null, "handoff_summary": "at most 20 words", "artifact": {"paths": ["..."], "reason": "..."}}
"""


DECIDE = re.compile(r"\bcaveat\b|\bplease (?:decide|confirm)\b|\bdecide whether\b|\b(?:human|person|user|you) (?:has|have|needs?) to (?:choose|decide)\b|\byour (?:call|decision)\b", re.I)


class ModuleBuilder:
    _run_checks = staticmethod(run_checks)

    def __init__(self, workflow: PlanningWorkflow):
        self.w = workflow
        self.store = workflow.orchestrator.store
        self._guard = Condition()  # also signalled when a project is released
        self._writing: set[str] = set()
        # (run, out_dir, tab_titles) -> visual.capture result; set by the API when a browser is available.
        self.screenshots = None
        self._shown: dict[str, dict] = {}  # run -> the files as the Builder saw them, until its answer is written
        self._ends: dict[str, list] = {}  # run -> the module's loose ends before this work (see loose_ends, static_pass)
        self._foreign: dict[str, list] = {}  # run -> the module's pages that were not in English before this work
        self._controls: dict[str, dict] = {}  # run -> the controls the module had before this work (see drawn.controls)
        self._fair: dict[str, dict] = {}  # run -> the changes of tests that the Tester found fair, as they were then
        self._refused: dict[str, list[str]] = {}  # run -> what the Project Manager found missing at its last look
        self._missed: dict[str, list[str]] = {}  # run -> what it still found missing when the finishing rounds were over
        self._left: dict[str, list[str]] = {}  # run -> what the Builder's last answer says is still missing

    # -- public entry points ----------------------------------------------

    def approve(self, run_id: str) -> RunRecord:
        self.w.claim(run_id)
        claimed = False
        try:
            run = self.store.get(run_id)
            types = [e.type for e in run.events]
            if "plan.ready" not in types:
                raise ValueError("there is no plan to approve yet")
            if "plan.approved" in types:
                raise ValueError("the plan is already approved")
            if run.status != RunStatus.READY_FOR_REVIEW:
                raise ValueError("the plan can only be approved when the run is waiting for review")
            # Files without an app (a dataset, also one put there while the plan was made) are the module's input, not a module.
            if run.kind == "module" and layout.find_entry(self.module_dir(run)):
                raise ValueError("this project already has a module: start a new feature instead")
            brought = {f["path"] for f in self.list_files(run)} - set(provided_files(run)) if run.kind == "module" else set()
            brought -= self._made_here(run) if brought else set()
            self._claim_project(run)
            claimed = True
            moved = self.stale_plan(run)
            run.append_event("plan.approved", {"by": run.created_by, **({"provided": sorted(brought)} if brought else {})})
            self._note_uncommitted(run)
            if moved:
                run.append_event("plan.stale", moved)
                run.append_message(Message.create("agent", f"Note: {moved['message']}", agent_id=MANAGER))
            run.status = RunStatus.ACTIVE
            self.store.save(run)
            Thread(target=self._guarded, args=(run_id, self._build, None), daemon=True).start()
        except Exception:
            self.w.release(run_id)
            if claimed:
                self._release_project(run.project_id)
            raise
        return run

    # -- manual edits ------------------------------------------------------

    def save_file(self, run_id: str, path: str, content: str, author: str = "developer", base_hash: str | None = None) -> dict:
        """A developer's edit: same path/suffix/size rules as the Builder, snapshotted, then checked like a build.

        `base_hash` is the hash of the file the editor opened (empty: a new file). When the file on disk is another one by
        now, a teammate's change was pulled in meanwhile and saving would undo it, so the edit is refused."""
        return self._save_file(self.store.get(run_id), path, content, author, base_hash)

    def save_project_file(self, project_id: str, path: str, content: str, author: str = "developer", base_hash: str | None = None) -> dict:
        """The same for a project that has no run yet (a module just linked)."""
        return self._save_file(self._no_run(project_id), path, content, author, base_hash)

    def _no_run(self, project_id: str) -> RunRecord:
        """Stands in for a run where the developer, not an agent, works on the module; it is never stored."""
        orchestrator = self.w.orchestrator
        run = RunRecord.create("the developer's own work")
        run.project_id, run.module_path = project_id, str(orchestrator.module_dir(project_id))
        run.workspace_path = str(orchestrator.workspaces.project_dir(project_id))
        return run

    def _record_edit(self, run: RunRecord, event: str, data: dict) -> None:
        """An event of the run the edit was made in; an edit made before any run has none to belong to."""
        if any(e.type == "run.created" for e in run.events):
            self._emit(run.id, event, data)

    def _save_file(self, run: RunRecord, path: str, content: str, author: str, base_hash: str | None) -> dict:
        if not isinstance(content, str):
            raise ValueError("content must be text")
        if not checks.safe_relative_path(path):
            raise ValueError("invalid file path")
        if Path(path).suffix not in checks.WRITABLE_SUFFIXES:
            raise ValueError(f"file type not allowed (use {', '.join(sorted(checks.WRITABLE_SUFFIXES))})")
        if len(content) > checks.MAX_FILE_CHARS:
            raise ValueError("file too large")
        module = self.module_dir(run)
        if not module.is_dir() and not run.project_id:
            raise ValueError("this run has no module yet")
        self._claim_project(run)  # one writer per project: refuses while an agent is writing
        try:
            if base_hash is not None and (fingerprint(module / path) or "") != base_hash.strip():
                raise Refused(f"{path} changed after you opened it (a teammate's update, or an agent). Copy your edit, open the file again and "
                              "make the edit on the new version; nothing was saved.", "file_changed", path=path)
            edit = uuid4().hex[:10]
            snapshot = self._edit_snapshot(run)
            snapshot.begin({"edit": edit, "path": path, "sha": _sha(content)})
            snapshot.record(module, [path])
            target = module / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")  # LF on Windows too: teammates share these files
            result = self._run_checks(module)
            self._record_edit(run, "file.edited", {"path": path, "by": author, "edit": edit, **_verdict(result)})
            return {"saved": True, "path": path, "edit": edit, "hash": fingerprint(target), "checks": result}
        finally:
            self._release_project(run.project_id)

    def revert_edit(self, run_id: str, edit: str) -> dict:
        """Undo the latest manual edit, only while the file is still exactly as that edit left it (nothing else is lost)."""
        return self._revert_edit(self.store.get(run_id), edit)

    def revert_project_edit(self, project_id: str, edit: str) -> dict:
        return self._revert_edit(self._no_run(project_id), edit)

    def _revert_edit(self, run: RunRecord, edit: str) -> dict:
        module = self.module_dir(run)
        self._claim_project(run)
        try:
            snapshot = self._edit_snapshot(run)
            meta = snapshot.meta()
            if not edit or meta.get("edit") != edit:
                raise ValueError("only the latest manual edit can be reverted")
            current = module / meta["path"]
            if not current.is_file() or _sha(current.read_text(encoding="utf-8")) != meta["sha"]:
                raise ValueError("the file changed after this edit, so it cannot be reverted safely")
            snapshot.restore(module)
            result = self._run_checks(module)
            self._record_edit(run, "file.edit_reverted", {"edit": edit, "path": meta["path"], **_verdict(result)})
            return {"reverted": True, "checks": result}
        finally:
            self._release_project(run.project_id)

    @staticmethod
    def _edit_snapshot(run: RunRecord) -> Snapshot:
        return Snapshot(Path(run.workspace_path) / "edits")

    @staticmethod
    def _change_snapshot(run: RunRecord) -> Snapshot:
        return Snapshot(Path(run.workspace_path) / "snapshot")

    @staticmethod
    def _undo_snapshot(run: RunRecord) -> Snapshot:
        """What the module was before work that was handed over with open points, until the person keeps or undoes it."""
        return Snapshot(Path(run.workspace_path) / "undo")

    @staticmethod
    def _step_snapshot(run: RunRecord) -> Snapshot:
        """A step inside a change (a visual fix, the test-gap round) is undone on its own, without touching the
        change's snapshot: a feature that failed later must still go back whole, not to the state before that step."""
        return Snapshot(Path(run.workspace_path) / "snapshot-step")

    def can_retry(self, run: RunRecord) -> bool:
        """A build or change that stopped before the Builder had written anything can be run again from its start: the
        approved plan, or the change request."""
        return self._redo(run) is not None

    def _redo(self, run: RunRecord, restart: bool = False) -> tuple | None:
        """What `retry` runs again, with its arguments. `restart`: also when files were written, for a person who wants this
        part written again from the clean module instead of more repairs."""
        stopped, start = self._stopped(run) or (delivery.open_work(run) if restart else None), self._work_start(run)
        if stopped is None or start is None or (self._wrote(run) and not restart):
            return None
        if start.type == "revision.requested":
            return self._revise, (start.data.get("number"), start.data.get("request", ""))
        if restart:
            return self._build, None
        return (self._build, None) if stopped.type in self.HALTED and run.stage in (RunStage.REVIEW, RunStage.BUILDING) else None

    _work_start = staticmethod(delivery.work_start)

    def _wrote(self, run: RunRecord) -> bool:
        start = self._work_start(run)
        return start is not None and any(e.type == "build.files_written" and e.sequence > start.sequence for e in run.events)

    def _stopped(self, run: RunRecord) -> RunEvent | None:
        """The failure a run stopped on: failing tests, an exception, or a closed platform. None while it works, waits for
        an answer, or ended well."""
        if run.status in (RunStatus.ACTIVE, RunStatus.AWAITING_USER):
            return None
        last = next((e for e in reversed(run.events) if e.type in (*self.TERMINAL, *self.HALTED, "build.retried", "revision.requested")
                     or (e.type == "build.continued" and not e.data.get("auto"))), None)
        return last if last and last.type in ("build.failed", "revision.failed", *self.HALTED) else None

    def _failure(self, run: RunRecord) -> RunEvent:
        """The failure to continue from. An exception or a closed platform (HALTED) stops a build or change half
        way just as failing tests do, so it is read as one of those; so is work handed over with open points."""
        if handed := delivery.open_work(run):
            return RunEvent(handed.sequence, "revision.failed" if handed.type == "revision.completed" else "build.failed", handed.created_at,
                            {"rolled_back": False, "handed_over": True, "open": handed.data["open"], "unfinished": handed.data.get("unfinished") or [], "number": handed.data.get("number")})
        event = next(e for e in reversed(run.events) if e.type in ("build.failed", "revision.failed", *self.HALTED))
        if event.type not in self.HALTED:
            return event
        start = self._work_start(run)
        change = start.type == "revision.requested"
        restored = any(e.type == "module.restored" and e.sequence > start.sequence for e in run.events)
        return RunEvent(event.sequence, "revision.failed" if change else "build.failed", event.created_at,
                        {"rolled_back": restored and (change or run.kind == "feature"), **({"number": start.data.get("number")} if change else {})})

    def retry(self, run_id: str, note: str = "", restart: bool = False) -> RunRecord:
        self.w.claim(run_id)
        claimed = False
        try:
            run = self.store.get(run_id)
            redo = self._redo(run, restart)
            if redo is None:
                raise ValueError("there is nothing here to try again: say what you want changed, or start a new feature")
            self._claim_project(run)
            claimed = True
            if restart and self._undo_snapshot(run).active:
                self._restore(run, "this part is written again from the start", snapshot=self._undo_snapshot(run))
                run = self.store.get(run_id)
            run.append_event("build.retried", {"by": run.created_by, **({"restart": True} if restart else {}), **({"note": note.strip()[:1000]} if note.strip() else {})})
            run.status = RunStatus.ACTIVE
            self.store.save(run)
            Thread(target=self._guarded, args=(run_id, *redo), daemon=True).start()
        except Exception:
            self.w.release(run_id)
            if claimed:
                self._release_project(run.project_id)
            raise
        return run

    def accept(self, run_id: str) -> RunRecord:
        """The person keeps handed-over work as it is, open points included."""
        return self._settle_open(run_id, "build.accepted", "Kept as it is. What is listed as not right yet stays as it is until you ask for it.")

    def undo(self, run_id: str) -> RunRecord:
        """The person does not want handed-over work: the module goes back to how it was before it."""
        run = self.store.get(run_id)
        if not self._undo_snapshot(run).active:
            raise ValueError("there is no change to undo here")
        return self._settle_open(run_id, "build.undone", "Undone: the module is back to how it was before this work. What the Builder wrote is kept in the platform's records.")

    def _settle_open(self, run_id: str, event: str, text: str) -> RunRecord:
        self.w.claim(run_id)
        claimed = False
        try:
            run = self.store.get(run_id)
            if not delivery.open_work(run):
                raise ValueError("nothing here is waiting for your word")
            self._claim_project(run)
            claimed = True
            undo = self._undo_snapshot(run)
            if event == "build.undone":
                self._restore(run, "the developer undid this work", snapshot=undo)
                run = self.store.get(run_id)
            undo.clear()
            run.append_message(Message.create("agent", text, agent_id=MANAGER))
            run.append_event(event, {"by": run.created_by})
            self.store.save(run)
            return run
        finally:
            self.w.release(run_id)
            if claimed:
                self._release_project(self.store.get(run_id).project_id)

    # -- continue after a failure ------------------------------------------

    HALTED = ("agent.failed", "run.interrupted")  # stopped by an exception, or by closing the platform, not by its tests
    TERMINAL = ("build.failed", "revision.failed", "build.completed", "revision.completed")

    def can_continue(self, run: RunRecord) -> bool:
        """Work that was handed over with open points, failed, or was stopped by an exception or a closed platform after the
        Builder wrote its files, can continue from there: the Builder picks up what is in the module, or the attempt put back
        from the records, and fixes it with the diagnosis and the developer's note. There is no limit: each press is the
        person's own choice, has its own ceiling (REPAIR_USD), and after four of them the card used to have no button left."""
        if delivery.open_work(run):
            return True
        stopped = self._stopped(run)
        if stopped is None or (stopped.type in self.HALTED and not self._wrote(run)):
            return False
        if self._failure(run).data.get("rolled_back"):
            return self._attempt_dir(run) is not None
        return True

    @staticmethod
    def _attempt_dir(run: RunRecord) -> Path | None:
        restored = next((e for e in reversed(run.events) if e.type == "module.restored"), None)
        if restored and restored.data.get("attempt") and Path(restored.data["attempt"]).is_dir():
            return Path(restored.data["attempt"])
        return None

    def continue_fix(self, run_id: str, note: str = "") -> RunRecord:
        self.w.claim(run_id)
        claimed = False
        try:
            run = self.store.get(run_id)
            if not self.can_continue(run):
                raise ValueError("this run has no failed attempt to continue from")
            self._claim_project(run)
            claimed = True
            failure = self._failure(run)
            run.append_event("build.continued", {"after": (delivery.open_work(run) or self._stopped(run)).type, **({"note": note.strip()[:1000]} if note.strip() else {})})
            run.status = RunStatus.ACTIVE
            self.store.save(run)
            Thread(target=self._guarded, args=(run_id, self._continue_stopped, (failure, note.strip()[:1000])), daemon=True).start()
        except Exception:
            self.w.release(run_id)
            if claimed:
                self._release_project(run.project_id)
            raise
        return run

    def _continue_stopped(self, run_id: str, failure: RunEvent, note: str) -> None:
        self._undo_unfinished(self.store.get(run_id), "an unfinished change is put back before it continues")
        if not failure.data.get("handed_over"):
            self._continue(run_id, self._failure(self.store.get(run_id)), note)
            return
        try:
            self._continue(run_id, failure, note)
        except Exception as error:  # the person had something to open before this press, and has it still
            self._restore(self.store.get(run_id), "the agents stopped part way")
            run = self.store.get(run_id)
            run.append_message(Message.create("agent", f"The agents stopped part way ({str(error)[:300].rstrip('.') or type(error).__name__}), so the module is as it was before this try.", agent_id=MANAGER))
            run.append_event("build.try_stopped", {"error": str(error)[:400] or type(error).__name__})
            self._to_review(run, "the try stopped")

    def _continue(self, run_id: str, failure: RunEvent, note: str) -> None:
        run, after = self.store.get(run_id), failure.type
        known = self.w.artifacts(run)
        module = self.module_dir(run)
        rolled_back, handed = bool(failure.data.get("rolled_back")), bool(failure.data.get("handed_over"))
        label = f"revision {failure.data.get('number')}" if after == "revision.failed" else ("feature" if run.kind == "feature" else "build")
        snapshot = self._change_snapshot(run)
        snapshot.begin({"why": f"continue {label}"})
        attempt = self._attempt_dir(run) if rolled_back else None
        unfinished = failure.data.get("unfinished") or []
        if rolled_back or (handed and run_id not in self._ends):
            self._watch_ends(run_id, module)
        if unfinished:  # among the points the person sent back: the finishing step takes them up again
            self._left[run_id] = list(dict.fromkeys([*self._left.get(run_id, []), *unfinished]))
        moved_on: list[str] = []
        if attempt is not None:  # put the failed attempt back, keeping the working version in the snapshot
            paths = [p.relative_to(attempt).as_posix() for p in attempt.rglob("*") if p.is_file()]
            moved_on = changed_since_attempt(module, attempt)
            paths = [p for p in paths if p not in moved_on]
            snapshot.record(module, paths)
            for path in paths:
                (module / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(attempt / path, module / path)
            snapshot.wrote(module, paths)
            self._emit(run_id, "build.files_written", {"files": sorted(paths), "deleted": [], "label": f"{label}: attempt put back",
                                                        **({"skipped": moved_on} if moved_on else {})})
        diagnosis = next((e.data for e in reversed(run.events) if e.type == "build.diagnosed"), None)
        hint = f"Diagnosis of the earlier attempt: {diagnosis.get('cause', '')} Fix: {diagnosis.get('fix', '')}" if diagnosis and diagnosis.get("cause") else ""
        if self.store.get(run_id).stage == RunStage.REVIEW:
            self._stage(run_id, RunStage.REPAIR, f"{label}: continuing")
        if self.store.get(run_id).stage in (RunStage.REPAIR, RunStage.BUILDING):
            self._stage(run_id, RunStage.QA, f"{label}: continuing")
        if moved_on:
            hint = "\n".join(part for part in (hint, self._merge_attempt(run_id, module, known, attempt, moved_on, label)) if part)
        written = {"files": [{"path": p} for p in (attempt and [p.relative_to(attempt).as_posix() for p in attempt.rglob("*") if p.is_file()] or [])], "notes": ""}
        # The first round runs the checks as the attempt left them; then the repair rounds follow, with the diagnosis.
        label_now = f"{label} (continued)"
        there = {same_fault(f) for f in (opens(module) or {}).get("each") or []} if handed else set()  # hidden while a test fails
        begun = self.store.get(run_id).events[-1].sequence
        result, written = self._check_and_repair(run_id, module, known, written, label_now, hint=hint, allow_question=True)
        result, written = self._keep_fixing(run_id, module, known, result, written, label_now, allow_question=True)
        if result.get("question"):
            self._ask_criterion(run_id, result["question"], label)
            return
        if handed and not result["passed"]:  # it opened before this press: whatever this try did, the person must not end up with less
            told, listed = {line[:400] for line in unfinished}, {same_fault(f[:400]) for e in run.events if e.type == "build.checks" for f in e.data.get("app") or []}
            # Counted against what these checks can show: not what the browser or the Project Manager found.
            earlier = [p for p in failure.data.get("open") or [] if p.get("says") not in told]
            seen = sum(bool(p.get("test")) or same_fault(p.get("says") or "") in listed for p in earlier) or len(earlier)
            first = next((e.data.get("counts") or {} for e in self.store.get(run_id).events if e.type == "build.checks" and e.sequence > begun), {})
            seen = max(seen, sum(first.get(k, 0) for k in ("FAIL", "ERROR", "timeout")) + len(there))
            if len(set().union(*failing_names(result)) | app_faults(result)) > seen or not self._opens(module):
                self._restore(self.store.get(run_id), "this try left more open than before")
                snapshot.begin({"why": f"continue {label}"})
                self._say(run_id, "This try did not make it better, so the module is as it was before it.")
                result = {**self._checked(module, known, run_id=run_id), **{k: result[k] for k in ("diagnosed", "halted") if k in result}}
        if after == "build.failed":
            self._finish_build(run_id, module, known, result, run.kind == "feature", restorable=rolled_back, label=label)
        else:
            self._finish_revision(run_id, failure.data.get("number"), module, known, result, written, continued=True)

    def _merge_attempt(self, run_id: str, module: Path, known: dict, attempt: Path, paths: list[str], label: str) -> str:
        """Files the attempt had changed and someone else has changed since: the Builder makes the attempt's change again
        on the newer version. Returns a line for the repairs that follow."""
        run = self.store.get(run_id)
        self._say(run_id, f"{', '.join(paths)} changed since the last attempt (a teammate's update), so the attempt's version was not "
                          "put over it. The Builder makes its change again on the new version.")
        existing = {f["path"] for f in self.list_files(run)}
        earlier = "\n".join(f"=== attempt: {path}\n{(attempt / path).read_text(encoding='utf-8', errors='replace')}" for path in paths
                            if Path(path).suffix in checks.ALLOWED_SUFFIXES)
        context = (self._design_context(run, known, condensed=True) + "\n\nA teammate changed these files after the last attempt. Current files:\n"
                   + self._files_block(module, set(paths) & existing) + "\n\nThe attempt's versions, made from the older files:\n" + earlier
                   + "\n\nYour task: bring what the attempt changed into the current files, keeping everything the teammate changed. Return only "
                     "these files (complete content). Reply in English with the JSON object described in your instructions.")
        try:
            fix = self._builder(run_id, f"{label}: on top of the team's update", context, known, initial=False, existing=existing, kind="repair")
            self._apply(run_id, module, fix, f"{label}: on top of the team's update")
        except Exception as error:
            if not healing.retryable(error):
                raise
            self._emit(run_id, "build.repair_skipped", {"label": label, "round": 0, "error": str(error)[:400]})
            return (f"A teammate changed {', '.join(paths)} after the earlier attempt, so the attempt's changes to it are missing: "
                    "make them again on the current version, keeping the teammate's.")
        return f"A teammate changed {', '.join(paths)} meanwhile; keep their changes."

    def _views(self, run_id: str, result: dict, tried: list) -> str:
        """The team puts its heads together when a repair did not help: the Tester on the tests, the Researcher on the science."""
        run = self.store.get(run_id)
        if colleagues.asked_so_far(run) >= colleagues.PER_RUN or "research_brief" not in self.w.artifacts(run):
            return ""
        evidence = f"{_tried_note(tried)}\n\nThe test output now:\n{str(result.get('output', ''))[-5_000:]}"
        questions = {"tester": "The repairs did not make these tests pass. For each failing test: does it check what the user and the criteria ask for, or does it ask for "
                               "something they do not? What exactly is the right expectation?",
                     "researcher": "The repairs did not make these tests pass. Is the science behind them right: formula, units, tolerance, what this data can show at all? "
                                   "What value should come out, and why?"}
        return "What your colleagues say about it:\n" + "\n".join(
            f"- {to}: {colleagues.ask(self.w, run_id, 'builder', to, text, evidence, may_correct=False)}" for to, text in questions.items())

    def _diagnose(self, run_id: str, module: Path, known: dict, result: dict, label: str, tried: list | None = None) -> dict | None:
        """Before a failed attempt is given up: why it fails, in plain words, and what would fix it. `tried`: earlier
        diagnoses whose fixes were applied without making the tests pass, so this one looks elsewhere.

        Stored as `build.diagnosed`; the failure card shows it and offers to continue with that fix. Never fatal.
        A result already diagnosed by the self-fix loop (`diagnosed`) is not diagnosed again."""
        if result.get("diagnosed") or result.get("halted"):
            return None
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("builder")
        composed = self.w.skills.compose(agent, tuple(known.get("task_spec", {}).get("tags", ())))
        existing = {f["path"] for f in self.list_files(run)}
        written = {p for e in run.events if e.type == "build.files_written" for p in (e.data.get("files") or [])}
        context = "\n\n".join([
            f"What was being built: {run.goal[:600]}",
            *([asked] if (asked := self._asked(run)) else []),
            f"Real test output (tail):\n{str(result.get('output', ''))[-6000:]}\n\n{page(result)}".strip(),
            "Code (the failing tests, what they exercise, and what this change wrote):\n" + self._repair_files(module, existing, str(result.get("output", "")), written),
            *([_tried_note(tried)] if tried else []),
            *([views] if (views := self._views(run_id, result, tried) if tried else self._ask_about_test(run_id, module, result)) else []),
            "Reply in English with the JSON object described in your instructions.",
        ])
        self._emit(run_id, "agent.started", {"agent_id": "builder", "step": "diagnosis", "skills": list(composed.skills),
                                             "references": [], "prompt_tokens_est": composed.tokens_est})
        started = time.monotonic()
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "builder", f"{composed.text}\n\n{DIAGNOSE_FORMAT}", ({"role": "user", "content": context},),
                metadata={"json": True, "tier": "strong" if tried else agent.tier, "purpose": "diagnosis", "key": "diagnosis", "project_id": run.project_id}))
            artifact = parse_agent_reply(response).get("artifact")
        except Exception as error:
            self._emit(run_id, "build.diagnosed", {"label": label, "available": False, "error": str(error)[:200]})
            return None
        self._emit(run_id, "agent.completed", {"agent_id": "builder", "step": "diagnosis", "usage": response.usage,
                                               "latency_ms": int((time.monotonic() - started) * 1000), "attempts": 1})
        if not isinstance(artifact, dict) or not str(artifact.get("cause", "")).strip():
            self._emit(run_id, "build.diagnosed", {"label": label, "available": False, "error": "no diagnosis in the reply"})
            return None
        at_fault = artifact.get("at_fault") if artifact.get("at_fault") in ("code", "test", "design", "request") else "code"
        diagnosis = {"label": label, "available": True, "cause": str(artifact["cause"])[:600], "at_fault": at_fault,
                     "fix": str(artifact.get("fix", ""))[:800], "files": [str(f) for f in artifact.get("files", []) if isinstance(f, str)][:8],
                     "open": [{"test": str(p.get("test", "")), "says": str(p.get("says", ""))[:400]} for p in artifact.get("open") or [] if isinstance(p, dict)][:12],
                     "ways": [{"title": reports.clipped(str(w["title"]), 60), "means": reports.clipped(str(w.get("means") or ""), 300), "do": str(w["do"])[:900], "asks_for_less": w.get("asks_for_less") is True}
                              for w in artifact.get("ways") or [] if isinstance(w, dict) and str(w.get("title") or "").strip() and str(w.get("do") or "").strip()][:3] if at_fault != "test" else []}
        self._emit(run_id, "build.diagnosed", diagnosis)
        return diagnosis

    def revise(self, run_id: str, content: str) -> RunRecord:
        content = content.strip()
        if not content:
            raise ValueError("content is required")
        self.w.claim(run_id)
        claimed = False
        try:
            run = self.store.get(run_id)
            if not self.has_build(run):
                raise ValueError("there is no built module to change yet")
            self._claim_project(run)
            claimed = True
            number = sum(e.type == "revision.requested" for e in run.events) + 1
            run.append_message(Message.create("user", content, target_agent="builder"))
            run.append_event("revision.requested", {"number": number, "request": content})
            run.status = RunStatus.ACTIVE
            self.store.save(run)
            Thread(target=self._guarded, args=(run_id, self._revise, (number, content)), daemon=True).start()
        except Exception:
            self.w.release(run_id)
            if claimed:
                self._release_project(run.project_id)
            raise
        return run

    def _note_uncommitted(self, run: RunRecord) -> None:
        """The agents' edits would mix with the developer's unfinished work: say so once, before the build.

        Only for a module in the developer's own folder; a module kept in the platform has no git of its own."""
        orchestrator = self.w.orchestrator
        if not run.project_id or not orchestrator.is_external(orchestrator.projects.get(run.project_id)):
            return
        module = self.module_dir(run)
        try:
            changes = gitinfo.status(module)["changes"] if module.is_dir() else []
        except Exception:
            changes = []
        if not changes:
            return
        run.append_event("module.uncommitted", {"count": len(changes), "paths": [c["path"] for c in changes[:12]]})
        run.append_message(Message.create("agent", f"Note: {len(changes)} file(s) in the module folder changed since the last shared version "
                                          f"({', '.join(c['path'] for c in changes[:4])}{'…' if len(changes) > 4 else ''}). "
                                          "The agents' work will be mixed with them; open a pull request with them first if you want to keep the two apart. The build continues.",
                                          agent_id=MANAGER))

    def stale_plan(self, run: RunRecord) -> dict | None:
        """What changed in a linked module between the planning of this run and now (a pull, a commit of new work), or None.

        Once the plan is approved it is what was reported then."""
        reported = next((e.data for e in run.events if e.type == "plan.stale"), None)
        types = {e.type for e in run.events}
        if reported or "plan.approved" in types or not {"plan.ready", "module.version"} <= types:
            return reported
        planned = json.loads((Path(run.workspace_path) / "artifacts" / PLANNED_FROM).read_text(encoding="utf-8"))
        module = self.module_dir(run)
        now = gitinfo.head(module)
        if now is None or now == planned["head"]:
            return None
        # A commit alone changes no file: only files whose content is not what the planning agents saw count.
        files = sorted(p for p, known in {**{f["path"]: None for f in self.list_files(run)}, **planned["files"]}.items()
                       if (fingerprint(module / p) or "")[:16] != (known or ""))
        if not files:
            return None
        return {"message": f"The module changed after this plan was made ({', '.join(files[:6])}{'…' if len(files) > 6 else ''}). The Builder reads the "
                           "new version, but the plan does not know about it: plan again if the change affects this feature.",
                "files": files, "head_then": planned["head"], "head_now": now, "commits": gitinfo.commits(module, f"{planned['head']}..{now}")}

    def has_build(self, run: RunRecord) -> bool:
        if run.kind == "change":  # a direct change to an existing module: there is a module, no plan
            return True
        if any(e.type == "build.completed" or (e.type == "build.failed" and not e.data.get("rolled_back")) for e in run.events):
            return True
        # Stopped after its files were written (a spent budget): the module is there, so a change can be asked for too.
        return run.kind == "module" and run.status == RunStatus.FAILED and self._wrote(run)

    def module_dir(self, run: RunRecord) -> Path:
        return Path(run.module_path) if run.module_path else Path(run.workspace_path) / "module"

    def list_files(self, run: RunRecord) -> list[dict]:
        return module_files(self.module_dir(run))

    def _claim_project(self, run: RunRecord) -> None:
        """Runs of one project share one module, so only one may write to it at a time.

        Held in this process and as a lock file in the project's records, so a second platform process on the same
        data (two servers, or two developers) cannot build the same module at once. A lock left by a process that
        no longer runs is taken over."""
        if not run.project_id:
            return
        self.w.orchestrator.usable_module(run.project_id)
        with self._guard:
            # A run that has just finished releases the module a moment after its last event: a request sent the
            # instant the run settles waits for that instead of being refused.
            if not self._guard.wait_for(lambda: run.project_id not in self._writing, timeout=RELEASE_WAIT):
                raise ValueError("another run in this project is working on the module; wait for it to finish")
            lock = self._lock_file(run.project_id)
            holder = _read_lock(lock)
            if holder and not self.store.server.ours(holder) and self.store.server.alive(holder):
                raise ValueError("another platform process is working on this module (run "
                                 f"{str(holder.get('run_id', '?'))[:8]}); wait for it to finish")
            lock.write_text(json.dumps({**self.store.server.stamp(), "run_id": run.id, "since": time.time()}), encoding="utf-8")
            self._writing.add(run.project_id)

    def claim_module(self, project_id: str) -> None:
        """For work on the module that no run does (git on the developer's click): the same single writer rule."""
        self._claim_project(self._no_run(project_id))

    def release_module(self, project_id: str) -> None:
        self._release_project(project_id)

    def busy(self, project_id: str, wait: bool = False) -> str | None:
        """Why the module must not change under the agents right now, or None. `wait`: a run that has just settled is
        still letting go of the module for a moment."""
        runs = {run.id: run for run in self.store.list() if run.project_id == project_id}
        with self.w._lock:
            free = self.w._lock.wait_for(lambda: not self.w._active & set(runs), timeout=RELEASE_WAIT if wait else 0)
        if not free:
            return "The agents are working on this module. Wait until they are finished."
        if any(self.pending_criterion(run) for run in runs.values()):
            return "A build is waiting for your answer about a criterion. Answer it first, so the build can finish."
        holder = _read_lock(self._lock_file(project_id))
        if holder and not self.store.server.ours(holder) and self.store.server.alive(holder):
            return "Another platform window is working on this module. Wait until it is finished."
        return None

    def writing(self, project_id: str) -> bool:
        with self._guard:
            return project_id in self._writing

    def _release_project(self, project_id: str | None) -> None:
        with self._guard:
            self._writing.discard(project_id)
            self._guard.notify_all()
            if project_id:
                lock = self._lock_file(project_id)
                holder = _read_lock(lock)
                if self.store.server.ours(holder):
                    lock.unlink(missing_ok=True)

    def _lock_file(self, project_id: str) -> Path:
        return self.w.orchestrator.workspaces.project_dir(project_id) / "build.lock"

    def _version(self, run: RunRecord) -> str:
        built = sum(1 for other in self.store.list()
                    if other.id != run.id and other.project_id == run.project_id and any(e.type == "build.completed" for e in other.events))
        return f"v{built + 1}"

    # -- orchestration -----------------------------------------------------

    def _guarded(self, run_id: str, target, args) -> None:
        agent_id = "builder"
        try:
            target(run_id, *(args if args is not None else ()))
        except StoppedByUser:
            try:
                self._undo_unfinished(self.store.get(run_id), "you stopped the agents")
            finally:
                self.w.stopped(run_id)
        except Exception as error:
            text = str(error)[:400] or type(error).__name__
            try:
                self._undo_unfinished(self.store.get(run_id), "failed feature" if target == self._build else "the agents stopped part way")
            except Exception as failure:  # its snapshot stays, and the next try puts the module back first
                text += f" (the module could not be put back yet: {str(failure)[:200]})"
            run = self.store.get(run_id)
            run.status = RunStatus.FAILED
            run.append_event("agent.failed", {"agent_id": agent_id, "error": text})
            self.store.save(run)
        finally:
            self._release_project(self.store.get(run_id).project_id)
            self.w.release(run_id)

    def _undo_unfinished(self, run: RunRecord, why: str) -> None:
        """Put the module back when a feature or change stopped before it was finished: its snapshot still holds the working
        version, and beginning another change would overwrite the only copy (audit, 2026-12-27: a budget error in a
        change's repair left the module broken). A new module's build has no earlier version: its files stay."""
        if self._step_snapshot(run).active:
            self._restore(run, why, step=True)
        change = self._change_snapshot(run)
        if change.active and change.meta().get("why") != "continue build":
            self._restore(self.store.get(run.id), why)

    # -- a platform that was closed while agents worked ----------------------

    def recover_stopped(self) -> list[str]:
        """At startup: runs whose server is gone are marked as stopped, with a way on. They used to stay "working" for ever
        and refuse every request (audit, 2026-12-27). A run of another live server on the same data is left alone."""
        stopped = []
        for run in self.store.list():
            if run.status != RunStatus.ACTIVE or not any(e.type in ("workflow.started", "plan.approved", "revision.requested") for e in run.events):
                continue  # not working (a run that was only created is active too)
            if self.store.server.alive(run.process) or (run.process is None and self._maybe_working(run)):
                continue
            try:
                self._mark_closed(run)
                stopped.append(run.id)
            except Exception:  # one damaged run must not keep the platform from starting
                logging.getLogger(__name__).exception("run %s could not be marked as stopped", run.id)
        return stopped

    def _maybe_working(self, run: RunRecord) -> bool:
        """A run saved by an earlier version names no server: its module's lock, or a recent event, says it may still work."""
        holder = _read_lock(self._lock_file(run.project_id)) if run.project_id else None
        if holder and holder.get("run_id") == run.id:
            return self.store.server.alive(holder)
        return (datetime.now(timezone.utc) - datetime.fromisoformat(run.updated_at)).total_seconds() < UNNAMED_WAIT

    def _mark_closed(self, run: RunRecord) -> None:
        types = {e.type for e in run.events}
        building = bool(types & {"plan.approved", "revision.requested"})
        if "plan.ready" in types and not building:  # closed in the moment between the finished plan and its last event
            run.status = RunStatus.READY_FOR_REVIEW
            run.append_event("workflow.completed", {"outcome": "plan_ready", "built": False, "artifacts": sorted(self.w.artifacts(run))})
            self.store.save(run)
            return
        if building:
            last = next((e for e in reversed(run.events) if e.type in ("criterion.answered", "criterion.amended", "build.continued", "revision.requested")), None)
            if last and last.type == "criterion.answered" and last.data.get("decision") == "accept":
                question = next(e.data for e in reversed(run.events) if e.type == "criterion.question")
                self._ask_again(run.id, question, "the platform was closed")
                return
            self._put_back_after_close(run)
            run = self.store.get(run.id)
        agent = next((e.data.get("agent_id") for e in reversed(run.events) if e.type == "agent.started"), None) or MANAGER
        run.status = RunStatus.FAILED
        run.append_event("run.interrupted", {"agent_id": agent, "message": "The platform was closed while the agents were working. Keep going and they pick up where they stopped."})
        self.store.save(run)

    def _put_back_after_close(self, run: RunRecord) -> None:
        later = any(other.id != run.id and other.project_id and other.project_id == run.project_id
                    and any(e.type == "build.files_written" and e.created_at > run.updated_at for e in other.events) for other in self.store.list())
        try:
            self._claim_project(run)
        except ValueError:  # another live server is writing this module now
            later, claimed = True, False
        else:
            claimed = True
        try:
            if not later:
                self._undo_unfinished(run, "the platform was closed")
                return
            for snapshot in (self._step_snapshot(run), self._change_snapshot(run)):
                if snapshot.active:  # another run built on these files since: putting the old ones back would undo its work
                    kept = snapshot.folder.with_name(f"{snapshot.folder.name}-superseded")
                    shutil.rmtree(kept, ignore_errors=True)
                    snapshot.folder.rename(kept)
        finally:
            if claimed:
                self._release_project(run.project_id)

    def _build(self, run_id: str) -> None:
        self._undo_unfinished(self.store.get(run_id), "an unfinished change is put back before the build")
        run = self.store.get(run_id)
        feature = run.kind == "feature"
        label = "feature" if feature else "build"
        module = self.module_dir(run)
        if feature or self._wrote(run):  # written again on request: what is there now is kept until the new one opens
            self._change_snapshot(run).begin({"why": "feature" if feature else "build again"})
        self._build_files(run_id, run, feature, label, module)  # an exception puts a feature back (_guarded)

    def _build_files(self, run_id: str, run: RunRecord, feature: bool, label: str, module: Path) -> None:
        known = self.w.artifacts(run)
        self._watch_ends(run_id, module if feature else None)
        self._stage(run_id, RunStage.BUILDING, "plan approved")
        self._handoff(run_id, "builder", "Write the files from the approved design, then the orchestrator will run the tests." if not feature
                      else "Add the approved feature to the existing module, then the orchestrator will run all tests.")
        look = self._look_before(module) if feature else None
        asked = self._asked(run)
        context = self._design_context(run, known) + (f"\n\n{asked}" if asked else "") + self._earlier_try(run)
        if feature:
            existing = {f["path"] for f in self.list_files(run)}
            planned = {f["path"] for f in known["design_spec"]["files"]}
            entry = layout.find_entry(module)
            # Callers break when a changed function's signature changes (a tab that starts returning (layout, actions)
            # while the entry still passes it to TabPanel): show them with the files the feature changes.
            must = planned | importers(module, planned & existing) | ({entry} if entry else set())
            context += "\n\nExisting module files (extend them; every existing test must keep passing):\n" + self._read_for(
                run_id, module, existing, known, "Add this feature: " + run.goal, must=must)
            context += "\n\nYour task: write every file listed in design_spec.files (new files, and the complete new content of files you change), integrated with the existing code. The design and the ui_spec describe only what is added or changed: every control, action key, title and plot a file has now stays, with its name and what it does, unless the user asked to remove it. Put the tests of the new feature in a new file under tests/ named after it, and leave the existing test files alone unless the feature changes what they check: teammates may be adding their own. Include tests for the new feature, one test method per runnable test_plan case, under the name the plan gives it. Do not rewrite unrelated files. " + FLOW_TEST + " Reply in English with the JSON object described in your instructions."
        else:
            context += "\n\nYour task: write every file listed in design_spec.files, complete and consistent with the design and the engine_api. Each tab ends in tab_layout(control_panel(...), ...) and draws its observations with draw_points, as in the attached example tab. Include the tests named in design_spec so the module's own test suite can run, with one test method per runnable test_plan case, under the name the plan gives it. Reply in English with the JSON object described in your instructions."
        # A feature's design lists existing files it builds on: they need not be rewritten.
        file_set = self._builder(run_id, label, context, known, initial=True,
                                 existing={f["path"] for f in self.list_files(run)} if feature else None)
        if look is not None:
            self._note_before(run_id, look)
            file_set = self._first_test_edits(run_id, module, known, file_set, label)
        self._apply(run_id, module, file_set, label)
        checks_result, file_set = self._check_and_repair(run_id, module, known, file_set, label, allow_question=True)
        if checks_result.get("question"):
            self._ask_criterion(run_id, checks_result["question"], label)
            return
        checks_result, file_set = self._keep_fixing(run_id, module, known, checks_result, file_set, label, allow_question=True)
        if checks_result.get("question"):
            self._ask_criterion(run_id, checks_result["question"], label)
            return
        self._finish_build(run_id, module, known, checks_result, feature, self._change_snapshot(run).active)

    def _earlier_try(self, run: RunRecord) -> str:
        """For a part written again from the start: why the last try did not work."""
        start, last = self._work_start(run), next((e for e in reversed(run.events) if e.type == "build.retried"), None)
        if last is None or not last.data.get("restart") or start is None or last.sequence < start.sequence:
            return ""
        return "\n\nAn earlier try at this did not work out, so you write it again from the start. What was found then:\n" + "\n".join(
            f"- {d.get('cause', '')} {d.get('fix', '')}"[:500] for d in self._tried(run.id))

    def _first_test_edits(self, run_id: str, module: Path, known: dict, file_set: dict, label: str) -> dict:
        """What the first answer does to tests that exist: always recorded, so the summary lists it. When one is gone or asserts
        less, the Tester rules on it, knowing what the user asked for; a refused test goes back to what it was. Three real
        tests once became one that checked nothing, and the message said PASSED (audit, 2026-12-28)."""
        nothing = {"output": "(no test was failing before this change)", "tests": []}
        weight = lambda text: len(re.findall(r"\bassert", text))
        changes = self._test_changes(module, nothing, file_set, every=True)
        if any(weight(c["after"]) < weight(c["before"]) for c in changes):
            ruling = self._judge_tests(run_id, module, known, nothing, file_set, every=True)
            if ruling and ruling["unfair"]:
                file_set = self._without(module, nothing, file_set, set(ruling["unfair"]), set(ruling["paths"]), fair=set(ruling["fair"]))
                self._emit(run_id, "build.repair_refused", {"label": label, "round": 0, "tests": ruling["unfair"], "reason": ruling["reason"],
                                                            "kept": [f["path"] for f in file_set["files"]]})
        self._record_test_changes(run_id, module, file_set, label)
        return file_set

    def _finish_build(self, run_id: str, module: Path, known: dict, checks_result: dict, feature: bool, restorable: bool,
                      label: str = "build") -> None:
        points = self._still_wrong(run_id, module, known, checks_result, label)
        if points is None:  # nothing opens: the only case in which there is nothing to hand over
            if restorable:
                self._restore(self.store.get(run_id), "failed feature" if feature else "the module written again does not open")
            self._finish_failed(run_id, "The feature does not open yet, so the module was put back to its previous version; the attempt is kept. Keep going and the Builder picks it up with its diagnosis." if feature
                                else "The module does not open yet after the automatic repairs. The files are kept; keep going and the Builder picks up from here with its diagnosis.",
                                rolled_back=feature)
            return
        tied = works(checks_result)
        if tied:
            checks_result, left, _ = self._tie_ends(run_id, module, known, checks_result, label, self.store.get(run_id).goal)
        else:
            left = self._not_connected(run_id, module)
        looked = self.store.get(run_id).events[-1].sequence
        checks_result, seen, faults = self._visual_check(run_id, module, known, checks_result)
        missed = self._missed.pop(run_id, [])
        if missed and any(e.type == "visual.fixed" and e.sequence > looked and e.data.get("passed") for e in self.store.get(run_id).events):
            # The fixes for the look may have added it: numbers that stood in every cell were handed over as missing (live, 2026-12-29).
            now = self._unmet(run_id, module, self.store.get(run_id).goal)
            last = next((e.data for e in reversed(self.store.get(run_id).events) if e.type == "agent.completed" and e.data.get("step") == "acceptance"), {})
            left = left if last.get("unanswered") else [text for text in left if text not in missed] + now
        files = [f["path"] for f in self.list_files(self.store.get(run_id))]
        qa = self._verify_healing(run_id, known, checks_result, files)
        if works(checks_result) and (found := self._serious(run_id, qa)) and self._repairs_cost(run_id) < REPAIR_USD:
            # Tests that pass do not show everything: what the Tester found besides goes to the Builder once, and the Tester looks again.
            mended, more, changed = self._finish_once(run_id, module, known, checks_result, f"{label} repair", self.store.get(run_id).goal, defects=found)
            if changed:
                checks_result, left = mended, left + more if tied else more
                files = [f["path"] for f in self.list_files(self.store.get(run_id))]
                qa = self._verify_healing(run_id, known, checks_result, files) or qa
        gaps = self._gaps(known, qa) if tied and not faults and self._repairs_cost(run_id) < REPAIR_USD else []
        if gaps:
            # The Tester found planned cases no test exercises: the Builder writes those tests, then the Tester looks again.
            closed = self._close_gaps(run_id, module, known, gaps, settled=self._not_new(checks_result))
            if closed:
                checks_result = closed
                files = [f["path"] for f in self.list_files(self.store.get(run_id))]
                qa = self._verify_healing(run_id, known, checks_result, files) or qa
        left += (self._serious(run_id, qa, known) if works(checks_result) else []) + self._to_decide(run_id)
        if points:  # a later step may have settled one of them
            names = set().union(*failing_names(checks_result))
            still = {same_fault(fault[:400]) for fault in checks_result.get("app") or []}
            points = [p for p in points if not checks_result["passed"] and (p["test"] in names if p["test"] else not still or same_fault(p["says"]) in still)]
        points += [{"test": "", "says": f"{str(i.get('where') or 'The page')}: {i.get('problem', '')}"[:400], "before": False} for i in faults][:6]
        points += self._as_points(left, points)
        points += self._still_foreign(run_id, module)
        self._note_for_the_team(run_id, module)
        run = self.store.get(run_id)
        version = self._version(run)
        text = checks.render_build_summary(known["task_spec"], {**qa, "defects": delivery.defects(run, qa)} if qa else None, files, {**checks_result, "hard_to_read": works(checks_result)}, version, len(points))
        if points:
            text = delivery.render("The feature" if feature else "The module", points, _counts(checks_result.get("tests", [])),
                                   str(checks_result.get("halted") or ""), delivery.ways(self.store.get(run_id), points)) + "\n\n" + text
        features = brief.feature_report(run, known, qa, checks_result.get("tests"))
        if features:
            text += "\n\n" + brief.render_features(features)
        skipped = next((e.data.get("reason", "") for e in reversed(run.events) if e.type == "qa.skipped"), "") if qa is None else ""
        if skipped:
            text += f"\n\nThe Tester's report was not made ({skipped[:200].rstrip('.')}). The automated checks above passed without it."
        text += (f"\n\n{seen}" if seen else "") + self._nobody_looked(run_id)
        sizes = checks.magnitude_lines(known.get("ui_spec"), known.get("test_plan") or {}, qa)
        if sizes:
            text += "\n\nPlots whose size no test confirmed (check them by eye):\n" + "\n".join(f"- {line}" for line in sizes)
        amended = self._amendments(run)
        if amended:
            text += "\n\nCriteria you changed during this build:\n" + "\n".join(f"- {a['criterion_id']}: {a['current']} -> {a['proposed']} (measured {a['measured']})" for a in amended)
        text += self._changed_expectations(run, module)
        text += self._gone_controls(run_id, module)
        moved = self._moved_starts(run, module) if feature else []
        if moved:
            text += "\n\nParts that were there before and now start differently (say so if you do not want this):\n" + "\n".join(f"- {line}" for line in moved)
        run.append_message(Message.create("agent", text, agent_id=MANAGER))
        self._to_review(run, "build verified", save=False)  # saved once, below: whoever sees it ready also sees what was built
        self._keep_undo(run, bool(points) and feature)
        if run.project_id:  # changes are shown against the first build (an uploaded module has its baseline already)
            baseline = Baseline(self.w.orchestrator.workspaces.project_dir(run.project_id) / "baseline")
            if not baseline.active:
                baseline.take(module, "first build")
        run.append_event("build.completed", {"version": version, "files": files, "checks_passed": checks_result["passed"], "kind": run.kind,
                                              "verdict": qa["verdict"] if qa else None, "module_path": str(module),
                                              **({"features": features} if features else {}), **({"unfinished": left} if left else {}),
                                              **({"open": points, "can_undo": self._undo_snapshot(run).active} if points else {}),
                                              **({"halted": str(checks_result["halted"])[:400]} if points and checks_result.get("halted") else {})})
        self.store.save(run)

    def _still_wrong(self, run_id: str, module: Path, known: dict, result: dict, label: str) -> list[dict] | None:
        """[] when every check passes; what is open, in plain words, when some do not and the module opens; None when it does not open."""
        if result["passed"]:
            return []
        if not self._opens(module):
            self._diagnose(run_id, module, known, result, label)
            if result.get("halted"):  # nothing to hand over, and the reason is not the module: the card says what stopped the agents
                raise result["halted"]
            return None
        before, names = self._failed_before(run_id), set().union(*failing_names(result))
        if not works(result) and not self._only_old_failures(run_id, result):  # a plot that is hard to read says itself what is wrong
            self._diagnose(run_id, module, known, result, label)
        run = self.store.get(run_id)
        start = self._work_start(run)
        diagnosis = next((e.data for e in reversed(run.events) if e.type == "build.diagnosed" and e.data.get("available") and (start is None or e.sequence > start.sequence)), None)
        return delivery.open_points(names, result, known, diagnosis, before | self._faults_before(run_id))

    def _keep_undo(self, run: RunRecord, keep: bool) -> None:
        """`keep`: the person may still want this work undone; the snapshot of an earlier part of it is joined to this one."""
        change, undo = self._change_snapshot(run), self._undo_snapshot(run)
        if keep:
            change.hand_to(undo)
        else:
            undo.clear()
        change.clear()
        self._step_snapshot(run).clear()

    def _note_for_the_team(self, run_id: str, module: Path) -> None:
        """A linked module carries a short note about what was built and why: this platform's records stay on this computer."""
        run, orchestrator = self.store.get(run_id), self.w.orchestrator
        if not run.project_id or not orchestrator.is_external(orchestrator.projects.get(run.project_id)):
            return
        try:
            path = history.write_note(module, run, gitinfo.read(module, "config", "user.name") or run.created_by, self._version(run))
        except OSError as error:  # the build is done; a note is not worth failing it
            self._emit(run_id, "history.skipped", {"reason": str(error)[:200]})
            return
        self._emit(run_id, "history.written", {"path": path})

    def _verify_healing(self, run_id: str, known: dict, checks_result: dict, files: list[str]) -> dict | None:
        """The Tester's report, retried on its own; None when it cannot be had: the build passed its tests and stands. A
        budget that ran out at this step used to fail the build and roll a finished feature back (audit, 2026-12-27)."""
        for turn in range(healing.AUTO_RETRIES + 1):
            try:
                return self._verify(run_id, known, checks_result, files)
            except Exception as error:
                if not healing.retryable(error):
                    self._emit(run_id, "qa.skipped", {"reason": str(error)[:400]})
                    return None
                self._emit(run_id, "agent.retried", {"agent_id": "tester", "step": "verify", "auto": True, "error": str(error)[:400]})
                if turn == healing.AUTO_RETRIES:
                    self._emit(run_id, "qa.skipped", {"reason": str(error)[:400]})
                else:
                    healing.pause(error, turn)
        return None

    @staticmethod
    def _case_map(test_plan: dict, tests: list[dict]) -> str:
        """Which tests check which planned case (found by code, so the Tester need not guess)."""
        cases, status = test_plan.get("cases", []), {t["name"]: t["status"] for t in tests}
        of = checks.tests_of_cases(cases, {t["name"]: t.get("doc", "") for t in tests})
        lines = [f"- {case['id']}: " + ("; ".join(f"{name}: {status[name]}" for name in of[case["id"]]) or "no test named after it (look for one by what it checks)") for case in cases]
        return "Tests named after each planned case:\n" + "\n".join(lines)

    @staticmethod
    def _browser_evidence(run: RunRecord) -> str:
        """What the platform saw when it opened the built module in a headless browser, and the Designer's screenshot review."""
        captured = next((e.data for e in reversed(run.events) if e.type == "visual.captured"), None)
        if not captured:
            return ""
        reviewed = next((e.data for e in reversed(run.events) if e.type == "visual.reviewed"), None)
        pressed = captured.get("pressed") or {}
        lines = ["Browser check run by the platform (headless Chromium, the real Flask page with the Bokeh server):",
                 f"- the app drew on the page: {'yes' if captured.get('app_rendered') else 'NO'}",
                 f"- tabs missing: {', '.join(captured.get('missing_tabs') or []) or 'none'}",
                 f"- buttons pressed with default settings: " + ("; ".join(f"{tab}: {', '.join(map(str, names)) or 'none'}" for tab, names in pressed.items()) or "none"),
                 f"- server errors while using the app: {'; '.join(map(str, captured.get('server_errors') or [])) or 'none'}",
                 f"- browser console errors: {'; '.join(map(str, captured.get('console_errors') or [])) or 'none'}"]
        if reviewed:
            issues = reviewed.get("issues") or []
            fixed = next((e.data for e in reversed(run.events) if e.type == "visual.fixed"), None)
            outcome = ("" if not issues else " The Builder's fix " + (
                "passed every check, and the browser check above was taken after it" if fixed and fixed.get("passed") else
                "broke a check and was undone; treat these as open" if fixed else "was not made; treat these as open") + ".")
            lines.append("- the Designer compared the screenshots of the page and every tab with the ui_spec: "
                         + ("they look as designed" if reviewed.get("verdict") == "looks_right" or not issues else
                            f"{len(issues)} issue(s): " + "; ".join(str(i.get("problem", ""))[:200] for i in issues[:4]) + "." + outcome))
        return "\n".join(lines)

    @staticmethod
    def _gaps(known: dict, qa: dict | None) -> list[str]:
        """Runnable test_plan cases the Tester found no test for."""
        if not qa or "test_plan" not in known:
            return []
        cases = {c["id"] for c in checks.testable_cases(known["test_plan"])}
        return [r["case_id"] for r in qa.get("results", []) if r.get("status") == "not_run" and r["case_id"] in cases][:GAP_LIMIT]

    def _watch_ends(self, run_id: str, module: Path | None) -> None:
        """Remember the controls and the loose ends the module already had (None: a new module): the developer's own are not
        this work's to report. Those the last change left, and the developer was told about, stay open."""
        before = loose_ends.find(module) + static_pass.find(static_pass.sources(module), layout.python_for(module)) if module else []
        self._foreign[run_id] = self._pages_abroad(module) if module else []
        self._controls[run_id] = drawn.controls(module) if module else {}
        done = next((e for e in reversed(self.store.get(run_id).events) if e.type in ("revision.completed", "build.completed")), None)
        told = " ".join(done.data.get("unfinished") or []) if done else ""
        self._ends[run_id] = [end for end in before if (end["text"].partition(" ")[2] if end["kind"] == "missing" else f'"{end["name"]}"') not in told]
        self._left.pop(run_id, None)

    def _gone_controls(self, run_id: str, module: Path) -> str:
        """For the summary of a change: controls the module had before it and has no longer."""
        gone = drawn.gone(self._controls.pop(run_id, {}), module)
        return "\n\nControls that were there before and are gone now (say so if you want them back):\n" + "\n".join(f"- {line}" for line in gone[:12]) if gone else ""

    def _tie_ends(self, run_id: str, module: Path, known: dict, result: dict, label: str, request: str) -> tuple[dict, list[str], list[dict]]:
        """What the work leaves open, finished in at most FINISHES rounds: the Project Manager looks at the code again after each."""
        files: list[dict] = []
        self._refused.pop(run_id, None)
        for turn in range(FINISHES):
            if turn and self._repairs_cost(run_id) >= REPAIR_USD:
                break
            before = self._refused.get(run_id)
            result, left, more = self._finish_once(run_id, module, known, result, label, request)
            files += more
            if not self._refused.get(run_id) or not more or self._refused[run_id] == before:  # accepted, nothing could be added, or no progress
                break
            self._left[run_id] = [text for text in left if text not in self._refused[run_id]]  # still open in the next round too
        result, more = self._with_another_tab(run_id, module, known, result, label)
        if asked := [text for text in left if text in self._refused.get(run_id, [])]:
            self._missed[run_id] = asked
        for kept in (self._refused, self._ends, self._left):
            kept.pop(run_id, None)
        return result, left, files + more

    def _with_another_tab(self, run_id: str, module: Path, known: dict, result: dict, label: str) -> tuple[dict, list[dict]]:
        """The tests this work wrote, once more with an empty tab as a teammate adds it. One that then fails counts the tabs or names the last
        one: it stopped other people's work at the moment they combined it (2026-12-27). It is corrected here, by whoever wrote
        it; when that does not work out, the test stays and the summary names it."""
        run, start = self.store.get(run_id), self._work_start(self.store.get(run_id))
        wrote = {path: e.sequence for e in run.events if e.type == "build.files_written" and (start is None or e.sequence > start.sequence) for path in e.data.get("files") or [] if path.startswith("tests/")}
        # One that could not be corrected is not paid for again, unless its file was written since.
        tried = {name: e.sequence for e in run.events if e.type == "tests.whole_module" and e.data.get("tried") for name in e.data["tests"]}
        written, settled = set(wrote), self._not_new(result)
        fresh = [t for t in result.get("tests") or [] if tried.get(t["name"], 0) <= wrote.get(f"tests/{str(t.get('where', '')).split('.')[0]}.py", 0)]
        try:
            found = another_tab(module, fresh, written) if works(result) and written else {}
        except Exception:  # an extra look: a module that cannot be copied is not worse for it
            found = {}
        if not found:
            return result, []
        names = [t["name"] for t in found["tests"]]
        why = (f"The module is right and passes its tests. But with one more tab in it, as a teammate adds one, these tests fail: {', '.join(names)}. They were run on a "
               "copy with an empty tab at the end. A test checks its own part and never the whole module's make-up: that its own tabs are there and in their order "
               "(`assertIn(\"Train\", titles)`), not how many tabs there are, which one is the last or what the whole list is. Correct these tests only.")
        self._emit(run_id, "tests.whole_module", {"tests": names})
        paid = self._repairs_cost(run_id) < REPAIR_USD  # at the limit nothing is repaired: the test is only named
        self._handoff(run_id, "builder", f"Correct {len(names)} test(s) that fail as soon as a teammate adds a tab.")
        self._step_snapshot(run).begin({"why": "tests about the whole module"})
        try:
            after, fix = self._check_and_repair(run_id, module, known, {"files": [], "notes": ""}, f"{label}: a teammate's tab", hint=why, settled=settled,
                                                result={**result, **found, "passed": False, "with_tab": True})
        except Exception as error:  # the work itself passes: whatever goes wrong here, it stands
            after, fix = {"passed": False, "output": str(error), "halted": error}, {"files": []}
        try:  # the module's own tests pass without the tab whatever was done: only a second look with it shows that they are corrected
            again = another_tab(module, [t for t in after.get("tests") or [] if t["name"] in names or t["name"] not in tried], written | {f["path"] for f in fix["files"]}) if self._no_worse(after, settled) else {}
        except Exception:
            again = {}
        if again:
            after = {"passed": False, "output": again["output"]}  # tried, and not corrected
        if self.store.get(run_id).stage == RunStage.REPAIR:
            self._stage(run_id, RunStage.QA, "tests about the whole module checked")
        if not self._no_worse(after, settled):
            self._restore(self.store.get(run_id), "the tests about the whole module could not be corrected", step=True)
            self._emit(run_id, "tests.whole_module", {"tests": names, "left": True, "tried": paid and not after.get("halted")})
            return result, []
        self._step_snapshot(self.store.get(run_id)).clear()
        return after, fix["files"]

    def _to_decide(self, run_id: str) -> list[str]:
        """What the Builder itself says the person has to know or decide. It had given the two runs of a comparison different start values, so
        that a test passed, and wrote so in its notes, where nobody reads it (live, 2026-12-29). Only from steps that are in the module."""
        run, found, notes = self.store.get(run_id), [], ""
        start = self._work_start(run)
        for event in run.events:
            if start is not None and event.sequence <= start.sequence:
                continue
            if event.type == "build.files_written":
                notes = str(event.data.get("notes") or "")
            elif event.type == "build.checks" and notes and (event.data.get("passed") or event.data.get("app")):
                said = re.split(r"(?<=[.!?])\s+", notes)
                marked = [at for at, sentence in enumerate(said) if DECIDE.search(sentence)]
                if marked:
                    found.append("The Builder says that you have to know or decide this: " + " ".join(said[max(0, marked[0]):marked[-1] + 1]))
                notes = ""
            elif event.type in ("module.restored", "build.checks"):
                notes = ""
        return [reports.clipped(text, 390) for text in dict.fromkeys(found)][:3]

    def _not_connected(self, run_id: str, module: Path) -> list[str]:
        """What this work leaves open while a check still fails, so that no finishing step ran: found by code, or named by the Builder."""
        ends = loose_ends.added(self._ends[run_id], module) if run_id in self._ends else []
        return list(dict.fromkeys([*map(loose_ends.line, ends), *self._left.get(run_id, [])]))

    def _serious(self, run_id: str, qa: dict | None, known: dict | None = None) -> list[str]:
        """The Tester's defects that a repair is worth: the Builder's own. With `known` everything that has to be listed: also what
        belongs to another agent, and the cases that failed and are no defect yet."""
        found = [d for d in delivery.defects(self.store.get(run_id), qa) if d["severity"] != "minor" and (known or d["owner"] == "builder")]
        for case in (known or {}).get("test_plan", {}).get("cases", []) if qa else []:
            found += [{"actual": r["evidence"], "expected": case.get("description") or case["id"]} for r in qa["results"] if r["case_id"] == case["id"]
                      and r["status"] == "failed" and not any(delivery.alike(r["evidence"], str(d["actual"])) for d in found)]
        return [f"{str(d['actual']).strip().rstrip('.')}. It should be: {d['expected']}"[:400] for d in found]

    @staticmethod
    def _as_points(lines: list[str], points: list[dict]) -> list[dict]:
        """What passing tests do not show is an open point like a failing check: on the board, on the card with its buttons, in the pull request."""
        told = {p["says"] for p in points}
        return [{"test": "", "says": line, "before": False} for line in dict.fromkeys(line[:400] for line in lines) if line not in told]

    def _finish_once(self, run_id: str, module: Path, known: dict, result: dict, label: str, request: str,
                     defects: list[str] | None = None) -> tuple[dict, list[str], list[dict]]:
        """What passing tests do not show: a part this work left unconnected, found by code (`loose_ends`) or named by the
        Builder itself (`unfinished`). The Builder gets one step to finish it, with the files it needs; when that cannot be
        made to pass, the step is undone and the developer is told what does not work yet. `defects`: what the Tester found
        in work that was finished already; only that is mended, and the Tester judges it.

        Returns the checks result, what is still open, and the files the step wrote."""
        def still_open() -> list[str]:
            if run_id not in self._ends:
                return []
            names = static_pass.added(self._ends[run_id], static_pass.find(static_pass.sources(module), layout.python_for(module)))
            return [loose_ends.line(end) for end in loose_ends.added(self._ends[run_id], module)] + [end["text"] for end in names]

        # A feature adds: a control it dropped goes back. What a change request removes may be just what the user asked for, and so may
        # what a feature removes when its request asks for that: a button the user wanted gone was put back, and taken out again (live, 2026-12-28).
        gone = drawn.gone(self._controls.get(run_id, {}), module) if self.store.get(run_id).kind == "feature" and defects is None else []
        wanted_gone = self._wanted_gone(run_id, known, request, gone) if gone else set()
        dropped = lambda: [f"the module had the control {line} before this change, and it is gone" for line in
                           (drawn.gone(self._controls.get(run_id, {}), module) if gone else []) if line not in wanted_gone]
        found = still_open() + dropped()
        said = [text for text in self._left.pop(run_id, []) if text not in found]
        refused = defects if defects is not None else self._refused[run_id] if run_id in self._refused else self._unmet(run_id, module, request)  # judged already after the round before
        said += [text for text in refused if text not in said]
        if not found and not said:
            return result, [], []
        self._emit(run_id, "change.unfinished", {"label": label, "found": found, "said": said})
        count = len(found) + len(said)
        self._handoff(run_id, "builder", f"Finish what {label} left unconnected ({count})." if defects is None else f"Correct {count} mistake(s) the Tester found.")
        run = self.store.get(run_id)
        snapshot = self._step_snapshot(run)
        snapshot.begin({"why": "unfinished parts"})
        existing = {f["path"] for f in self.list_files(run)}
        missing = "\n".join(f"- {text}" for text in found + said)
        # The files that name each other's data: the reader, the tabs and engine files the Builder mentions, and what it picks.
        must = {path for path in existing if path.endswith(".py") and re.search(rf"(?<![\w/]){re.escape(path)}\b", missing)}
        step, settled = {"files": []}, self._not_new(result)
        task = ("Your change is written and the tests pass, but these parts are not there or not connected yet, so "
                f"what the user asked for does not fully work:\n{missing}\n\nYour task: add or connect each one with the smallest edit, in the file that has "
                "the data or uses the setting. Do not remove the control or the feature, and do not hide the gap behind a default or an "
                "error message. A control that is gone comes back beside the new ones, with its title and what it did, unless what the user "
                "asked for says to remove or replace it. ") if defects is None else (
                f"The module is written and its tests pass, but the Tester found these mistakes in it:\n{missing}\n\nYour task: correct each one with the "
                "smallest edit, where the wrong value or behaviour comes from. ")
        try:
            context = (self._design_context(run, known, condensed=True) + "\n\nCurrent module files:\n"
                       + self._read_for(run_id, module, existing, known, f"Finish this change: {request}\nStill missing:\n{missing}", must=must)
                       + f"\n\nThe user asked for:\n{request}\n\n{task}" + FLOW_TEST + " Reply in English with the JSON object described in your instructions.")
            step = self._builder(run_id, f"{label}: finish", context, known, initial=False, existing=existing, kind="finish")
            after, answer = result, step["notes"]
            if not step["files"] and not step.get("delete"):  # the Builder found nothing to add: what is there stands, and what it says is open
                self._left[run_id] = step["unfinished"]
            else:
                self._apply(run_id, module, step, f"{label}: finish")
                after, step = self._check_and_repair(run_id, module, known, step, f"{label}: finish", settled=settled, hint=(
                    ("The module passed before this step, which connects parts an earlier step left unconnected:\n" if defects is None else
                     "The module passed before this step, which corrects mistakes the Tester found:\n") + missing
                    + "\nIf a new test fails, it most likely shows that the code is not right yet: fix the code."))
            if defects is not None and step["files"] and self._no_worse(after, settled) and (broke := self._newly_broken(run_id, module, known)):
                after = {"passed": False, "output": broke}
        except Exception as error:  # the change itself passes: whatever goes wrong here, it stands and the developer is told
            after = {"passed": False, "output": str(error)}
        if self.store.get(run_id).stage == RunStage.REPAIR:
            self._stage(run_id, RunStage.QA, f"{label}: finish checked")
        if fine := self._no_worse(after, settled):
            snapshot.clear()
            left = still_open() + self._left.pop(run_id, [])
            left += [text for text in usable.still_open(said, module) if text not in left]
            if defects is None:
                self._refused[run_id] = self._unmet(run_id, module, request, "" if step["files"] else answer)
                left += [text for text in self._refused[run_id] if text not in left]
            result, files = after, step["files"]
        else:
            self._restore(self.store.get(run_id), "the unfinished parts could not be connected" if defects is None else "the Tester's findings could not be corrected", step=True)
            left, files = [line for line in found if line not in dropped()] + said, []  # the summary names those itself
        self._left.pop(run_id, None)
        self._emit(run_id, "change.finished", {"label": label, "passed": fine, "files": [f["path"] for f in files], "left": left})
        return result, left, files

    def _newly_broken(self, run_id: str, module: Path, known: dict) -> str:
        """What the browser shows after a late repair and did not show at the last look: such a repair is not worth a page that no longer draws."""
        last = next((e.data for e in reversed(self.store.get(run_id).events) if e.type == "visual.captured"), None)
        if last is None:
            return ""
        same = lambda problem: re.sub(r"\d+", "", problem)  # Bokeh numbers its glyphs anew each time: Label(p1728)
        before = {same(i["problem"]) for i in self._seen_by_code(module, {**last, "layout": {}})}
        return "; ".join(i["problem"] for i in self._browser_faults(run_id, module, known) if same(i["problem"]) not in before)

    def _nobody_looked(self, run_id: str, change: bool = False) -> str:
        """For the closing message: what nobody compared or saw. Silence reads as "it was checked"."""
        run = self.store.get(run_id)
        start, said = delivery.work_start(run), []
        events = [e for e in run.events if start is None or e.sequence > start.sequence]
        asked = next((e.data for e in reversed(events) if e.type == "agent.completed" and e.data.get("step") == "acceptance"), {})
        if asked.get("unanswered") and self.w._provider_id(run) != "replay":  # the recorded demo has no such answer
            said.append("Nobody has compared the result with your request, because the model gave no usable answer. Check yourself that everything you asked for is there.")
        look = next((e for e in reversed(events) if e.type == "visual.captured" or (change and e.type == "visual.skipped")), None)
        if look is not None and look.type == "visual.skipped":
            said.append(f"Nobody has looked at the page after this change: it could not be opened in a browser here ({str(look.data.get('reason'))[:160].rstrip('.')}). Open it once yourself.")
        elif look is not None and look.data.get("not_seen"):
            said.append(f"These tabs were not opened in the browser check, so open them once yourself: {', '.join(look.data['not_seen'])}.")
        return "".join(f"\n\n{line}" for line in said)

    @staticmethod
    def _untested(files: list[str]) -> str:
        """Said when a change to the module's code came without a test: passing then only means nothing else broke."""
        if any(f.startswith("tests/") for f in files) or not any(f.startswith(("engine/", "tabs/")) and f.endswith(".py") for f in files):
            return ""
        return " No test was written for this change, so the checks only show that what worked before still works: try the change once yourself."

    def _wants_a_test(self, run: RunRecord, module: Path, files: list[str]) -> bool:
        """The change did more than words, colours and sizes, and brought no test."""
        kept = self._change_snapshot(run)
        text = lambda path: path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        return bool(self._untested(files)) and kept.active and self._repairs_cost(run.id) < REPAIR_USD and any(
            path.startswith(("engine/", "tabs/")) and path.endswith(".py") and not drawn.only_look(text(kept.folder / "files" / path), text(module / path), page=path.startswith("tabs/"))
            for path in kept.changed(module))

    def _close_gaps(self, run_id: str, module: Path, known: dict, gaps: list[str], request: str = "", settled: set[str] = frozenset()) -> dict | None:
        """The Builder writes tests for planned cases nothing exercises, or one for the change the user asked for (`request`); checks and
        repairs follow (`settled`: what was open before). Returns the new checks result, or None (the module is put back as it was) when the new tests cannot be made to pass."""
        run = self.store.get(run_id)
        self._emit(run_id, "qa.gaps", {"cases": gaps})
        self._handoff(run_id, "builder", "Write a test for the change." if request else f"Write tests for {len(gaps)} planned case(s) no test exercises yet.")
        snapshot = self._step_snapshot(run)
        snapshot.begin({"why": "test gaps"})
        existing = {f["path"] for f in self.list_files(run)}
        tests = {p for p in existing if p.startswith("tests/")}
        shown = related_files(module, tests, depth=1) & existing
        shown |= set(self._change_snapshot(run).changed(module)) & existing if request else set()
        wanted = (f"The user asked for this change, and no test covers it yet:\n{request}\n\nWhat was changed for it:\n{self._whole_change(run, module, 12_000)}" if request
                  else plan_cases(known["test_plan"], set(gaps)))
        task = ("write one short test, in a new file under tests/, that does what the user asked for the way a student does it (set the controls, call the handler of the "
                "button) and checks the result." if request else "the Tester found no test for the cases above. Write them, in new test files or by extending existing "
                "ones (complete content), testing the code as it is.")
        context = (self._design_context(run, known, condensed=True) + "\n\n" + wanted
                   + "\n\nCurrent tests and the code they exercise:\n" + self._files_block(module, shown - UNREAD)
                   + f"\n\nYour task: {task} Change only files under tests/. Reply in English with the JSON object described in your instructions.")
        try:
            fix = self._builder(run_id, "test gaps", context, known, initial=False, existing=existing, kind="tests")
            fix["files"] = [f for f in fix["files"] if f["path"].startswith("tests/") and not (request and f["path"] in existing)]
            if not fix["files"]:
                raise ArtifactRejected("no test files in the answer")
            self._apply(run_id, module, fix, "test gaps")
            result, _ = self._check_and_repair(run_id, module, known, fix, "test gaps", settled=settled, hint=(
                "These failures come from new tests; the module passed before them. If a new test shows a real defect, "
                "fix the code; if the test is wrong, fix the test."))
        except Exception as error:  # extra coverage: whatever goes wrong here, the passing build stands
            result, fix = {"passed": False, "output": str(error)}, {"files": []}
        if self.store.get(run_id).stage == RunStage.REPAIR:
            self._stage(run_id, RunStage.QA, "test gaps checked")
        if not self._no_worse(result, settled):
            self._restore(self.store.get(run_id), "the new tests could not be made to pass", step=True)
            self._emit(run_id, "qa.gaps_closed", {"passed": False, "files": [f["path"] for f in fix["files"]]})
            return None
        snapshot.clear()
        self._emit(run_id, "qa.gaps_closed", {"passed": True, "files": [f["path"] for f in fix["files"]]})
        return result

    def _restore(self, run: RunRecord, why: str, step: bool = False, snapshot: Snapshot | None = None) -> None:
        """Undo this change (or, with `step`, only the step inside it): every file it wrote goes back to its earlier
        content, files it created are removed.

        Files the change never touched (the developer's own work, data, git) are left exactly as they are, and so are
        files someone else changed after the platform wrote them: their earlier content would undo that work."""
        snapshot, module = snapshot or (self._step_snapshot(run) if step else self._change_snapshot(run)), self.module_dir(run)
        attempt = Path(run.workspace_path) / "attempts" / str(sum(e.type == "module.restored" for e in run.events) + 1)
        skipped = snapshot.foreign(module)
        kept = snapshot.keep_attempt(module, attempt)
        restored = snapshot.restore(module)
        if step:
            self._change_snapshot(run).wrote(module, restored)
        if kept:  # what each file holds now, so that continuing can tell whether someone changed it since
            attempt.with_suffix(".json").write_text(json.dumps({path: fingerprint(module / path) for path in kept}), encoding="utf-8")
        self._emit(run.id, "module.restored", {"why": why, "files": restored, **({"skipped": skipped} if skipped else {}),
                                               **({"attempt": str(attempt), "attempt_files": kept} if kept else {})})
        if skipped:
            self._say(run.id, f"{', '.join(skipped)} changed while the agents were working (for example a git pull), so "
                              f"{'it was' if len(skipped) == 1 else 'they were'} left as {'it is' if len(skipped) == 1 else 'they are'} and not "
                              "put back. Look at them before you go on: they may still hold part of the undone change.")

    def _revise(self, run_id: str, number: int, request: str) -> None:
        self._undo_unfinished(self.store.get(run_id), "an unfinished change is put back before the next one")
        run = self.store.get(run_id)
        known = self.w.artifacts(run)
        module = self.module_dir(run)
        self._change_snapshot(run).begin({"why": f"revision {number}"})
        self._watch_ends(run_id, module)
        if run.stage == RunStage.REPAIR:  # runs saved before failed builds were parked in review
            self._stage(run_id, RunStage.QA, "settling before the change")
        if self.store.get(run_id).stage == RunStage.QA:
            self._stage(run_id, RunStage.REVIEW, "settling before the change")
        self._stage(run_id, RunStage.BUILDING, f"revision {number}")
        self._handoff(run_id, "builder", f"Revision {number}: {request[:160]}")
        existing = {f["path"] for f in self.list_files(run)}
        earlier, said = delivery.just_before(run, number), delivery.notes(run)
        look = self._look_before(module)
        context = (self._design_context(run, known, condensed=True) + "\n\nCurrent module files:\n"
                   + self._read_for(run_id, module, existing, known, request + (f"\n{earlier}" if earlier else "")) + (f"\n\n{earlier}" if earlier else "") + self._earlier_try(run)
                   + f"\n\nChange request from the user:\n{request}" + ("\nThey add: " + " ".join(said) if said else "") + "\n\nWhen this only asks something, or nothing in the module has to "
                     "change, answer in `message` (up to 150 words, plain language) and return `files` as an empty list.\n\nYour task: apply exactly this change with the smallest edit. Return only the files you change or add (complete content) and list removed files in `delete`. Do not alter behaviour the user did not mention; keep the existing tests passing and update a test only if the behaviour it checks was requested to change. "
                   + FLOW_TEST + " Reply in English with the JSON object described in your instructions.")
        label = f"revision {number}"
        try:
            file_set = self._builder(run_id, label, context, known, initial=False, existing=existing, kind="revision")
        except ArtifactRejected as error:
            look.join()
            self._revision_failed(run_id, number, f"the Builder's answer could not be used ({str(error)[:300]})")
            return
        self._note_before(run_id, look)
        if not file_set["files"] and not file_set.get("delete"):
            if file_set.get("notes") == NOT_DONE:
                self._revision_failed(run_id, number, "the Builder wrote no file for it, asked three times")
            else:
                self._answered(run_id, number)
            return
        self._undo_snapshot(run).clear()  # from here on this change is the one that can be undone
        try:
            file_set = self._first_test_edits(run_id, module, known, file_set, label)
            self._apply(run_id, module, file_set, label)
            result, file_set = self._check_and_repair(run_id, module, known, file_set, label, allow_question=True)
            result, file_set = self._keep_fixing(run_id, module, known, result, file_set, label, allow_question=True)
        except ArtifactRejected as error:
            self._revision_failed(run_id, number, str(error)[:400])
            return
        if result.get("question"):
            self._ask_criterion(run_id, result["question"], label)
            return
        self._finish_revision(run_id, number, module, known, result, file_set)

    def _answered(self, run_id: str, number: int) -> None:
        """The message was a question: the Builder's words are the answer, and nothing in the module changed."""
        self._change_snapshot(self.store.get(run_id)).clear()
        run = self.store.get(run_id)
        run.append_event("revision.answered", {"number": number})
        run.append_message(Message.create("agent", "Nothing in the module was changed. If you did want a change, say what should be different.", agent_id=MANAGER))
        self._to_review(run, f"revision {number} answered")

    def _to_review(self, run: RunRecord, why: str, save: bool = True) -> None:
        if run.stage in (RunStage.REPAIR, RunStage.BUILDING):
            run.transition(RunStage.QA, why)
        if run.stage != RunStage.REVIEW:
            run.transition(RunStage.REVIEW, why)
        run.status = RunStatus.READY_FOR_REVIEW
        if save:
            self.store.save(run)

    def _revision_failed(self, run_id: str, number: int, why: str, continued: bool = False) -> None:
        self._restore(self.store.get(run_id), f"revision {number} failed")
        run = self.store.get(run_id)
        run.append_message(Message.create("agent", f"Change {number} did not work out, so the module is back to how it was before it: {why.rstrip('.')}.\n"
                                          "What was written is kept; keep going and the Builder picks it up.", agent_id=MANAGER))
        run.append_event("revision.failed", {"number": number, "rolled_back": True, "reason": why[:400], **({"continued": True} if continued else {})})
        self._to_review(run, f"revision {number} finished")

    def _finish_revision(self, run_id: str, number: int, module: Path, known: dict, result: dict, file_set: dict, continued: bool = False) -> None:
        """A change is handed over when the module opens, with what is not right yet named; it is undone only when nothing opens."""
        label, run = f"revision {number}", self.store.get(run_id)
        points = self._still_wrong(run_id, module, known, result, label)
        if points is None:
            self._revision_failed(run_id, number, "the module no longer opened with it", continued)
            return
        snapshot, code = self._change_snapshot(run), lambda paths: [p for p in paths if not p.startswith("tests/")]
        if code(f["path"] for f in file_set["files"]) and snapshot.active and not self._undo_snapshot(run).active and not snapshot.changed(module):
            self._revision_failed(run_id, number, "the repairs put everything back to how it was, so nothing in the module changed", continued)
            return
        if tied := works(result):
            asked = next((e.data.get("request", "") for e in reversed(run.events) if e.type == "revision.requested"), "")
            result, left, more = self._tie_ends(run_id, module, known, result, label, asked)
            file_set = {**file_set, "files": file_set["files"] + more}
            now = app_faults(result)
            points = [p for p in points if not result["passed"] and same_fault(p["says"]) in now]
        else:
            left = self._not_connected(run_id, module)
        if run.kind == "module" and "task_spec" in known and not any(e.type == "build.completed" for e in run.events):
            # The first time this module is whole: it gets the browser, the Designer and the Tester, like any first build.
            self._emit(run_id, "revision.completed", {"number": number, "files": sorted({f["path"] for f in file_set["files"]}), "checks_passed": result["passed"]})
            self._left[run_id] = left
            self._finish_build(run_id, module, known, result, False, False, label=label)
            return
        if tied and not left and not result.get("untested") and self._wants_a_test(run, module, [f["path"] for f in file_set["files"]]):
            if closed := self._close_gaps(run_id, module, known, [], request=asked, settled=self._not_new(result)):
                result = closed
                file_set = {**file_set, "files": file_set["files"] + [{"path": p} for p in self._change_snapshot(run).changed(module)]}
        points += [{"test": "", "says": f"{fault['where']}: {fault['problem']}"[:400], "before": False} for fault in self._browser_faults(run_id, module, known)]
        left += self._to_decide(run_id)
        points += self._as_points(left, points)
        points += self._still_foreign(run_id, module)
        run = self.store.get(run_id)
        files = list(dict.fromkeys(f["path"] for f in file_set["files"]))
        if points:
            text = delivery.render(f"Change {number}", points, _counts(result.get("tests", [])), str(result.get("halted") or ""), delivery.ways(self.store.get(run_id), points)) + f"\n\nChanged: {', '.join(files)}."
        else:
            text = (f"Change {number} is in {len(files)} file(s): {', '.join(files)}. "
                    + ("This module has no tests the platform can run, so only opening it was checked." if result.get("untested") else "Automated checks: PASSED."))
        text += ((self._untested(files) if not points and not result.get("untested") else "")
                 + ("" if points else " Anything else to change?") + self._nobody_looked(run_id, change=True) + self._gone_controls(run_id, module) + self._changed_expectations(run, module))
        run.append_message(Message.create("agent", text, agent_id=MANAGER))
        self._keep_undo(run, bool(points))
        run.append_event("revision.completed", {"number": number, "files": files, "checks_passed": result["passed"], **({"continued": True} if continued else {}),
                                                **({"unfinished": left} if left else {}), **({"untested": True} if result.get("untested") else {}),
                                                **({"open": points, "can_undo": self._undo_snapshot(run).active} if points else {}),
                                                **({"halted": str(result["halted"])[:400]} if points and result.get("halted") else {})})
        self._to_review(run, f"revision {number} finished")

    def _browser_faults(self, run_id: str, module: Path, known: dict) -> list[dict]:
        """After a change: what the browser shows without a model (the app not drawn, an error, a tab that is gone). A change that
        passes its tests can still leave a blank page. How it looks is the user's to judge."""
        run = self.store.get(run_id)
        if self.screenshots is None or not run.project_id or self.w._provider_id(run) == "replay" or not layout.has_page(module):
            return []
        try:
            self.w.activity.say(run_id, PLATFORM, "Opening the module in a browser and using it")
            shots = self.screenshots(run, Path(run.workspace_path) / "artifacts" / "screens", [])
        except Exception as error:
            shots = {"error": str(error)}
        if shots.get("error"):
            self._emit(run_id, "visual.skipped", {"reason": str(shots["error"])[:300]})
            return []
        self._emit(run_id, "visual.captured", {"round": 1, "shots": [s["name"] for s in shots["shots"]], "app_rendered": shots["app_rendered"], "missing_tabs": shots["missing_tabs"],
                                               "console_errors": shots["console_errors"][:5], "pressed": shots.get("pressed", {}), "server_errors": shots.get("server_errors", [])})
        return self._seen_by_code(module, {**shots, "layout": {}})

    # -- steps -------------------------------------------------------------

    def _builder(self, run_id: str, label: str, context: str, known: dict, initial: bool, existing: set[str] | None = None,
                 kind: str = "build") -> dict:
        """`_call_builder` that gets past its own failures: a file set rejected even after its repair, a cut-off answer or a
        busy service is tried once more in a fresh conversation that names the problem."""
        for turn in range(healing.AUTO_RETRIES + 1):
            try:
                return self._on_current_files(run_id, label, context, lambda text: self._call_builder(
                    run_id, label, text, known, initial, existing, kind=kind))
            except Exception as error:
                if turn == healing.AUTO_RETRIES or isinstance(error, ModuleChanged) or not healing.retryable(error):
                    raise
                self._emit(run_id, "agent.retried", {"agent_id": "builder", "step": label, "auto": True, "error": str(error)[:400]})
                healing.pause(error, turn)
                hint = healing.note(error)
                context = context + (f"\n\n{hint}" if hint else "")
        raise AssertionError("unreachable")

    def _can_work(self, run_id: str) -> bool:
        """The provider can hold a conversation with tools (`work`); one that cannot answers with whole files."""
        return callable(getattr(self.w.providers[self.w._provider_id(self.store.get(run_id))], "work", None))

    def _work(self, run_id: str, label: str, context: str, known: dict, module: Path, result: dict, hint: str, redesign: bool, hard: bool) -> dict:
        """One repair made with tools on a copy of the module (see workbench): the Builder reads, edits, runs and measures
        until the checks pass. Returns its changes as a file_set, with the Tester's `ruling` on the tests it changed."""
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("builder")
        composed = self.w.skills.compose(agent, tuple(known.get("task_spec", {}).get("tags", ())))
        existing, python = {f["path"] for f in self.list_files(run)}, layout.python_for(module)
        seen = shared_files.shown(module, "")
        bench = Workbench(module, Path(run.workspace_path) / "bench" / module.name, lambda folder, only: self._run_checks(folder, only, python),
                          python, module_env(PYTHONPATH="."))
        done: dict = {}
        refused = questions = 0
        read = False

        def handed_over(notes: str) -> dict:
            fix = bench.file_set(notes.strip() or "(no notes)")
            self._leave_data(run_id, module, fix)
            checks.drop_kit_files(fix, module)
            return fix

        def call(name: str, given: dict) -> str | None:
            nonlocal refused, questions, read
            if name == "ask_colleague":
                asks = colleagues.wanted({"ask_colleague": given}, "builder")
                if asks is None or questions >= 3:
                    return "NOT ASKED: " + ("no more questions in this repair; decide it and say in `notes` what you assumed." if questions >= 3 else
                                            "`to` is one of researcher, designer, tester, project_manager, and `question` says what you need.")
                questions += 1
                evidence = "The failing tests:\n" + str(result.get("output", ""))[-4_000:]
                answer = colleagues.ask(self.w, run_id, "builder", *asks, evidence=evidence, may_correct=False)
                bench.used.append({"tool": name, "about": f"{asks[0]}: {asks[1]}"[:160], "answer": answer.split("\n", 1)[0][:160]})
                return answer
            if name != "finish":
                return bench.call(name, given)
            fix = handed_over(str(given.get("notes") or ""))
            errors = (self._validate_file_set(fix, None, existing) if fix["files"] else []) or (checks.check_kit_usage(fix) if run.kind == "module" else [])
            if not errors and not read:  # said once: the tests of the copy have the last word
                read, errors = True, self._not_there(run_id, fix, False)
            if errors:
                return "Not accepted yet:\n- " + "\n- ".join(errors[:20])
            moved = self._moved_limits(run_id, module, known, result, fix, redesign)
            ruling = None if moved else self._judge_tests(run_id, module, known, result, fix, hint, every=True)
            if (moved or (ruling and ruling["unfair"])) and refused < REFUSALS:
                refused += 1
                self._emit(run_id, "build.edit_refused", {"label": label, "tests": [*moved, *(ruling["unfair"] if ruling else [])],
                                                          "reason": "; ".join([*(f"{test}: {why}" for test, why in moved.items()), *([ruling["reason"]] if ruling else [])])})
                return ("Not accepted yet. " + _refusal(moved, ruling, redesign) + "\nThis is about your copy: the tests are still as you left them there. "
                        "Correct them, run all tests and call finish again.")
            done.update(fix, **({"ruling": ruling} if ruling else {}))
            return None

        self._emit(run_id, "agent.started", {"agent_id": "builder", "step": label, "skills": list(composed.skills),
                                             "references": list(composed.references), "prompt_tokens_est": composed.tokens_est})
        request = ModelRequest(run_id, "builder", f"{composed.text}\n\n{WORK_FORMAT}", ({"role": "user", "content": context},), tools=TOOLS, metadata={
            "tier": agent.tier, "purpose": "hard_repair" if hard else repair_purpose(label), "project_id": run.project_id})
        started, usage, ended = time.monotonic(), {}, "limit"
        try:
            for turn in range(healing.AUTO_RETRIES + 1):
                try:
                    response = self.w.providers[self.w._provider_id(run)].work(request, call)
                    _add_usage(usage, response.usage)
                    ended = response.provider_metadata.get("ended", "limit")
                    break
                except ProviderError as error:  # what was done so far is in the copy: a new conversation goes on from it
                    if turn == healing.AUTO_RETRIES or not healing.retryable(error):
                        raise
                    self._emit(run_id, "agent.retried", {"agent_id": "builder", "step": label, "auto": True, "error": str(error)[:400]})
                    healing.pause(error, turn)
            fix = done or handed_over("The work was stopped at its limit.")
            if not done and fix["files"] and self._validate_file_set(fix, None, existing):
                raise ArtifactRejected("the unfinished repair cannot be used")
        finally:
            bench.close()
        run = self.store.get(run_id)
        run.append_message(Message.create("agent", fix["notes"], agent_id="builder"))
        run.append_event("agent.completed", {"agent_id": "builder", "step": label, "latency_ms": int((time.monotonic() - started) * 1000), "usage": usage,
                                             "attempts": 1, "ended": ended, "tools": bench.used[-60:]})
        run.append_event("handoff.returned", {"from": "builder", "to": MANAGER, "summary": fix["notes"][:300]})
        self.store.save(run)
        self._shown[run_id] = seen
        return {**fix, "worked": True}

    def _repairs_cost(self, run_id: str) -> float:
        """What repairs, finishing steps, fixes for the look, diagnoses and rulings have cost since the user last asked for something or pressed a button."""
        cost = 0.0
        for event in reversed(self.store.get(run_id).events):
            if event.type in ("plan.approved", "revision.requested", "criterion.answered") or (event.type == "build.continued" and not event.data.get("auto")):
                break
            if event.type == "agent.completed" and re.search(r"repair|diagnosis|test change|finish|visual fix|plot change|test gaps", str(event.data.get("step"))):
                cost += (event.data.get("usage") or {}).get("cost_usd") or 0
        return cost

    def _failed_before(self, run_id: str) -> set[str]:
        """The tests that failed before this feature or change began (two merged pull requests can break each other's test)."""
        last = next((e for e in reversed(self.store.get(run_id).events) if e.type in ("checks.before", "plan.approved", "revision.requested")), None)
        return set(last.data.get("failing") or []) if last and last.type == "checks.before" else set()

    def _faults_before(self, run_id: str) -> set[str]:
        """The faults the app itself had by then: a plot without axis titles that was there is not what this change is about."""
        last = next((e for e in reversed(self.store.get(run_id).events) if e.type in ("checks.before", "plan.approved", "revision.requested")), None)
        return app_faults(last.data) if last and last.type == "checks.before" else set()

    def _only_old_failures(self, run_id: str, result: dict) -> bool:
        """What still fails failed before the work began: a failing test is worth one repair in passing, not a hunt."""
        names, faults = set().union(*failing_names(result)), app_faults(result)
        return bool(names or faults) and names <= self._failed_before(run_id) and faults <= self._faults_before(run_id)

    def _sent_back(self, run_id: str) -> bool:
        """The person pressed Fix these on what is open: then also what was there before the work."""
        start = self._work_start(run := self.store.get(run_id))
        return any(e.type == "build.continued" and not e.data.get("auto") and (start is None or e.sequence > start.sequence) for e in run.events)

    @staticmethod
    def _no_worse(result: dict, settled: set[str]) -> bool:
        names = set().union(*failing_names(result)) | app_faults(result)
        return result["passed"] or (bool(names) and names <= settled and not result.get("partial"))

    def _asked(self, run: RunRecord) -> str:
        return delivery.asked(run, self.w.decisions(run))

    def _opens(self, module: Path) -> bool:
        """There is something to hand over: the app loads and its pages render, whatever the tests say."""
        try:
            return bool((opens(module) or {}).get("passed"))
        except Exception:  # it did not finish loading
            return False

    def _look_before(self, module: Path) -> Thread:
        """Run the module's checks before anything is changed, while the Builder writes: a test that fails already is not
        blamed on this request (two merged pull requests can break each other's test). `_note_before` takes the result."""
        found: dict = {}
        thread = Thread(target=lambda: found.update(self._run_checks(module)), daemon=True)
        thread.found = found
        thread.start()
        return thread

    def _note_before(self, run_id: str, look: Thread) -> None:
        look.join()
        result = look.found
        if not result:  # the checks themselves could not run: nothing is known, and nothing is excused
            return
        names, unloaded = failing_names(result) if not result["passed"] else (set(), set())
        ran = [t for t in result.get("tests") or [] if not str(t.get("where", "")).startswith("unittest.")]
        none = not ran and bool(re.search(r"tests/ directory is missing|NO TESTS RAN|Ran 0 tests|No module named '?pytest", str(result.get("output", ""))))
        self._emit(run_id, "checks.before", {"passed": result["passed"], "failing": sorted(names | unloaded)[:60], **({"no_tests": True} if none else {}),
                                             **({"app": result["app"]} if result.get("app") else {}),
                                             "output": "" if result["passed"] else result["output"][:1500], "duration_ms": result["duration_ms"]})

    def _without_tests(self, run_id: str, module: Path, result: dict) -> dict:
        """A module that had no test the platform can run (none at all, or pytest without pytest) is judged by loading it: a
        change of wording used to be undone for "tests/ directory is missing". Only when it was so before the change."""
        if result["passed"] or any(not str(t.get("where", "")).startswith("unittest.") for t in result.get("tests") or []):
            return result
        last = next((e for e in reversed(self.store.get(run_id).events) if e.type in ("checks.before", "plan.approved", "revision.requested")), None)
        if last is None or not last.data.get("no_tests") or not re.search(r"tests/ directory is missing|NO TESTS RAN|Ran 0 tests|No module named '?pytest", result["output"]):
            return result
        try:
            loaded = opens(module) or {"passed": True, "output": "", "shown": ""}
        except Exception as error:
            loaded = {"passed": False, "output": f"The app did not finish loading: {error}", "shown": ""}
        return {**result, "passed": loaded["passed"], "untested": True, "output": loaded["output"][:3500], "command": "no tests to run" + loaded["shown"]}

    def _on_current_files(self, run_id: str, label: str, context: str, ask) -> dict:
        """The Builder's answer, made from the files as they are now: when one it wants to write changed meanwhile, it is
        shown the new version and asked again. `_apply` compares once more before it writes."""
        module = self.module_dir(self.store.get(run_id))
        for turn in range(shared_files.ASK_AGAIN + 1):
            seen = shared_files.shown(module, context)
            file_set = ask(context)
            stale = shared_files.changed(module, seen, shared_files.touched(file_set))
            if not stale:
                self._shown[run_id] = seen
                return file_set
            self._emit(run_id, "module.changed_during_run", {"step": label, "files": stale, "asked_again": turn < shared_files.ASK_AGAIN})
            context += "\n\n" + shared_files.note(module, stale)
        raise ModuleChanged(shared_files.stopped(stale))

    def _weakened(self, module: Path, known: dict, result: dict, fix: dict, redesign: bool = False) -> dict[str, str]:
        """{test: what was lost} for the failing criterion tests whose numbers this repair changes (see artifacts.weakened_tests)."""
        ids = self.criterion_failures(result.get("output", ""), known.get("task_spec", {}), known.get("test_plan"), result.get("tests"), partial=True)
        if not ids:
            return {}
        stated = set().union(*(checks.binding_numbers(c) for c in known["task_spec"].get("acceptance_criteria", [])
                               if c.get("id") in ids))
        failing = set(reports.failing_tests(result.get("output", ""))[0]) | {t["name"] for t in result.get("tests") or [] if t.get("status") == "FAIL"}
        found: dict[str, str] = {}
        for item in fix.get("files", []):
            path = module / item["path"]
            if item["path"].startswith("tests/") and path.is_file():
                before = path.read_text(encoding="utf-8", errors="replace")
                if redesign:  # the plan was wrong: the test may measure something else, with the criterion's own numbers
                    lost = checks.redesign_drops(before, item["content"], stated)
                    found |= {item["path"]: f"it no longer uses {', '.join(f'{n:g}' for n in lost)}, which the criterion states"} if lost else {}
                else:
                    found |= checks.weakened_tests(before, item["content"], failing, stated)
        written = set().union(*(test_edits.test_names(item["content"]) for item in fix.get("files", []) if item["path"].startswith("tests/")))
        for path in fix.get("delete") or []:  # deleting the file removes the criterion's test just as well (audit, 2026-12-27)
            if path.startswith("tests/") and path.endswith(".py") and (module / path).is_file():
                gone = (test_edits.test_names((module / path).read_text(encoding="utf-8", errors="replace")) & failing) - written
                found |= {name: FILE_GONE for name in sorted(gone)}
        return found

    def _moved_limits(self, run_id: str, module: Path, known: dict, result: dict, fix: dict, redesign: bool) -> dict[str, str]:
        """`_weakened`, unless the user asked for a change: then a criterion's number may be just what the request replaces
        ("show it in feet"), and the Tester rules with the request in front of it. A changed seed or a deleted test stays refused."""
        found = self._weakened(module, known, result, fix, redesign)
        run = self.store.get(run_id)
        start = self._work_start(run)
        # A test from before this work holds the module to an earlier plan, which this request may replace: what it asks to take
        # out goes with its tests. Those were refused four times by code alone, and the way out was closed (live, 2026-12-28).
        older = self._older_tests(run, module) if run.kind == "feature" or (start and start.type == "revision.requested") else set()
        asked = start is not None and start.type == "revision.requested"
        return {test: why for test, why in found.items()
                if not (("no longer uses" in why and (asked or test in older)) or (test in older and why in (checks.TEST_GONE, FILE_GONE)))}

    def _older_tests(self, run: RunRecord, module: Path) -> set[str]:
        """The names of the tests the module had when this feature or change began."""
        kept, names = self._change_snapshot(run), set()
        touched = set(kept.changed(module)) if kept.active else set()
        for path in (module / "tests").rglob("*.py"):
            if path.relative_to(module).as_posix() not in touched:
                names |= test_edits.test_names(path.read_text(encoding="utf-8", errors="replace"))
        return names | test_edits.module_tests(kept.folder / "files")

    def _test_changes(self, module: Path, result: dict, fix: dict, every: bool = False) -> list[dict]:
        """The failing tests this repair changes, deletes or takes the support out from under (see test_edits). `every`: also
        the passing ones, for a Builder that ran the tests itself and may have changed one its own edit broke."""
        failing, unloaded = failing_names(result)
        tests = [f for f in fix.get("files", []) if f["path"].startswith("tests/") and f["path"].endswith(".py")]
        touched = {f["path"]: f["content"] for f in tests} | {p: None for p in fix.get("delete") or [] if p.startswith("tests/") and p.endswith(".py")}
        changes = []
        for path, after in touched.items():
            if not (module / path).is_file():
                continue
            before = (module / path).read_text(encoding="utf-8", errors="replace")
            whole = Path(path).stem in unloaded  # the file itself failed: none of its tests ran
            found = test_edits.changed_tests(before, after, None if whole or every else failing, tuple(f["content"] for f in tests if f["path"] != path),
                                             loaded=not whole)
            changes += [{**change, "path": path} for change in found]
            if after is None:
                continue
            users = [p.relative_to(module).as_posix() for p in (module / "tests").rglob("*.py")
                     if p != module / path and _imports(p.read_text(encoding="utf-8", errors="replace"), path)
                     and test_edits.test_names(p.read_text(encoding="utf-8", errors="replace")) & failing]
            if users and test_edits.support_changed(before, after):  # a tolerance kept in tests/helpers.py
                changes.append({"test": path, "path": path, "before": f"(support code used by {', '.join(users)})\n{before}", "after": after})
        return changes

    def _judge_tests(self, run_id: str, module: Path, known: dict, result: dict, fix: dict, hint: str = "",
                     every: bool = False) -> dict | None:
        """The Tester, on the strong model, rules on a repair that changes what a failing test checks, one call for all of
        them: the Builder does not approve its own test edits. None when no such change; else {"unfair": [tests], "paths": [files], "reason", "advice"},
        with `unfair` empty when every change is fair. Without a readable ruling the change is refused."""
        output = result.get("output", "")
        changes = self._test_changes(module, result, fix, every)
        if not changes:
            return None
        run = self.store.get(run_id)
        if any(c.get("broken") for c in changes):  # nothing to rule on
            paths = sorted({c["path"] for c in changes if c.get("broken")})
            ruling = {"unfair": [c["test"] for c in changes], "paths": sorted({c["path"] for c in changes}), "fair": {},
                      "reason": f"{', '.join(paths)} would no longer parse", "advice": "Return the whole file as valid Python."}
            self._emit(run_id, "tests.judged", {"tests": ruling["unfair"], **ruling})
            return ruling
        # The strong model ruled up to three times in one repair on tests it had found fair already, for half of what a feature cost (live, 2026-12-29).
        found_fair, key = self._fair.setdefault(run_id, {}), lambda c: (c["path"], c["test"], c["before"], c["after"])
        approved = {c["test"]: found_fair[key(c)] for c in changes if key(c) in found_fair}
        everything, changes = changes, [c for c in changes if key(c) not in found_fair]
        if not changes:
            ruling = {"unfair": [], "paths": [], "reason": "found fair already", "advice": "", "fair": approved}
            self._emit(run_id, "tests.judged", {"tests": list(approved), **ruling})
            return ruling
        shown = {c["test"]: _shown_change(c) for c in changes}
        too_long = [name for name, text in shown.items() if len(text) > JUDGED_CHARS]  # never ruled on unseen
        # With one failing test there is no digest line, only its block: the referee once ruled "the measured gap is not given".
        digest = [line for line in output.splitlines() if line.startswith("- ") and any(c["test"] in line for c in changes)]
        for change in changes:
            block = re.search(rf"^(?:FAIL|ERROR): {re.escape(change['test'])}\b.*?(?=^={{20,}}|^-{{20,}}\nRan |\Z)", output, re.M | re.S)
            if block:
                digest.append(block.group(0)[-1_500:])
        digest = digest or [output[:2_000]]
        criteria = "\n".join(f"- {c['id']}: {c.get('statement', '')}" + (f" [the user's words: {c['quote']}]" if c.get("quote") else " [ours; its numbers are estimates]" if c.get("source") == "planner" else "")
                             for c in known.get("task_spec", {}).get("acceptance_criteria", []))
        tested = related_files(module, {c["path"] for c in changes}, depth=1)
        code, room = [], 14_000
        for path in sorted(p for p in tested if p.startswith("engine/") and (module / p).is_file()):
            text = (module / path).read_text(encoding="utf-8", errors="replace")
            if len(text) <= room:
                code.append(f"--- {path}\n{text}")
                room -= len(text)
        others = []
        for item in fix.get("files", []):
            if item["path"].startswith("tests/") and not (module / item["path"]).is_file():  # a limit may come from a new helper file
                others.append(f"new file {item['path']}\n{shortened(item['content'], 3000)}")
            elif not item["path"].startswith("tests/") and (module / item["path"]).is_file():
                before = (module / item["path"]).read_text(encoding="utf-8", errors="replace")
                others.append("\n".join(difflib.unified_diff(before.splitlines(), item["content"].splitlines(), item["path"], item["path"], lineterm="", n=1))[:3000])
        advised = self._criterion_advice(run_id)[0]
        cases = (known.get("test_plan") or {}).get("cases", [])
        named = checks.tests_of_cases(cases, dict.fromkeys((c["test"] for c in changes), ""))
        planned = [f"- {case['id']}: {case.get('description', '')}" for case in cases if named[case["id"]]]
        planned += filter(None, [self._worked_out(run, module, known, {c["test"] for c in changes})])
        # Three refusals in a row of the same right correction (live, 2026-12-27): the plan had asked for agreement to 1e-6
        # of two estimators that differ by definition, and the referee was not told where the number came from.
        rulings = [e.data for e in run.events if e.type == "tests.judged" and {c["test"] for c in changes} & set(e.data.get("unfair") or [])]
        refused = len(rulings)
        before_us = self._failed_before(run_id)
        old = sorted({c["test"] for c in changes} & before_us)
        since = self._code_since(run, module)
        context = lambda asked: "\n\n".join(part for part in [
            f"Acceptance criteria:\n{criteria}", "Real failures before the change, with the measured values:\n" + "\n".join(digest[:12]),
            *(shown[name][:JUDGED_CHARS] for name in asked),
            self._asked(run),
            "These tests failed already before this work began: " + ", ".join(old[:12]) if old else "",
            f"The Builder's explanation: {str(fix.get('notes', ''))[:900]}", f"Diagnosis it was given: {hint[:900]}" if hint else "",
            f"An earlier check of the criterion advised: {advised}" if advised else "", result.get("seeds", ""),
            "What the test plan asks of these tests:\n" + "\n".join(planned) if planned else "",
            (f"You refused {refused} earlier change(s) to these tests, and the module still misses the original limit. Do not repeat yourself: work out the value a "
             "correct implementation gives in this case, from the code and the numbers in the test. If it misses the original limit too, the limit was wrong and a new "
             "one of that order is fair; if it does not, name the exact line of the module that is wrong. What you said: "
             + " | ".join(str(ruling.get("reason", ""))[:400] for ruling in rulings[-3:])) if refused else "",
            "What the module's code changed since the user asked:\n" + since if since else "",
            "Changes to the module in the same repair:\n" + ("\n".join(others) or "(none)"),
            "Code under test (before the change):\n" + "\n".join(code) if code else "", "Reply in English with the JSON object described in your instructions."] if part)
        names, verdicts, artifact = list(shown), {}, {}
        for _ in range(2):  # thirty changed tests at once: most got no ruling, and "no ruling" kept them all (live, 2026-12-28)
            left = [name for name in names if name not in verdicts and name not in too_long]
            if not left:
                break
            self._emit(run_id, "agent.started", {"agent_id": "tester", "step": "test change review", "skills": [], "references": [],
                                                 "prompt_tokens_est": len(JUDGE_FORMAT) // 4})
            started = time.monotonic()
            try:
                response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                    run_id, "tester", JUDGE_FORMAT, ({"role": "user", "content": context(left)},),
                    metadata={"json": True, "tier": "strong", "key": "test_judgement", "project_id": run.project_id}))
                answer = parse_agent_reply(response).get("artifact") or {}
                self._emit(run_id, "agent.completed", {"agent_id": "tester", "step": "test change review", "usage": response.usage,
                                                       "latency_ms": int((time.monotonic() - started) * 1000), "attempts": 1})
                ruled = _verdicts(answer, left)
            except Exception as error:
                self._emit(run_id, "agent.completed", {"agent_id": "tester", "step": "test change review", "usage": {}, "latency_ms": int((time.monotonic() - started) * 1000),
                                                       "attempts": 1, "outcome": "unavailable", "error": str(error)[:200]})
                break
            verdicts |= ruled
            artifact = {"advice": " ".join(filter(None, (artifact.get("advice"), str(answer.get("advice") or "")))),
                        "criteria": [*(artifact.get("criteria") or []), *(answer.get("criteria") if isinstance(answer.get("criteria"), list) else [])]}
            if not ruled:
                break
        verdicts |= {name: {"reason": "the change is too long to rule on; change only the lines that are wrong"} for name in too_long}
        # A ruling that says the old value is wrong and the new test checks the same claim, and then "not fair", contradicts itself:
        # five of six rulings on one correct index did (audit, 2026-12-28), and the module could not get out.
        agrees = lambda v: v.get("fair") is True or ((v.get("old_expectation_holds"), v.get("new_expectation_right"), v.get("same_claim_checked")) == (False, True, True))
        for change in changes:
            ruled = verdicts.get(change["test"], {})
            if not agrees(ruled) and test_edits.as_worked_out(change["before"], change["after"], ruled.get("correct_value")):
                verdicts[change["test"]] = {"fair": True, "reason": f"The Tester works out {ruled['correct_value']}, which is what the test expects now."}
        unfair = [name for name in names if name in too_long or not agrees(verdicts.get(name, {}))]
        reason = "; ".join(f"{name}: {str(verdicts.get(name, {}).get('reason') or 'no ruling, so the original stands')[:300]}"
                           + (f" The right value here: {str(value)[:120]}." if name in unfair and (value := verdicts.get(name, {}).get("correct_value")) else "")
                           for name in (unfair or names))
        ruling = {"unfair": unfair, "paths": sorted({c["path"] for c in changes if c["test"] in unfair}), "reason": reason,
                  "advice": str(artifact.get("advice") or "")[:500] if unfair else "",
                  "fair": {**{name: why for name, why in approved.items() if name not in unfair},
                           **{name: str(verdicts[name].get("reason") or "")[:300] for name in names if name not in unfair}}}
        found_fair.update({key(c): ruling["fair"][c["test"]] for c in everything if c["test"] in ruling["fair"]})
        self._emit(run_id, "tests.judged", {"tests": [*names, *approved], **ruling})
        if not unfair:
            self._correct_estimates(run_id, known, artifact.get("criteria"), reason)
        return ruling

    def _correct_estimates(self, run_id: str, known: dict, changes, why: str) -> None:
        """A criterion whose own number was a wrong estimate reads right from here on, or the Tester's report and the next
        repair would hold the module to it again. A number the user gave is never moved here."""
        now = {c["id"]: c for c in known.get("task_spec", {}).get("acceptance_criteria", [])}
        moved = [c for c in changes if isinstance(c, dict) and str(c.get("statement") or "").strip() and c.get("criterion_id") in now
                 and "source" in now[c["criterion_id"]] and checks.binding_numbers(now[c["criterion_id"]]) <= checks.statement_numbers(str(c["statement"]))] if isinstance(changes, list) else []
        for change in moved:
            self.w.amend_criterion(run_id, change["criterion_id"], str(change["statement"])[:1000], why[:600], "tester")
        if moved:
            known["task_spec"] = self.w.artifacts(self.store.get(run_id))["task_spec"]

    def _keep_fixing(self, run_id: str, module: Path, known: dict, result: dict, file_set: dict, label: str,
                     allow_question: bool = False) -> tuple[dict, dict]:
        """Tests still failing after the repair rounds: diagnose why, then repair again with that diagnosis, up to
        AUTO_CONTINUES times, before the run is reported as failed. Not for a plot that is hard to read: the repair rounds were its chance. Stops early when the diagnosis says the request
        itself cannot be met as written (only the developer can change that)."""
        # A person who presses Keep going gets one more diagnosis, by the strong model and told what was tried: the same
        # three rounds from the start, four presses in a row, cost $2.40 and changed nothing (live, 2026-12-28).
        tried = self._tried(run_id)
        attempt, limit, seen, pending = 0, 1 if "(continued" in label else AUTO_CONTINUES, {failing_set(result)}, None
        while attempt < limit:
            attempt += 1
            if works(result) or result.get("question") or result.get("halted") or self._repairs_cost(run_id) >= REPAIR_USD or self._only_old_failures(run_id, result):
                break
            if result.get("partial"):  # the diagnosis must know what else the repairs broke
                result = self._whole(run_id, module, known, result, label)
                if result["passed"]:
                    break
            if allow_question and attempt == 1:
                # Only a criterion test still fails: if the threshold, not the code, is the problem, that is the developer's call.
                proposal = self._criterion_proposal(run_id, module, known, result)
                if proposal:
                    return {**result, "question": proposal}, file_set
            diagnosis, pending = pending or self._diagnose(run_id, module, known, result, label, tried=tried), None
            if diagnosis and diagnosis.get("ways") and "(continued" not in label and self._only_our_limits(run_id, module, known, result) and self._opens(module):
                # A number that we made up ourselves ("in 14 of 20 runs") is not worth half an hour of repairs, or a trick to reach it: the person decides (live, 2026-12-29).
                result = {**result, "diagnosed": True}
                break
            if diagnosis and diagnosis.get("at_fault") == "request":
                result = {**result, "diagnosed": True}
                break
            refusals = self._refusals(run_id)
            redesign = bool(diagnosis and diagnosis.get("at_fault") == "design")
            self._emit(run_id, "build.continued", {"after": label, "auto": True, "attempt": attempt, **({"redesign": True} if redesign else {})})
            hint = (f"Diagnosis of why the tests still fail after the earlier repairs: {diagnosis.get('cause', '')}\n"
                    f"Fix to apply: {diagnosis.get('fix', '')}" if diagnosis else
                    "The earlier repairs did not make the tests pass. Re-read the failing assertion and the code it calls, and fix the cause rather than the symptom.")
            if redesign:
                # More repairs of the same plan cannot pass: let the Builder correct what is measured, code and test together.
                hint += ("\nThe plan itself was wrong here, so you may change what the failing test measures and the code that computes it, "
                         "so that it shows the effect the user asked for (for example error against the clean held-out data instead of a "
                         "quantity that cannot have a minimum). Keep the numbers the acceptance criterion states and every seed; say in `notes` "
                         "what you measure now and why.")
            result, file_set = self._check_and_repair(run_id, module, known, file_set, f"{label} (self-fix {attempt})", hint=hint, result=result,
                                                      allow_question=allow_question, redesign=redesign)
            after = failing_set(result)
            if diagnosis:
                tried.append({**diagnosis, "refused": self._refusals(run_id) > refusals})
            if not result.get("passed") and not result.get("question") and not result.get("halted") and attempt == limit and limit < AUTO_CONTINUES_MAX:
                if after not in seen:
                    limit += 1  # still moving (a failure not seen before): one more diagnosis and repair
                else:
                    # Same failure: diagnose it now, told what was tried; a cause no earlier diagnosis named earns one more round.
                    pending = self._diagnose(run_id, module, known, result, label, tried=tried)
                    if pending and pending.get("at_fault") != "request" and new_hypothesis(pending, tried):
                        limit += 1
                    elif pending is not None:
                        result = {**result, "diagnosed": True}
            seen.add(after)
        if not result.get("passed") and not result.get("question") and result.get("partial"):
            # Before it is handed over: a test can fail alone and pass among the others.
            result = self._whole(run_id, module, known, result, label)
        return result, file_set

    def _only_our_limits(self, run_id: str, module: Path, known: dict, result: dict) -> bool:
        """Every test that still fails misses a limit that the agents chose, not the user."""
        run, failing = self.store.get(run_id), [t for t in result.get("tests") or [] if t.get("status") not in ("ok", "skipped", "expected failure")]
        sources = {path.relative_to(module).as_posix(): path.read_text(encoding="utf-8", errors="replace") for path in (module / "tests").rglob("*.py")}
        words = "\n".join([run.goal, *(m.content for m in run.messages if m.role == "user"), self._asked(run)])
        ours = {m["test"] for m in limits.near(failing, sources, known.get("task_spec") or {}, known.get("test_plan") or {}, words, far=True)}
        return bool(failing) and all(t["name"] in ours for t in failing)

    def _whole(self, run_id: str, module: Path, known: dict, result: dict, label: str) -> dict:
        """Every check, after rounds that only ran the tests that failed."""
        whole = {**self._without_tests(run_id, module, self._checked(module, known, run_id=run_id)), **{k: result[k] for k in ("diagnosed", "halted") if k in result}}
        self._emit(run_id, "build.checks", {"label": label, "round": MAX_REPAIRS, **_event(whole), "counts": _counts(whole.get("tests", []))})
        return whole

    def _refusals(self, run_id: str) -> int:
        return sum(e.type in ("build.repair_refused", "build.edit_refused") for e in self.store.get(run_id).events)

    def _tried(self, run_id: str) -> list[dict]:
        """The diagnoses made for this request so far, each with whether its fix was refused rather than applied: a fix that
        was never applied may well be the right one."""
        run = self.store.get(run_id)
        start, tried = self._work_start(run), []
        for event in run.events:
            if start is not None and event.sequence <= start.sequence:
                continue
            if event.type == "build.diagnosed" and event.data.get("available"):
                tried.append({**event.data, "refused": False})
            elif event.type in ("build.repair_refused", "build.edit_refused") and tried:
                tried[-1]["refused"] = True
        return tried[-6:]

    def _call_builder(self, run_id: str, label: str, context: str, known: dict, initial: bool, existing: set[str] | None = None,
                      messages: list | None = None, kind: str = "build") -> dict:
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("builder")
        composed = self.w.skills.compose(agent, tuple(known.get("task_spec", {}).get("tags", ())))
        system = f"{composed.text}\n\n{BUILD_FORMAT}\nThe `artifact` is a file_set with these fields (`?` = optional):\n{self.w.schemas.describe('file_set')}\n"
        design = known["design_spec"] if initial else None
        self._emit(run_id, "agent.started", {"agent_id": "builder", "step": label, "skills": list(composed.skills),
                                             "references": list(composed.references), "prompt_tokens_est": composed.tokens_est})
        msgs = list(messages or [{"role": "user", "content": context}])
        usage: dict = {}
        started = time.monotonic()
        kept: dict | None = None  # the first answer's files, when the repair only has to add what was missing
        attempt, limit, asked, wordy, good = 0, 2, [], 0, None  # `good`: an answer that passed, kept while its form is asked for
        last: tuple = ()  # the last answer with files that did not pass, and why
        # A file the person brought (their dataset) is in the plan and in the folder already: asked to write 12,708 rows again, two answers were
        # refused for it (live, 2026-12-28).
        brought = set(provided_files(run))
        wanted = {**design, "files": [f for f in design["files"] if f["path"] not in brought]} if design else design
        while True:
            attempt += 1
            try:
                response = self.w.providers[self.w._provider_id(run)].generate(
                    ModelRequest(run_id, "builder", system, tuple(msgs), metadata={"json": True, "tier": "strong" if wordy == 2 else agent.tier, **({"think": True} if wordy else {}), **({"purpose": repair_purpose(label)} if kind in ("repair", "visual") else {}), "key": f"file_set:{kind}", "project_id": run.project_id}))
                if parse_agent_reply(response)["artifact"] is None and salvage_files(response.text):  # one wrong bracket: its files are read one by one
                    _add_usage(usage, response.usage)
                    raise ProviderError(UNREADABLE_ANSWER, partial=response.text)
            except ProviderError as error:
                if good:
                    reply = good
                    break
                # Cut off at the output limit: keep every file that came through complete and ask only for the rest.
                slip = str(error) == UNREADABLE_ANSWER
                salvaged = salvage_files(error.partial) if slip or healing.CUT_OFF.search(str(error)) else []
                deleted = re.search(r'"delete"\s*:\s*\[([^\]]*)\]', error.partial) if slip else None
                have = {f["path"] for f in (kept or {}).get("files", [])}
                if not [f for f in salvaged if f["path"] not in have] or attempt >= SALVAGE_LIMIT:
                    if kept and design:
                        self._leave_data(run_id, self.module_dir(run), kept)
                    rest = usable.files(kept, [], wanted, existing) if kept and design else None
                    if rest is None:
                        if usage:  # paid for, though nothing came of it
                            self._emit(run_id, "agent.billed", {"agent_id": "builder", "step": label, "usage": usage, "outcome": "rejected"})
                        raise
                    reply = {"message": "My answer was cut off; what came through complete is written.", "summary": "Part of the files.", "artifact": rest}
                    break
                kept = self._merge_file_sets(kept or {"files": [], "notes": "(no notes)"}, {"files": salvaged, "delete": re.findall(r'"([^"]+)"', deleted[1]) if deleted else []})
                done = sorted(f["path"] for f in kept["files"])
                remaining = sorted({f["path"] for f in wanted["files"]} - set(done) - (existing or set())) if design else None
                if slip:  # it was written to its end, so it names every file it was to hold
                    remaining = sorted({*(remaining or []), *re.findall(r'"path"\s*:\s*"([^"\\]+)"', error.partial)} - set(done))
                self._emit(run_id, "build.salvaged", {"label": label, "attempt": attempt, "kept": done, "remaining": remaining})
                if remaining == []:
                    response = ModelResponse(text="", structured_output={"message": "The files are written.", "artifact": {"files": [], "notes": ""}})
                else:
                    limit = max(limit, attempt + 1)
                    msgs = [{"role": "user", "content": context + f"\n\nYour previous answer {'could not be read as the JSON object asked for' if slip else 'was cut off at the output limit'}. These files came through complete and are kept: "
                             + ", ".join(done) + ". Return the same JSON object with `files` holding ONLY "
                             + ("these remaining files: " + ", ".join(remaining) if remaining else "the files you had not written yet")
                             + " (complete content). Write compactly: short docstrings and comments. Do not repeat the kept files."}]
                    continue
            _add_usage(usage, response.usage)
            reply = parse_agent_reply(response)
            checks.strip_folder_prefix(reply["artifact"], Path(run.module_path).name if run.module_path else None)
            if good and not (isinstance(reply["artifact"], dict) and (reply["artifact"].get("files") or reply["artifact"].get("delete"))):
                reply = good
                break
            if kept is not None and isinstance(reply["artifact"], dict) and isinstance(reply["artifact"].get("files"), list):
                reply["artifact"] = self._merge_file_sets(kept, reply["artifact"])
            if isinstance(reply["artifact"], dict) and isinstance(reply["artifact"].get("files"), list):
                dropped = checks.drop_kit_files(reply["artifact"], self.module_dir(run), new=existing is None, 
                                                look=kind == "revision" or bool(checks.LOOKS & {f["path"] for f in (design or known.get("design_spec") or {}).get("files", [])}))
                if dropped:
                    self._emit(run_id, "artifact.tidied", {"agent_id": "builder", "name": "file_set", "changes": [f"{path}: the platform's own file, left as it is" for path in dropped]})
                if dropped and not wordy and not reply["artifact"]["files"] and not reply["artifact"].get("delete"):
                    wordy, limit = 1, max(limit, attempt + 1)
                    msgs = msgs + [{"role": "assistant", "content": response.text}, {"role": "user", "content": f"{', '.join(dropped)} is the platform's own file, the same in every "
                                   "module, so it stays as it is and nothing in the module changed. Make the change in the module's own files instead: the page in templates/index.html or "
                                   f"templates/fragment/, a plot or control in its file under tabs/, a calculation under engine/.{LOOK}\nReturn the same JSON object with those files, complete."}]
                    continue
            if kind == "revision" and (reply["message"] or "").strip() and not (reply["artifact"] or {}).get("files") and not (reply["artifact"] or {}).get("delete"):
                only_asked = "answer only" in str((reply["artifact"] or {}).get("notes", "")).lower()
                if wordy < 2 and not only_asked:
                    # "I added a day slider and a Play button", with no file at all, was taken for the answer to a question: the person read that it was
                    # done, then that nothing had changed. Asked again, it promised to write the files "next" (live, 2026-12-28). Only the Builder knows
                    # which of the two it was; the second time the stronger model does it.
                    wordy, limit = wordy + 1, max(limit, attempt + 1)
                    msgs = msgs + [{"role": "assistant", "content": response.text}, {"role": "user", "content": "Your answer holds no files, so nothing in the module "
                                   "changes, and there is no later turn. If the user asked for any change, make it now: return the JSON object with the complete content of "
                                   "every file that changes. Only if they asked a question and nothing else: return your answer with `files` empty and `notes` \"answer only\"."}]
                    continue
                if not only_asked:  # said, not done: the person never reads the claim
                    reply["message"] = "I did not make this change: nothing in the module is different."
                reply["artifact"] = {"files": [], "notes": "(answered)" if only_asked else NOT_DONE}
                break
            if kind in ("finish", "visual", "tests", "repair") and kept is None and reply["message"] != response.text.strip() \
                    and (reply["artifact"] is None or (isinstance(reply["artifact"], dict) and not reply["artifact"].get("files") and set(reply["artifact"]) <= {"files", "notes", "unfinished", "delete"})):
                reply["artifact"] = {**(reply["artifact"] or {}), "files": []}  # an answer in the right form without files; prose is asked for again
            stays, named = self._leave_data(run_id, self.module_dir(run), reply["artifact"])
            if named and kind in ("build", "revision"):  # "plot mine.csv" names it too, and then the person did not mean this
                reply["message"] += f" I changed what is in your own data ({', '.join(named)}), because your request names it: look at it under Files."
            if stays and existing is not None and kind in ("build", "revision"):
                short = all((self.module_dir(run) / path).stat().st_size <= SHOWN_OF_DATA for path in stays)
                reply["message"] += f" I left your own data as it is ({', '.join(stays)}). To change it, edit it under Files{', or name the file here' if short else ''}."
            if isinstance(reply["artifact"], dict) and reply["artifact"].get("files") == [] and not reply["artifact"].get("delete") \
                    and (kind in ("finish", "visual", "tests", "repair") or (stays and kind == "revision")):
                # "It is there already" is an answer. It was refused for holding no file and paid for six times (audit, 2026-12-29).
                said = reply["artifact"].get("unfinished")
                reply["artifact"] = {"files": [], "notes": str(reply["artifact"].get("notes") or "").strip() or reply["message"] or "(no notes)",
                                     "unfinished": [t.strip()[:400] for t in said if isinstance(t, str) and len(t.strip()) > 8][:8] if isinstance(said, list) else []}
                break
            errors = self._validate_file_set(reply["artifact"], wanted, existing)
            if not errors and run.kind == "module":
                errors = checks.check_kit_usage(reply["artifact"])
            if errors and good:  # the second answer is worse: the first one passed
                reply = good
                break
            if not errors and not asked:
                # Asked once, for these files only, and what comes back is taken as it is: a module that works is never refused for its form.
                asked = self._not_there(run_id, reply["artifact"], kind in ("build", "revision"))
                if kind in ("build", "revision"):
                    asked += checks.science_in_tabs(reply["artifact"], self.module_dir(run)) + (checks.tabs_without_panel(reply["artifact"]) if run.kind == "module" and kind == "build" else [])
                    asked += [f"{path}: the approved plan has no such tab. When it shows what a planned tab shows, put what is new into that tab, name this file in "
                              "`delete` and take it out of the files that use it. Keep it only if the user asked for it" for path in checks.unplanned_tabs(reply["artifact"], design, existing)] if design else []
                    asked += checks.untested_cases(reply["artifact"], known.get("test_plan"), run.kind == "feature") + checks.wrong_numbers(reply["artifact"], known.get("test_plan")) if design else []
                if asked:
                    self._emit(run_id, "artifact.rejected", {"agent_id": "builder", "name": "file_set", "attempt": attempt, "errors": asked[:8]})
                    good = {**reply, "artifact": {**reply["artifact"], "files": list(reply["artifact"]["files"])}}
                    kept, limit = reply["artifact"], max(limit, attempt + 1)
                    msgs = msgs + [{"role": "assistant", "content": response.text},
                                   {"role": "user", "content": "Your files are kept. Write only these again:\n- " + "\n- ".join(asked[:20]) + "\nReturn the same JSON object with `files` holding ONLY "
                                    "the files that change (complete content, same functions, controls and actions, so that the tests still fit); do not repeat the others."}]
                    continue
            if not errors:
                break
            self._emit(run_id, "artifact.rejected", {"agent_id": "builder", "name": "file_set", "attempt": attempt, "errors": errors[:8],
                                                     **({"reply_head": response.text[:300]} if reply["artifact"] is None else {})})
            broken = {e.split(", line ")[0] for e in errors if UNREADABLE in e}
            if broken and all(UNREADABLE in e for e in errors) and isinstance(reply["artifact"], dict) and kind in ("build", "revision"):
                if attempt >= limit:
                    break  # written as it is: the checks name the line, and the repair with tools corrects it
                # The other files are good: a whole new answer would put a different file at risk each time.
                kept = {**reply["artifact"], "files": [f for f in reply["artifact"]["files"] if f["path"] not in broken]}
                msgs += [{"role": "assistant", "content": response.text},
                         {"role": "user", "content": "Your other files are kept, but Python cannot read these:\n- " + "\n- ".join(errors[:8]) + "\nReturn the same JSON object "
                          "with `files` holding ONLY these files (complete content); do not repeat the others."}]
                continue
            if isinstance(reply["artifact"], dict) and reply["artifact"].get("files") or not last:
                last = reply["artifact"], errors  # an answer without files does not lose the one before it
            rest = usable.files(*last, wanted, existing) if attempt >= limit and kind in ("build", "revision") else None
            if rest:
                if rest["unfinished"]:
                    self._emit(run_id, "artifact.tidied", {"agent_id": "builder", "name": "file_set", "changes": [f"accepted with this open: {text}" for text in rest["unfinished"]][:12]})
                reply["artifact"] = rest
                break
            if attempt >= limit:
                self._emit(run_id, "agent.billed", {"agent_id": "builder", "step": label, "usage": usage, "outcome": "rejected"})
                raise ArtifactRejected(f"file_set rejected after repair: {'; '.join(errors[:3])}")
            missing = [e.split(": ", 1)[1] for e in errors if e.startswith("design file not written: ")]
            if missing and len(missing) == len(errors) and isinstance(reply["artifact"], dict):
                # Rewriting a whole large file set drops a different file each time: keep what was written, ask only for the rest.
                kept = reply["artifact"]
                msgs += [{"role": "assistant", "content": response.text},
                         {"role": "user", "content": "Your files are kept, but these designed files are missing: " + ", ".join(missing[:12])
                          + ". Return the same JSON object with `files` holding ONLY these missing files (complete content); "
                            "do not repeat the files you already wrote."}]
                continue
            msgs += [{"role": "assistant", "content": response.text},
                     {"role": "user", "content": "The file_set failed these checks. Return the full corrected JSON object.\n- " + "\n- ".join(errors[:8])}]
        if run.kind == "module" and kind != "revision":  # a change request may ask for a fixed size; an uploaded module keeps its style
            widened = checks.stretch_layout(reply["artifact"])
            if widened:
                self._emit(run_id, "artifact.tidied", {"agent_id": "builder", "name": "file_set", "changes": [f"{path}: plots fill the page width" for path in widened]})
        if design and (more := checks.unplanned_tabs(reply["artifact"], design, existing)):
            reply["message"] += f" The plan does not have {', '.join(more)}: look whether you want it, or ask me to take it out."
        pages = checks.tidy_pages(reply["artifact"])
        if pages:
            self._emit(run_id, "artifact.tidied", {"agent_id": "builder", "name": "file_set", "changes": [f"{path}: powers and prices written as text" for path in pages]})
        if run.kind in ("module", "feature") and reply["artifact"]["files"]:  # a change made in chat adds no parts, but may rewrite the page that lists them
            registered = checks.register_parts(reply["artifact"], known.get("ui_spec") if kind != "revision" else None, self.module_dir(run))
            if registered:
                self._emit(run_id, "artifact.tidied", {"agent_id": "builder", "name": "file_set", "changes": registered[:12]})
        run = self.store.get(run_id)
        run.append_message(Message.create("agent", reply["message"], agent_id="builder"))
        run.append_event("agent.completed", {"agent_id": "builder", "step": label, "latency_ms": int((time.monotonic() - started) * 1000),
                                             "usage": usage, "attempts": attempt})
        run.append_event("handoff.returned", {"from": "builder", "to": MANAGER, "summary": reply["summary"]})
        self.store.save(run)
        return reply["artifact"]

    @staticmethod
    def _merge_file_sets(first: dict, second: dict) -> dict:
        """The first answer's files plus the repair's (a repaired path replaces the first version)."""
        files = {f["path"]: f for f in first.get("files", []) if isinstance(f, dict) and "path" in f and f["path"] not in (second.get("delete") or [])}
        files.update({f["path"]: f for f in second.get("files", []) if isinstance(f, dict) and "path" in f})
        merged = {**first, **{k: v for k, v in second.items() if k not in ("files", "delete")}, "files": list(files.values())}
        delete = list(dict.fromkeys(list(first.get("delete", []) or []) + list(second.get("delete", []) or [])))
        if delete:
            merged["delete"] = delete
        if not str(merged.get("notes", "")).strip():
            merged["notes"] = first.get("notes", "")
        return merged

    def _made_here(self, run: RunRecord) -> set[str]:
        """The files of this module that agents made, in any of its runs, and nobody edited by hand since. A person's file stays theirs when
        the Builder has added to it."""
        runs = [r for r in self.store.list() if r.project_id == run.project_id] if run.project_id else [run]
        made: set[str] = set()
        for event in sorted((e for r in runs for e in r.events if e.type in ("build.files_written", "file.edited")), key=lambda e: e.created_at):
            if event.type == "file.edited":
                made.discard(event.data.get("path"))
            else:
                made |= {*(event.data.get("files") or []), *(event.data.get("scaffolded") or [])} - set(event.data.get("brought") or [])
        return made

    def _leave_data(self, run_id: str, module: Path, file_set) -> tuple[list[str], list[str]]:
        """What a person brought stays as it is, whatever its size and type. In the first build all of it does (requirements.txt may gain the
        packages the module needs). Later the Builder may add to such a file, and change what is in it when the person names the file. A long
        table is never written again: the Builder was shown only how it begins. Returns the files taken out of the answer, and those it
        changes because the person named them."""
        if not isinstance(file_set, dict):
            return [], []
        run = self.store.get(run_id)
        start, brought = self._work_start(run), {path.lower() for path in provided_files(run)}  # readme.md is README.md on Windows and a Mac
        first = run.kind == "module" and (start is None or start.type == "plan.approved")
        asked = "" if first or start is None else " ".join([str(start.data.get("request") or run.goal), *delivery.notes(run)]).lower()
        planned = {f["path"] for f in (self.w.artifacts(run).get("design_spec") or {}).get("files", [])}
        written = {str(f.get("path")): f.get("content") for f in file_set.get("files") or [] if isinstance(f, dict)} if isinstance(file_set.get("files"), list) else {}
        written.update({str(path): None for path in file_set.get("delete") or []} if isinstance(file_set.get("delete"), list) else {})
        made: set[str] | None = None
        named: list[str] = []

        def theirs(path: str, new) -> bool:
            nonlocal made
            suffix = Path(path).suffix.lower()
            if not checks.safe_relative_path(path) or not (module / path).is_file():
                return False
            if suffix in DATA_FILES and new is not None and (module / path).stat().st_size > SHOWN_OF_DATA:
                return True
            data = suffix not in CODE_FILES and path not in checks.PLATFORM_FILES
            if not (path.lower() in brought and (data or path not in planned)) and not (data and (path.lower().startswith("data/") or suffix in DATA_FILES)):
                return False
            made = {name.lower() for name in self._made_here(run)} if made is None else made
            if path.lower() in made:
                return False
            if (not first or path == "requirements.txt") and isinstance(new, str) and _keeps_all((module / path).read_text(encoding="utf-8", errors="replace"), new):
                return False
            if re.search(rf"(?<![\w.-]){re.escape(Path(path).name.lower())}(?!\w)", asked):  # "data.csv" does not name a.csv
                named.append(path)
                return False
            return True

        kept = [path for path, new in written.items() if theirs(path, new)]
        if kept:
            file_set["files"] = [f for f in file_set.get("files") or [] if not (isinstance(f, dict) and f.get("path") in kept)]
            if file_set.get("delete"):
                file_set["delete"] = [path for path in file_set["delete"] if path not in kept]
            self._emit(run_id, "artifact.tidied", {"agent_id": "builder", "name": "file_set", "changes": [f"{path}: your data, left as it is" for path in kept]})
        return kept, named

    def _not_there(self, run_id: str, file_set: dict, whole: bool) -> list[str]:
        """What reading the files shows before anything runs: names that do not exist and, in a `whole` piece of work, parts that
        are not connected and pages in another language. What the module had before this answer is not the answer's."""
        run = self.store.get(run_id)
        module = self.module_dir(run)
        found = [end["text"] for end in static_pass.slips(file_set, module, layout.python_for(module))]
        if whole:
            found += [loose_ends.line(end) for end in loose_ends.added(loose_ends.find(module), module, file_set)]
            before = self._pages_abroad(module)
            found += [f"{path}: write the text in English" for path in checks.foreign_pages({f["path"]: f["content"] for f in file_set["files"]}) if path not in before]
        return found

    @staticmethod
    def _pages_abroad(module: Path) -> list[str]:
        return checks.foreign_pages({p.relative_to(module).as_posix(): p.read_text(encoding="utf-8", errors="replace") for p in (module / "templates").rglob("*.html")})

    def _still_foreign(self, run_id: str, module: Path) -> list[dict]:
        """Open points for the pages this work left in another language, asked for once already."""
        before = self._foreign.pop(run_id, None)
        return [{"test": "", "says": f"The page {path} is not written in English.", "before": False} for path in self._pages_abroad(module)
                if before is not None and path not in before]

    def _validate_file_set(self, artifact, design, existing) -> list[str]:
        if not isinstance(artifact, dict):
            return ["artifact: a file_set object is required"]
        if not isinstance(artifact.get("notes"), str) or len(artifact["notes"].strip()) < 3:
            # notes are for the human; a missing or terse one is not worth a repair round (a live feature lost one to "too short")
            artifact["notes"] = (artifact.get("notes") or "").strip() if isinstance(artifact.get("notes"), str) else ""
            artifact["notes"] = artifact["notes"] if len(artifact["notes"]) >= 3 else "(no notes)"
        said = artifact.get("unfinished")
        said = [said] if isinstance(said, str) else said if isinstance(said, list) else []
        artifact["unfinished"] = [t.strip()[:400] for t in said if isinstance(t, str) and len(t.strip()) > 8][:8]  # not "none" or "[]"
        errors = self.w.schemas.validate("file_set", artifact)
        if not errors:
            # Told to take a part out, the Builder may send its files back empty (live, 2026-12-28): that says delete.
            emptied = [f["path"] for f in artifact["files"] if not f["content"].strip() and f["path"] in (existing or ()) and not f["path"].endswith("__init__.py")]
            if emptied and len(emptied) < len(artifact["files"]):
                artifact["files"] = [f for f in artifact["files"] if f["path"] not in emptied]
                artifact["delete"] = list(dict.fromkeys([*(artifact.get("delete") or []), *emptied]))
            # A file to delete that is not there is gone already: nothing to send the whole answer back for (live twice, 2026-12-28).
            if existing is not None and artifact.get("delete"):
                artifact["delete"] = [path for path in artifact["delete"] if path in existing]
            # A hidden placeholder (data/.gitkeep) is harmless noise: drop it instead of rejecting the whole file set.
            artifact["files"] = [f for f in artifact["files"] if not checks.hidden_placeholder(f["path"])]
            if not artifact["files"]:
                return ["files: no module files left after dropping hidden placeholder files"]
        return errors or checks.check_file_set(artifact, design, existing)

    def _apply(self, run_id: str, module: Path, file_set: dict, label: str) -> None:
        kit = design_kit.newer_theme(module)
        if kit and "module_theme.py" not in {item["path"] for item in file_set["files"]} and checks.uses_new_names(file_set, module / "module_theme.py", kit):
            # Its code uses what only the present kit has, and nobody edited the module's earlier one.
            file_set["files"].append({"path": "module_theme.py", "content": kit})
        touched = [item["path"] for item in file_set["files"]] + list(file_set.get("delete", [])) + ["flask_app.py", "command.txt", *design_kit.KIT_FILES]
        if not module.is_dir():
            raise ModuleChanged(f"The module folder is missing: {module}. Put it back, then keep going.")
        seen = self._shown.pop(run_id, None)
        stale = shared_files.changed(module, seen, shared_files.touched(file_set)) if seen is not None else []
        if stale:
            self._emit(run_id, "module.changed_during_run", {"step": label, "files": stale, "asked_again": False})
            raise ModuleChanged(shared_files.stopped(stale))
        run = self.store.get(run_id)
        there = [item["path"] for item in file_set["files"] if Path(item["path"]).suffix not in CODE_FILES and (module / item["path"]).is_file()]
        brought = sorted(set(there) - self._made_here(run)) if there else []
        snapshots = (self._change_snapshot(run), self._step_snapshot(run))  # either is a no-op when not begun
        for snapshot in snapshots:
            snapshot.record(module, touched)
        for item in file_set["files"]:
            target = module / item["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item["content"], encoding="utf-8", newline="\n")  # LF on Windows too: teammates share these files
        for path in file_set.get("delete", []):
            (module / path).unlink(missing_ok=True)
        scaffolded = layout.scaffold(module)
        for snapshot in snapshots:
            snapshot.wrote(module, touched)
        # A later answer settles what an earlier one named by writing that file; saying nothing about it does not.
        written = {item["path"] for item in file_set["files"]}
        self._left[run_id] = list(dict.fromkeys([text for text in self._left.get(run_id, []) if not any(path in text for path in written)]
                                                + (file_set.get("unfinished") or [])))
        self._emit(run_id, "build.files_written", {"label": label, "files": [f["path"] for f in file_set["files"]],
                                                    "deleted": file_set.get("delete", []), "scaffolded": scaffolded, "notes": file_set["notes"],
                                                    **({"brought": brought} if brought else {}),
                                                    **({"unfinished": file_set["unfinished"]} if file_set.get("unfinished") else {})})

    def _check_and_repair(self, run_id: str, module: Path, known: dict, file_set: dict, label: str,
                          allow_question: bool = False, hint: str = "", result: dict | None = None,
                          redesign: bool = False, settled: set[str] = frozenset()) -> tuple[dict, dict]:
        """`settled`: tests that were failing when this step began and are not its concern."""
        check = lambda *earlier: self._without_tests(run_id, module, self._checked(module, known, *earlier, run_id=run_id))
        self._stage(run_id, RunStage.QA, f"{label}: running tests")
        result = result if result is not None else check()
        asked, excused = False, set()  # excused: failing tests the Tester agreed to see changed or removed
        for round_number in range(0, MAX_REPAIRS + 1):
            self._emit(run_id, "build.checks", {"label": label, "round": round_number, **_event(result), "counts": _counts(result.get("tests", []))})
            if round_number == 0 and not result["passed"]:
                ruled, reachable = self._limits_first(run_id, module, known, file_set, result, label)
                hint = "\n\n".join(filter(None, (hint, reachable)))
                if ruled:
                    result = check(result)
                    self._emit(run_id, "build.checks", {"label": label, "round": round_number, **_event(result), "counts": _counts(result.get("tests", []))})
            if result["passed"] or (settled and self._no_worse(result, settled)):
                break
            # After at least one honest repair, a failure that is only a criterion threshold goes to the human.
            if allow_question and not asked and round_number >= 1:
                asked = True
                proposal = self._criterion_proposal(run_id, module, known, result)
                if proposal:
                    return {**result, "question": proposal}, file_set
            if round_number == MAX_REPAIRS or self._repairs_cost(run_id) >= REPAIR_USD:
                break
            if (round_number or (works(result) and not self._sent_back(run_id))) and self._only_old_failures(run_id, result):
                break  # a plot that was hard to read before is listed: repairing it unasked changes what nobody asked about
            self._stage(run_id, RunStage.REPAIR, f"{label}: repair round {round_number + 1}")
            existing = {f["path"] for f in self.list_files(self.store.get(run_id))}
            before = self._failed_before(run_id)
            asked_for = self._asked(self.store.get(run_id))
            context = (self._design_context(self.store.get(run_id), known, condensed=True) + (f"\n\n{asked_for}" if asked_for else "")
                       + f"\n\nThe module's automated checks failed. Real output (tail):\n{result['output']}\n\n{page(result)}{self._comes_and_goes(module, result)}{self._slow_note(run_id, module, result)}Relevant files:\n"
                       + self._repair_files(module, existing, result["output"] + "\n" + " ".join(f"tests/{str(t.get('where', '')).split('.')[0]}.py" for t in result.get("tests") or []
                                                                                                  if t.get("status") in ("FAIL", "ERROR", "timeout")), {f["path"] for f in file_set["files"]})
                       + self._same_failure_note(run_id, result["output"])
                       + (f"\n\nWhat the plan expects in these tests, worked out by code:\n{numbers}" if (numbers := self._worked_out(self.store.get(run_id), module, known, set().union(*failing_names(result)))) else "")
                       + (f"\n\n{hint}" if hint else "")
                       + (f"\n\nA stronger reader checked whether the criterion can be met as written, and says it can: {advice}"
                          if (advice := self._criterion_advice(run_id)[0]) else "")
                       + (f"\n\nThese tests failed already before this work began, most likely because an earlier change replaced what they expect: "
                          f"{', '.join(sorted(before)[:12])}." if before else ""))
            task = ("\n\nYour task: fix the cause of the failure with the smallest edit; return only the files you change (complete content). If a test is wrong because it contradicts the design, or checks the result of an action it never performs (asserts that a model was trained without calling the Train handler), fix the test so it performs the action; never weaken what it asserts about the science, and never change a criterion test's seed, threshold, sample size or inputs to make it pass. Reply in English with the JSON object described in your instructions.")
            try:
                if self._can_work(run_id):
                    fix = self._work(run_id, f"{label} repair {round_number + 1}", context, known, module, result, hint, redesign, hard=round_number > 0)
                else:
                    fix = self._builder(run_id, f"{label} repair {round_number + 1}", context + task, known, initial=False, existing=existing, kind="repair")
            except Exception as error:
                self._emit(run_id, "build.repair_skipped", {"label": label, "round": round_number + 1, "error": str(error)[:400]})
                if not healing.retryable(error):
                    if not isinstance(error, ProviderError):
                        raise
                    return {**result, "halted": error}, file_set  # a spent budget, a refused key: what opens is handed over as it is
                continue  # a repair answer that never passed its checks loses this round only; the next round starts fresh
            # Moving a criterion test's seed or threshold until it passes is not a fix (a live SEIR run swapped seed 42
            # for 0): refuse it, and let the developer decide on the threshold when the Builder thinks it is the problem.
            # Only the tests that do so are refused; the rest of the repair is kept, and its test edits go to the Tester.
            worked, ruling = fix.pop("worked", False), fix.pop("ruling", None)
            if not worked and not fix["files"] and not fix.get("delete"):
                self._emit(run_id, "build.repair_skipped", {"label": label, "round": round_number + 1, "error": f"the Builder changed nothing: {fix['notes']}"[:400]})
                hint = "\n\n".join(part for part in (hint, "Your last answer changed no file, and the checks above still fail.") if part)
                continue
            moved = {} if ruling else self._moved_limits(run_id, module, known, result, fix, redesign)
            if moved:
                fix = self._without(module, result, fix, set(moved), set(moved))
            if not ruling and (fix["files"] or fix.get("delete")):
                ruling = self._judge_tests(run_id, module, known, result, fix, hint, every=worked)
            unfair = ruling["unfair"] if ruling else []
            if moved or unfair:
                if unfair:
                    fix = self._without(module, result, fix, {*moved, *unfair}, set(ruling["paths"]), fair=set(ruling["fair"]))
                kept, names = fix["files"], [*moved, *unfair]
                reason = "; ".join([*(f"{name}: {why}" for name, why in moved.items()), *([ruling["reason"]] if unfair else [])])
                self._emit(run_id, "build.repair_refused", {"label": label, "round": round_number + 1, "tests": names, "reason": reason,
                                                            **({"kept": [f["path"] for f in kept]} if kept else {})})
                if not kept and allow_question and not asked:
                    asked = True
                    proposal = self._criterion_proposal(run_id, module, known, result)
                    if proposal:
                        return {**result, "question": proposal}, file_set
                hint = "\n\n".join(part for part in (hint, _refusal(moved, ruling if unfair else None, redesign)) if part)
                if not kept:
                    continue
            if ruling:  # only what is really written: an approved edit in a file that was left out changed nothing
                excused |= set(ruling["fair"]) & {c["test"] for c in self._test_changes(module, result, fix)}
            self._record_test_changes(run_id, module, fix, f"{label} repair {round_number + 1}")
            try:
                self._apply(run_id, module, fix, f"{label} repair {round_number + 1}")
            except ModuleChanged as error:  # changed while the repair was judged: the next round reads the new files
                self._emit(run_id, "build.repair_skipped", {"label": label, "round": round_number + 1, "error": str(error)[:400]})
                self._stage(run_id, RunStage.QA, f"{label}: re-running tests")
                result = check()
                continue
            self._stage(run_id, RunStage.QA, f"{label}: re-running tests")
            result = check(result, excused)
            file_set = {"files": file_set["files"] + fix["files"], "notes": fix["notes"]}
        return result, file_set

    def _worked_out(self, run: RunRecord, module: Path, known: dict, names: set[str]) -> str:
        """The numbers the plan expects in these tests. Only in tests this build or feature wrote: a feature's case T1 is not the T1 of the module
        it extends, and after a change in chat the plan's number may be the old one."""
        start = self._work_start(run)
        if start is not None and start.type == "revision.requested":
            return ""
        return checks.worked_out(known.get("test_plan"), self._own_tests(run, module, names))

    def _own_tests(self, run: RunRecord, module: Path, names: set[str]) -> set[str]:
        """Those of these tests that this build or feature wrote."""
        written = {path for e in run.events if e.type == "build.files_written" for path in e.data.get("files") or [] if path.startswith("tests/") and (module / path).is_file()}
        own = names & set().union(*(test_edits.test_names((module / path).read_text(encoding="utf-8", errors="replace")) for path in written))
        if own and (before := self._change_snapshot(run)).active:
            own -= test_edits.module_tests(before.folder / "files")
        return own

    def _limits_first(self, run_id: str, module: Path, known: dict, file_set: dict, result: dict, label: str) -> tuple[bool, str]:
        """Before anything is repaired: new tests that miss a limit by a little, where the limit is our own guess, go to the Tester. Where no
        correct implementation meets it, the limit is corrected in test and criterion in one step; where one does, the repair is told what
        is wrong. Asked once for each test. Returns (whether a test was corrected, what the repair should know)."""
        run = self.store.get(run_id)
        asked = {name for e in run.events if e.type == "limits.checked" for name in e.data["tests"]} | self._failed_before(run_id)
        # A test from before this step met its limit then, so the limit can be met.
        for snapshot in (self._change_snapshot(run), self._step_snapshot(run)):
            asked |= test_edits.module_tests(snapshot.folder / "files") if snapshot.active else set()
        sources = {path: (module / path).read_text(encoding="utf-8", errors="replace") for path in dict.fromkeys(f["path"] for f in file_set.get("files", []))
                   if path.startswith("tests/") and path.endswith(".py") and (module / path).is_file()}
        words = "\n".join([run.goal, *(m.content for m in run.messages if m.role == "user"), self._asked(run)])
        missed = [m for m in limits.near(result.get("tests") or [], sources, known.get("task_spec") or {}, known.get("test_plan") or {}, words) if m["test"] not in asked][:8]
        if not missed or self._repairs_cost(run_id) >= REPAIR_USD:
            return False, ""
        code = "\n".join(f"--- {path}\n{(module / path).read_text(encoding='utf-8', errors='replace')}" for path in sorted(related_files(module, {m["path"] for m in missed}, depth=1))
                         if path.startswith("engine/") and (module / path).is_file())[:20_000]
        criteria = "\n".join(f"- {c['id']}: {c.get('statement', '')}" for c in (known.get("task_spec") or {}).get("acceptance_criteria", []))
        context = "\n\n".join([f"Acceptance criteria:\n{criteria}", *(
            f"Test {m['test']}: it measures {m['measured']:g} and may be {'no less' if m['kind'] == 'greater' else 'no more'} than {m['limit']:g}\n{checks.test_functions(sources[m['path']])[m['test']][0][:4_000]}" for m in missed),
            f"Code under test:\n{code}", "Reply in English with the JSON object described in your instructions."])
        self._emit(run_id, "agent.started", {"agent_id": "tester", "step": "test change review", "skills": [], "references": [], "prompt_tokens_est": len(LIMIT_FORMAT) // 4})
        started, usage, answer = time.monotonic(), {}, {}
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "tester", LIMIT_FORMAT, ({"role": "user", "content": context},),
                metadata={"json": True, "tier": "strong", "key": "limit_judgement", "project_id": run.project_id}))
            usage, answer = response.usage, parse_agent_reply(response).get("artifact") or {}
        except Exception:  # a help: without it the repair goes on as before
            pass
        self._emit(run_id, "agent.completed", {"agent_id": "tester", "step": "test change review", "usage": usage, "attempts": 1,
                                               "latency_ms": int((time.monotonic() - started) * 1000)})
        verdicts, corrected, reachable = _verdicts(answer, [m["test"] for m in missed]) if isinstance(answer, dict) else {}, {}, []
        now = dict(sources)
        for miss in missed:
            verdict = verdicts.get(miss["test"], {})
            reason, right = str(verdict.get("reason") or "")[:400], verdict.get("right_limit")
            new = limits.moved(now[miss["path"]], miss, right) if verdict.get("holds") is False else None
            if new is not None:
                now[miss["path"]], corrected[miss["test"]] = new, f"{miss['limit']:g} was our guess; {right:g} is right here. {reason}"
            elif reason:
                reachable.append(f"- {miss['test']}: {'the limit can be met' if verdict.get('holds') is not False else 'the limit cannot be met as it is'}. {reason}")
        # A person may have changed a test file while the Tester was asked: theirs stays, and the repair reads it.
        moved = {path for path, text in sources.items() if not (module / path).is_file() or (module / path).read_text(encoding="utf-8", errors="replace") != text}
        now = {path: text for path, text in now.items() if path not in moved}
        corrected = {test: why for test, why in corrected.items() if next(m["path"] for m in missed if m["test"] == test) not in moved}
        self._emit(run_id, "limits.checked", {"tests": [m["test"] for m in missed], "corrected": corrected})
        if corrected:
            fix = {"files": [{"path": path, "content": text} for path, text in now.items() if text != sources[path]], "notes": "Limits that were guessed too tight are corrected."}
            self._record_test_changes(run_id, module, fix, f"{label}: limits")
            self._emit(run_id, "tests.judged", {"tests": list(corrected), "unfair": [], "paths": [], "reason": "", "advice": "", "fair": corrected})
            self._apply(run_id, module, fix, f"{label}: limits")
            self._correct_estimates(run_id, known, answer.get("criteria"), "; ".join(corrected.values()))
        return bool(corrected), "The Tester looked at the tests that miss their limit by a little:\n" + "\n".join(reachable) if reachable else ""

    def _without(self, module: Path, result: dict, fix: dict, refused: set[str], paths: set[str], fair: set[str] | None = None) -> dict:
        """A repair without the `refused` tests, and without what no one ruled on that came with them. `paths`: files refused
        as a whole when none of their tests is named. `fair`: the changes the Tester agreed to; None before it has ruled, when
        the edits to failing tests stay for it to see.

        In a test file every other changed test goes back to what it was, so a right correction next to a refused one stays
        and a passing test loosened beside it does not come along (review, 2026-12-28)."""
        failing, unloaded = failing_names(result)
        text = lambda path: (module / path).read_text(encoding="utf-8", errors="replace")
        kept, left_out = [], set()
        for item in fix["files"]:
            path, content = item["path"], item["content"]
            if not path.startswith("tests/"):
                kept.append(item)
                continue
            exists, script = (module / path).is_file(), path.endswith(".py")
            before = text(path) if exists else ""
            known, now = test_edits.test_names(before) if script else set(), test_edits.test_names(content) if script else set()
            if exists and script and now and known and not (now - known) & refused and not (path in paths and not refused & known):
                changed = {c["test"] for c in test_edits.changed_tests(before, content, None)}
                approved = fair if fair is not None else known if Path(path).stem in unloaded else failing
                content = test_edits.put_back(before, content, (changed - approved) | (refused & known), whole=fair is not None)
            elif (exists and not script) or path in paths or now & refused:  # expected values in a data file, a copy of the refused test
                content = None
            if content is None or (exists and test_edits.same(before, content)):
                left_out |= {path} if content is None else set()
                continue
            kept.append({**item, "content": content})
        agreed = {(c["test"], c["after"]) for c in self._test_changes(module, result, fix) if c["test"] in fair} if fair else set()
        while fair is not None:  # what is left must still be what was approved: a test may have moved to a file that is out
            broken = {c["path"] for c in self._test_changes(module, result, {"files": kept}) if (c["test"], c["after"]) not in agreed}
            broken |= {f["path"] for f in kept if f["path"].startswith("tests/") and any(_imports(f["content"], path) for path in left_out)}
            if not broken:
                break
            left_out |= broken
            kept = [f for f in kept if f["path"] not in broken]
        return {**fix, "files": kept, "delete": [p for p in fix.get("delete") or [] if not p.startswith("tests/")]}

    # -- what repairs did to the tests ---------------------------------------

    def _test_records(self, run: RunRecord) -> Path:
        """Where the repairs of this build, or of this change, keep their test diffs and the tests as they were before them."""
        start = self._work_start(run)
        name = f"revision-{start.data.get('number')}" if start and start.type == "revision.requested" else "build"
        return Path(run.workspace_path) / "artifacts" / "test-changes" / name

    def _record_test_changes(self, run_id: str, module: Path, fix: dict, label: str) -> None:
        """Keep a diff of every test file a repair writes or deletes, whoever ruled on it or not (a live build widened a
        tolerance and said so only in a note, 2026-12-16; later no one could see what had changed)."""
        run = self.store.get(run_id)
        touched = {f["path"]: f["content"] for f in fix.get("files", []) if f["path"].startswith("tests/")}
        touched |= {p: None for p in fix.get("delete") or [] if p.startswith("tests/")}
        folder, diffs, names = self._test_records(run), [], []
        for path, after in sorted(touched.items()):
            file = module / path
            before = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else None
            if before == after:
                continue
            diffs.append("\n".join(difflib.unified_diff((before or "").splitlines(), (after or "").splitlines(), f"a/{path}", f"b/{path}", lineterm="")))
            if before is None or not path.endswith(".py"):
                continue
            original = folder / "original" / path
            if not original.exists():
                original.parent.mkdir(parents=True, exist_ok=True)
                original.write_text(before, encoding="utf-8")
            others = tuple(text for p, text in touched.items() if text is not None and p != path)
            names += [change["test"] for change in test_edits.changed_tests(before, after, None, others)]
        if not diffs:
            return
        folder.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        target = folder / f"{len(list(folder.glob('*.diff'))) + 1:02d}-{slug}.diff"
        target.write_text("\n".join(diffs) + "\n", encoding="utf-8")
        self._emit(run_id, "tests.changed", {"label": label, "files": [p for p in sorted(touched)], "tests": names,
                                             "path": target.relative_to(run.workspace_path).as_posix()})

    def _changed_expectations(self, run: RunRecord, module: Path) -> str:
        """For the summary: every test that ends up checking something else than before the repairs, with the line that
        changed and who agreed. Compared with the first version, so a repair that was undone is not listed."""
        start, folder = self._work_start(run), self._test_records(run)
        since = start.sequence if start else 0
        fair = {name: why for e in run.events if e.type == "tests.judged" and e.sequence > since for name, why in (e.data.get("fair") or {}).items()}
        named = {name for e in run.events if e.type == "tests.changed" and e.sequence > since for name in e.data.get("tests") or []}
        now = {p.relative_to(module).as_posix(): p.read_text(encoding="utf-8", errors="replace") for p in (module / "tests").rglob("*.py")} if named else {}
        lines = []
        for original in sorted((folder / "original").rglob("*.py")) if named else []:
            path = original.relative_to(folder / "original").as_posix()
            others = tuple(text for p, text in now.items() if p != path)
            for change in test_edits.changed_tests(original.read_text(encoding="utf-8"), now.get(path), named, others):
                who = f"approved by the Tester: {fair[change['test']]}" if change["test"] in fair else "not reviewed: it was not failing when a repair changed it"
                lines.append(f"- {change['test']}: {_first_difference(change)} ({who})")
        corrected = {e.data["criterion_id"]: e.data["statement"] for e in run.events if e.type == "criterion.changed" and e.sequence > since and e.data.get("by") == "tester"}
        whole: dict[str, bool] = {}  # looked at a second time and not named as left: corrected
        for event in run.events:
            if event.type == "tests.whole_module" and event.sequence > since:
                whole.update(dict.fromkeys(event.data["tests"], bool(event.data.get("left"))))
        there = test_edits.module_tests(module) if any(whole.values()) else set()
        whole = [name for name, left in whole.items() if left and name in there]
        return (("\n\nThese tests speak about the whole module, so they will fail when somebody adds a tab: " + ", ".join(whole) if whole else "")
                + ("\n\nEstimates of ours in the plan that turned out wrong and were corrected:\n" + "\n".join(f"- {id_} now reads: {text}" for id_, text in corrected.items()) if corrected else "")
                + ("\n\nTests a repair changed in what they expect:\n" + "\n".join(lines) if lines else ""))

    def _moved_starts(self, run: RunRecord, module: Path) -> list[str]:
        """For the summary of a change: controls and example data the module already had that now start at something else."""
        kept, lines = self._change_snapshot(run).folder / "files", []
        for original in sorted(kept.rglob("*.py")) if kept.is_dir() else []:
            path = original.relative_to(kept)
            if path.parts[0] != "tests" and (module / path).is_file():
                lines += [f"{line} ({path.as_posix()})" for line in drawn.moved_starts(original.read_text(encoding="utf-8", errors="replace"),
                                                                                      (module / path).read_text(encoding="utf-8", errors="replace"))]
        return lines[:12]

    def _checked(self, module: Path, known: dict, before: dict | None = None, excused: set[str] = frozenset(), run_id: str = "") -> dict:
        """`_run_checks`, and what its exit code hides: a planned test that was skipped, and a test that failed `before`
        and is now skipped or gone without the Tester's word (`excused`). unittest calls both a pass.

        The tests that failed `before` run first, and the whole suite only once they pass: in the recorded builds 54 % of
        the repair time went into running everything again to see the same test fail (audit, 2026-12-27). A result with
        `partial` says nothing about the other tests, and only a failing one is ever partial."""
        again = [f"{t['where']}.{t['name']}" for t in (before or {}).get("tests") or []
                 if t.get("status") in ("FAIL", "ERROR", "timeout") and t.get("where") and not t["where"].startswith("unittest.")]
        everything = ((not (before or {}).get("partial") and len(again) == len((before or {}).get("tests") or []))
                      or (before or {}).get("full_ms", FULL_AGAIN_MS) < FULL_AGAIN_MS)
        if run_id:
            self.w.activity.say(run_id, PLATFORM, "Running the module's tests")
        result = self._run_checks(module, again) if again and not everything else {"passed": True}
        if result["passed"] or not result.get("tests") or any(str(t.get("where", "")).startswith("unittest.") for t in result["tests"]):
            result = self._run_checks(module)  # they pass now, or were renamed: every test, the app and its pages
        else:
            result["partial"] = True
        result["full_ms"] = (before or {}).get("full_ms", FULL_AGAIN_MS) if result.get("partial") else result.get("duration_ms", 0)
        if before and not before["passed"] and not before.get("partial") and not result["passed"] and not result.get("partial"):
            broke = sorted(set().union(*failing_names(result)) - set().union(*failing_names(before)))
            if broke:
                result["output"] = f"Your last repair broke these, which passed before it: {', '.join(broke[:12])}\n\n{result['output']}"
        tests = result.get("tests") or []
        if not tests:
            return result
        failed = {t["name"] for t in (before or {}).get("tests") or [] if t.get("status") in ("FAIL", "ERROR", "timeout")
                  and not str(t.get("where", "")).startswith("unittest.")} | set((before or {}).get("must_run") or [])
        skipped = {t["name"] for t in tests if t["status"] in ("skipped", "expected failure")}
        gone = failed - {t["name"] for t in tests} if len(tests) < TESTS_READ else set()
        if not works(result):  # remembered for the round in which everything else passes
            owed = sorted(((failed & skipped) | gone) - excused)
            return {**result, "must_run": owed} if owed else result
        docs = {t["name"]: t.get("doc", "") for t in tests if t["name"] in skipped}
        plan, spec = (known.get("test_plan") or {}).get("cases", []), (known.get("task_spec") or {}).get("acceptance_criteria", [])
        planned = {name for every, cases in zip((plan, spec), planned_cases(known)) for of in [checks.tests_of_cases(every, docs)] for case in cases for name in of[case["id"]]}
        missing = sorted((planned | (failed & skipped) | gone) - excused)
        if not missing:
            return result
        why = (f"\n\nFAILED: {len(missing)} test(s) did not run: {', '.join(missing[:8])}. A planned test, or one that failed before, may not be "
               "skipped, expected to fail or removed. Put it back and make the code pass it.")
        return {**result, "passed": False, "output": result["output"] + why, "must_run": missing}

    # -- visual review -------------------------------------------------------

    def _visual_check(self, run_id: str, module: Path, known: dict, checks_result: dict) -> tuple[dict, str, list[dict]]:
        """Open the built module in a browser; the Designer reviews the screenshots; the Builder fixes what was found.

        What code can see (the app missing from the page, a browser or server error, a missing tab) is looked at again
        after each fix, up to VISUAL_ROUNDS fixes: a module that passes its tests but is blank in the browser is not done
        (a live GP module's plots never drew: "expected a 2D array"). Returns the checks result to verify against, a
        line for the build summary, and the problems that are still there."""
        run = self.store.get(run_id)
        if self.screenshots is None or not run.project_id or self.w._provider_id(run) == "replay" or not layout.has_page(module):
            return checks_result, "", []
        ui, spec = known.get("ui_spec") or {}, known.get("task_spec") or {}
        fixed: list[str] = []
        designer_issues: list[dict] = []
        pending: dict | None = None
        singly, unread = False, False
        known_faults = lambda: [{"problem": fault} for fault in checks_result.get("app") or []]

        def look() -> dict:
            try:
                self.w.activity.say(run_id, PLATFORM, "Opening the module in a browser and using it")
                return self.screenshots(run, Path(run.workspace_path) / "artifacts" / "screens", [t["title"] for t in ui.get("tabs", [])])
            except Exception as error:  # the review is an extra; a broken browser never fails a build
                return {"error": str(error) or type(error).__name__}

        for round_number in range(1, VISUAL_ROUNDS + 2):
            shots = look()
            if round_number == 1 and not shots.get("error") and layout_problems(shots.get("layout") or {}, leave=("empty", "dots", "text", "names")):  # what that file can repair
                newer = self._newer_theme(run_id, module, known, checks_result)
                if newer:
                    checks_result, shots = newer, look()
            if shots.get("error"):
                self._step_snapshot(self.store.get(run_id)).clear()  # nothing to judge the last fix by: it stands
                self._emit(run_id, "visual.skipped", {"reason": str(shots["error"])[:300]})
                return checks_result, f"Nobody has looked at the page: it could not be opened in a browser here ({str(shots['error'])[:160].rstrip('.')}). Open it once yourself.", []
            self._captured(run_id, round_number, shots)
            if pending:  # the last fix passed the checks; it stays only if the app still draws as well as before it
                broke = self.broke_in_browser(pending["shots"], shots)
                if broke:
                    # The browser names what is wrong, so it is repaired first: one label with a name where a number belongs once threw
                    # away five right corrections (random walk, live, 2026-12-28).
                    result = self._visual_fix(run_id, module, known, [{"where": "Bokeh app", "problem": f"The last fix broke the app in the browser: {broke}.",
                                                                       "fix": BROKEN_LOOK}], shots, settled=self._not_new(pending["checks"]), same_step=True)
                    again = look() if result else {"error": "undone"}
                    if again.get("error"):
                        if result:
                            self._restore(self.store.get(run_id), "visual fix broke the app in the browser: " + broke, step=True)
                        return pending["checks"], f"Visual review: a fix for the look made the app stop working in the browser ({broke}), so it was undone.", pending["issues"]
                    checks_result, shots = result, again
                    self._captured(run_id, round_number, shots)
                    broke = self.broke_in_browser(pending["shots"], shots)
                if broke:
                    # A live MCMC fix's colour column made BokehJS throw "invalid color array": the tests passed and the app was blank.
                    self._restore(self.store.get(run_id), "visual fix broke the app in the browser: " + broke, step=True)
                    done = f" {len(pending['fixed'])} earlier fix(es) are kept." if pending["fixed"] else ""
                    return pending["checks"], (f"Visual review: a fix for the look made the app stop working in the browser ({broke}), "
                                               f"so it was undone and the module is as it was before that fix.{done}"), pending["issues"]
                self._step_snapshot(self.store.get(run_id)).clear()
                pending = None
            found = self._seen_by_code(module, shots)
            if round_number > VISUAL_ROUNDS or (round_number > 1 and self._repairs_cost(run_id) >= REPAIR_USD):
                if designer_issues:  # the last fix's look is checked once more, with nothing left to fix it
                    look_again = self._designer_review(run_id, shots, ui, found + known_faults(), earlier=designer_issues, spec=spec)
                    still = designer_issues if look_again is None else look_again["issues"]  # not looked at again: still open
                    self._emit(run_id, "visual.reviewed", {"round": round_number, "verdict": "fix" if found + still else "looks_right", "issues": found + still})
                    if still and not found:
                        return checks_result, (f"Visual review: after {len(fixed)} fix(es) the Designer still sees: "
                                               + "; ".join(str(i.get("problem", "")) for i in still[:3])), still
                    # What code measured does not stand for what the Designer saw: a boundary that was never drawn was dropped for a narrow plot (live, 2026-12-29).
                    found = [*still, *found]
                if found:
                    return checks_result, (f"Visual review: after {len(fixed)} fix(es) the app still has problems in the browser: "
                                           + "; ".join(i["problem"] for i in found[:3])), found
                break
            # The Designer judges the look; after a fix of what it found it looks again at those issues only.
            review = (self._designer_review(run_id, shots, ui, found + known_faults(), spec=spec, unsure=[*(checks_result.get("look") or []), *layout_questions(shots.get("layout") or {}, ui, " ".join(checks_result.get("look") or []))])
                      if round_number == 1 else
                      self._designer_review(run_id, shots, ui, found + known_faults(), earlier=designer_issues, spec=spec) if designer_issues else None)
            unread = unread or (review is None and round_number == 1)
            designer_issues = (review or {}).get("issues", [])
            issues = (found + designer_issues)[:8]
            self._emit(run_id, "visual.reviewed", {"round": round_number, "verdict": "fix" if issues else "looks_right", "issues": issues})
            if not issues:
                break
            before = {"shots": shots, "checks": checks_result, "fixed": list(fixed), "issues": issues}
            result = self._visual_fix(run_id, module, known, issues, shots, settled=self._not_new(checks_result))
            if not result:
                last = next(e.data for e in reversed(self.store.get(run_id).events) if e.type == "visual.fixed")
                if last["files"] and len(issues) > 1 and not singly:
                    singly = True
                    result, issues = self._one_by_one(run_id, module, known, issues, shots, checks_result)
            if not result:
                return checks_result, (f"Visual review: issues found, but {'the fix did not pass the checks, so it was undone' if last['files'] else 'no fix was made'}: "
                                       + "; ".join(i["problem"] for i in issues[:3])), issues
            pending = before
            checks_result = result
            fixed += [i["problem"] for i in issues]
        if unread and not fixed:
            return checks_result, "The page and its tabs open in a browser, but the Designer's look at them failed: look at each tab once yourself.", []
        if not fixed and checks_result.get("app"):
            return checks_result, "Visual review: besides what is listed as open, the Designer found nothing.", []
        if not fixed:
            return checks_result, f"Visual review: the page and every tab{' that was opened' if shots.get('not_seen') else ''} look as designed.", []
        return checks_result, f"Visual review: {len(fixed)} issue(s) found and fixed (" + "; ".join(fixed[:3]) + ").", []

    def _one_by_one(self, run_id: str, module: Path, known: dict, issues: list[dict], shots: dict, checks_result: dict) -> tuple[dict | None, list[dict]]:
        """A fix for several things broke the checks, and all of it was undone: each of the first ones by itself, so that one that cannot be
        mended does not keep the others. Returns the checks result and what was mended, or None and all of them."""
        step = self._step_snapshot(self.store.get(run_id))
        kept, result, mended = Snapshot(step.folder.with_name("snapshot-looks")), None, []
        kept.clear()
        for issue in issues[:ALONE]:
            if self._repairs_cost(run_id) >= REPAIR_USD:
                break
            if one := self._visual_fix(run_id, module, known, [issue], shots, settled=self._not_new(checks_result)):
                step.hand_to(kept)
                result, mended = one, [*mended, issue]
        kept.hand_to(step)  # should the browser show that they broke the app, all of them are undone
        return result, mended or issues

    def _captured(self, run_id: str, round_number: int, shots: dict) -> None:
        self._emit(run_id, "visual.captured", {"round": round_number, "shots": [s["name"] for s in shots["shots"]], "app_rendered": shots["app_rendered"],
                                               "missing_tabs": shots["missing_tabs"], "console_errors": shots["console_errors"][:5],
                                               "pressed": shots.get("pressed", {}), "server_errors": shots.get("server_errors", []),
                                               **{key: shots[key] for key in ("layout", "not_seen") if shots.get(key)}})

    @staticmethod
    def _not_new(checks_result: dict) -> set[str]:
        """The tests that fail already before a step, and the app's own faults: the step is not held to them."""
        return set() if checks_result["passed"] else set().union(*failing_names(checks_result)) | app_faults(checks_result)

    def _newer_theme(self, run_id: str, module: Path, known: dict, checks_result: dict) -> dict | None:
        """Bring an unedited earlier module_theme.py up to date when the browser measured a layout fault; the new checks result, or None
        when there is nothing to do or the module does worse with it (then the file is put back)."""
        text = design_kit.newer_theme(module)
        if text is None:
            return None
        self._step_snapshot(self.store.get(run_id)).begin({"why": "plot style file"})
        self._apply(run_id, module, {"files": [{"path": "module_theme.py", "content": text}],
                                     "notes": "The module had an earlier version of the platform's plot style file, which does not let tabs shrink with the "
                                              "window. Nobody had edited it, so the present version replaces it."}, "plot style file")
        result = self._without_tests(run_id, module, self._checked(module, known, run_id=run_id))
        self._emit(run_id, "build.checks", {"label": "plot style file", "round": 0, **_event(result), "counts": _counts(result.get("tests", []))})
        before = self._not_new(checks_result)
        if result["passed"] or (before and self._no_worse(result, before)):
            self._step_snapshot(self.store.get(run_id)).clear()
            return result
        self._restore(self.store.get(run_id), "the newer plot style file broke the checks", step=True)
        return None

    @staticmethod
    def broke_in_browser(before: dict, after: dict) -> str | None:
        """What a fix broke in the browser, comparing the captures before and after it, or None."""
        if not before.get("app_rendered"):
            return None
        errors = [e for e in after.get("console_errors", []) if e not in before.get("console_errors", [])]
        if not after.get("app_rendered"):
            return "the app no longer draws" + (f"; BokehJS reported: {str(errors[0])[:200]}" if errors else "")
        lost = [t for t in after.get("missing_tabs", []) if t not in before.get("missing_tabs", [])]
        if lost:
            return "tabs disappeared: " + ", ".join(lost)
        if errors:
            return f"BokehJS reported: {str(errors[0])[:200]}"
        return None

    @staticmethod
    def _seen_by_code(module: Path, shots: dict) -> list[dict]:
        """Problems the browser run shows without a model."""
        found = []
        errors = [str(e)[:300] for e in shots.get("console_errors", [])][:3]
        if not shots["app_rendered"]:
            index = module / "templates" / "index.html"
            extends = index.is_file() and "extends" in index.read_text(encoding="utf-8", errors="replace")
            if errors:
                found.append({"where": "Bokeh app", "problem": "The app does not draw in the browser; BokehJS reported: " + " | ".join(errors),
                              "fix": "Find the glyph or data source column the error names and fix the Python that fills it with the default "
                                     "settings (an image glyph takes a list of 2-D arrays; every column of one source has the same length; no None or NaN-only columns; "
                                     "'invalid color array' means a colour reads a column of numbers: use linear_cmap(column, palette, low, high))."})
            else:
                found.append({"where": "page", "problem": "The Bokeh app does not appear on the page.",
                              "fix": "The entry must build every tab without errors at import time." if extends else
                                     "templates/index.html: extend base.html so the design kit embeds the app inside <body>."})
        else:
            # Missing tabs only mean something when the app drew at all.
            for title in shots["missing_tabs"]:
                found.append({"where": f"tab {title}", "problem": f"The ui_spec tab '{title}' is not in the app.",
                              "fix": "Entry file: add the tab with exactly this title."})
            if errors:
                found.append({"where": "browser console", "problem": "BokehJS reported: " + " | ".join(errors),
                              "fix": "Fix the glyph or data source the error names."})
        for error in shots.get("server_errors", []):
            found.append({"where": "app callback", "problem": f"Using the app raised an error on the server: {error}",
                          "fix": "Fix the callback or engine function named in the error so the button works with the default settings."})
        found += raw_formulas(module)
        found += layout_problems(shots.get("layout") or {})
        return found

    def _designer_review(self, run_id: str, shots: dict, ui: dict, found: list[dict], earlier: list[dict] | None = None, spec: dict | None = None,
                         unsure: list[str] | None = None) -> dict | None:
        """The Designer's look at the screenshots. `unsure`: what code noticed and may be meant as it is. With `earlier` (issues it found before
        the Builder's fix) it reports only those still visible, and nothing new unless it makes a plot unreadable, so the loop ends."""
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("designer")
        composed = self.w.skills.compose(agent, ())
        system = f"{composed.text}\n\n{REVIEW_FORMAT}\nThe `artifact` has these fields (`?` = optional):\n{self.w.schemas.describe('visual_review')}\n"
        notes = [f"ui_spec (condensed):\n{json.dumps(condense('ui_spec', ui), separators=(',', ':'))}" if ui else "No ui_spec (an uploaded module)."]
        criteria = [f"- {c.get('id', '')}: {c.get('statement', '')}" for c in (spec or {}).get("acceptance_criteria", [])]
        if criteria:
            notes.append("Acceptance criteria (settled, do not ask for anything that breaks one):\n" + "\n".join(criteria))
        if earlier:
            # Shown its own notes, the Designer repeated them instead of looking: two live modules were sent back, and handed over with
            # weak points that were not there (2026-12-28).
            notes.insert(0, "The module was changed after your last look, and these are new screenshots. Your notes from the old ones, which the Builder has "
                            "worked on since:\n" + "\n".join(f"- {i.get('where', '')}: {i.get('problem', '')}" for i in earlier)
                         + "\nThose notes may be out of date. For each one find the place in the new screenshots, read what is there now (the labels, a bar's "
                           "height against its axis, the controls in the column), and write it in `message`, a few words a note. List a note as an issue only "
                           "when the new screenshot itself shows the problem (verdict looks_right if none does), plus a new issue only if it makes a plot or "
                           "control unreadable.")
        if found:
            notes.append("Already found by code (do not repeat):\n" + "\n".join(f"- {i['problem']}" for i in found))
        if unsure:
            notes.append("Noticed by code, which cannot tell whether it is meant that way. Look at each in the pictures, and list it as an issue only when a learner "
                         "would miss something:\n" + "\n".join(f"- {line}" for line in unsure))
        if shots.get("not_seen"):
            notes.append("No picture was made of these tabs, so say nothing about them: " + ", ".join(shots["not_seen"]))
        if shots["console_errors"]:
            notes.append("Browser console errors:\n" + "\n".join(f"- {e}" for e in shots["console_errors"][:5]))
        content = [{"type": "text", "text": "\n\n".join(notes)}] + visual.image_blocks(shots["shots"]) + [
            {"type": "text", "text": "Reply in English with the JSON object described in your instructions."}]
        self._handoff(run_id, "designer", "Review screenshots of the built module against the ui_spec.")
        self._emit(run_id, "agent.started", {"agent_id": "designer", "step": "visual review", "skills": list(composed.skills),
                                             "references": [], "prompt_tokens_est": composed.tokens_est})
        started = time.monotonic()
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "designer", system, ({"role": "user", "content": content},),
                metadata={"json": True, "tier": agent.tier, "key": "visual_review", "think": True, "project_id": run.project_id}))
            reply = parse_agent_reply(response)
        except Exception as error:
            self._emit(run_id, "visual.skipped", {"reason": f"review failed: {str(error)[:200]}"})
            return None
        artifact = reply.get("artifact")
        errors = ["artifact: an object is required"] if not isinstance(artifact, dict) else self.w.schemas.validate("visual_review", artifact)
        self._emit(run_id, "agent.completed", {"agent_id": "designer", "step": "visual review", "usage": response.usage,
                                               "latency_ms": int((time.monotonic() - started) * 1000), "attempts": 1})
        self._emit(run_id, "handoff.returned", {"from": "designer", "to": MANAGER, "summary": reply["summary"]})
        if errors:
            self._emit(run_id, "artifact.rejected", {"agent_id": "designer", "name": "visual_review", "attempt": 1, "errors": errors[:4]})
            return None
        # The browser draws a file input's text in the machine's language: a live Designer asked twice to translate the Vietnamese file-picker text.
        issues = [i for i in artifact.get("issues", []) if not NATIVE_TEXT.search(f"{i.get('where', '')} {i.get('problem', '')}")]
        return {**artifact, "issues": issues} if artifact["verdict"] == "fix" and issues else {"issues": []}

    def _visual_fix(self, run_id: str, module: Path, known: dict, issues: list[dict], shots: dict | None = None,
                    settled: set[str] = frozenset(), same_step: bool = False) -> dict | None:
        """`settled`: tests that failed before this fix; it only must not add to them. `same_step`: it repairs the fix before it, and
        an undo takes back both."""
        run = self.store.get(run_id)
        snapshot = self._step_snapshot(run)
        if not same_step:
            snapshot.begin({"why": "visual fix"})
        existing = {f["path"] for f in self.list_files(run)}
        named = {p for p in existing if any(p in f"{i['fix']} {i['where']} {i['problem']}" for i in issues)}
        entry = layout.find_entry(module)
        pages = {p for p in existing if p.startswith(("templates/", "tabs/")) or p == entry}
        # A browser error is often caused by what an engine function returns: show the code the tabs import too.
        shown = related_files(module, (named | pages) if named else pages, depth=1) & existing
        listing = "\n".join(f"- [{i['where']}] {i['problem']} Fix: {i['fix']}" for i in issues)
        context = (self._design_context(run, known, condensed=True) + f"\n\nThe module was opened in a browser and reviewed. Problems found:\n{listing}"
                   + "\n\nRelevant files:\n" + self._files_block(module, shown - UNREAD)
                   + "\n\nYour task: fix exactly these problems with the smallest edit. Keep every function's signature and return value unless "
                     "you update every caller in the same answer. Return only the files you change (complete content). "
                     "Do not change the science or the tests: the numbers a plot draws are computed as they are now, unless a problem above "
                     "is that they are missing or raise an error. Reply in English with the JSON object described in your instructions.")
        look = self._read_drawn(module)
        try:
            fix = self._builder(run_id, "visual fix", context, known, initial=False, existing=existing, kind="visual")
            refused = self._judge_drawn(run_id, module, known, fix, listing, look)
            if refused:  # once more, told why; what it may not do is left as it was
                fix = self._builder(run_id, "visual fix", context + f"\n\nAn earlier answer was refused: {refused} Fix the other problems and leave "
                                    "that computation exactly as it is in the files above.", known, initial=False, existing=existing, kind="visual")
                if self._judge_drawn(run_id, module, known, fix, listing, look):
                    raise ValueError("the fix changed what a plot computes, against the criteria")
            if not fix["files"] and not fix.get("delete"):  # what was found stays open
                raise ValueError(f"the Builder changed nothing: {fix['notes']}")
            self._apply(run_id, module, fix, "visual fix")
            # A fix that breaks a test is repaired, not thrown away (a live fix changed a tab's arguments and broke the entry).
            result, written = self._check_and_repair(run_id, module, known, fix, "visual fix",
                                               hint="These repairs follow a fix for problems seen in the browser:\n" + listing
                                                    + "\nKeep that fix; repair only what it broke.", settled=settled)
            if len(written["files"]) > len(fix["files"]):  # repaired since it was compared
                files = snapshot.changed(module)
                whole = {"files": [{"path": p, "content": (module / p).read_text(encoding="utf-8", errors="replace")} for p in files if p.endswith(".py") and (module / p).is_file()]}
                if self._judge_drawn(run_id, module, known, whole, listing, look, before=snapshot.folder / "files"):
                    raise ValueError("a repair of the fix changed what a plot computes, against the criteria")
        except Exception as error:  # the review is an extra: whatever goes wrong here, the passing build stands
            result, fix = {"passed": False, "output": str(error)}, {"files": []}
        if self.store.get(run_id).stage == RunStage.REPAIR:
            self._stage(run_id, RunStage.QA, "visual fix checked")
        if not (result["passed"] or (settled and self._no_worse(result, settled))):
            self._restore(self.store.get(run_id), "visual fix broke the checks", step=True)
            self._emit(run_id, "visual.fixed", {"passed": False, "files": [f["path"] for f in fix["files"]]})
            return None
        # The snapshot stays until the next capture shows the app still draws (_visual_check clears or restores it).
        self._emit(run_id, "visual.fixed", {"passed": True, "files": [f["path"] for f in fix["files"]]})
        return result

    def _unmet(self, run_id: str, module: Path, request: str, answer: str = "") -> list[str]:
        """What the user asked for and the module's code does not show, as the Project Manager finds it. The Builder's own report is no evidence:
        it said "I added a day slider and a Play button" and had written nothing (live, 2026-12-28). `answer`: what it said when it was sent
        back and changed nothing, which tells where to look."""
        run, started, usage, missing = self.store.get(run_id), time.monotonic(), {}, []
        begun = delivery.work_start(run)
        # A first build that goes on: only the last try was shown, so what the build had written was asked for again at every press (live, 2026-12-29).
        goes_on = run.kind == "module" and begun is not None and begun.type == "plan.approved" and any(e.type == "build.continued" and e.sequence > begun.sequence for e in run.events)
        done = "" if goes_on else self._whole_change(run, module)
        if not done and run.kind == "module":  # a first build: all of it is new
            files = {item["path"] for item in module_files(module) if item["path"].startswith(("tabs/", "engine/", "templates/fragment/"))}
            done = shortened(self._files_block(module, files), 120_000) if files else ""
        agreed = brief.confirmed(run) if request.strip() == run.goal.strip() else None
        # What was settled while planning is in the module since the build, not in the diff of a later change: it was asked for once more (live, 2026-12-29).
        start = delivery.work_start(run)
        settled = delivery.asked(run) if start is not None and start.type == "revision.requested" else self._asked(run)
        request = "\n\n".join(dict.fromkeys(part for part in (request.strip(), brief.compact(agreed) if agreed else "", settled) if part))
        if not request.strip() or not done.strip():
            return []
        self._emit(run_id, "agent.started", {"agent_id": MANAGER, "step": "acceptance", "skills": [], "references": [], "prompt_tokens_est": (len(ACCEPT_FORMAT) + len(done)) // 4})
        asking = ModelRequest(
            run_id, MANAGER, ACCEPT_FORMAT, ({"role": "user", "content": f"The user asked for:\n{request}\n\nWhat changed in the module's code:\n{done}\n\n{self._tests_now(run)}"
                                              + (f"You sent this back once. The Builder changed nothing and says: {answer[:600]}\nLook there in the code before you "
                                                 "call anything missing.\n\n" if answer else "")
                                              + "Reply in English with the JSON object described in your instructions."},),
            metadata={"json": True, "tier": self.w.orchestrator.agents.get(MANAGER).tier, "key": "acceptance", "think": True, "project_id": run.project_id})
        compared = False
        for turn in range(2):  # a second look: whatever goes wrong with it, the change stands, and `_nobody_looked` says so
            try:
                response = self.w.providers[self.w._provider_id(run)].generate(asking)
                _add_usage(usage, response.usage)
                said = parse_agent_reply(response)["artifact"]["missing"] or []
                missing = [reports.clipped(str(text), 390) for text in ([said] if isinstance(said, str) else said) if str(text).strip()][:6]
                compared = True
                break
            except Exception as error:
                if isinstance(error, ProviderError) and not healing.retryable(error):
                    break
                if turn == 0:
                    healing.pause(error, turn)
        self._emit(run_id, "agent.completed", {"agent_id": MANAGER, "step": "acceptance", "usage": usage, "attempts": turn + 1,
                                               "latency_ms": int((time.monotonic() - started) * 1000), "missing": missing, **({} if compared else {"unanswered": True})})
        return missing

    @staticmethod
    def _tests_now(run) -> str:
        """The Project Manager asked twice for a repair of a test that passed already: nobody had told it (live, 2026-12-28)."""
        counts = next((e.data.get("counts") for e in reversed(run.events) if e.type == "build.checks"), None)
        return f"The Tester's tests now: {', '.join(f'{n} {status}' for status, n in counts.items())}.\n\n" if counts else ""

    def _wanted_gone(self, run_id: str, known: dict, request: str, gone: list[str]) -> set[str]:
        """Which of the controls that are gone the user wanted gone, as the Tester reads the request. A model reads it because people
        ask in any language and in their own words. Without a readable answer none: then the control comes back, as before."""
        run, started = self.store.get(run_id), time.monotonic()
        criteria = "\n".join(f"- {c.get('id', '')}: {c.get('statement', '')}" for c in known.get("task_spec", {}).get("acceptance_criteria", []))
        context = (f"The user's request:\n{request}\n\nWhat was agreed for it:\n{criteria or '(nothing written down)'}\n\nControls the module had before and has no longer:\n"
                   + "\n".join(f"{n}. {line}" for n, line in enumerate(gone, 1)))
        self._emit(run_id, "agent.started", {"agent_id": "tester", "step": "controls that are gone", "skills": [], "references": [], "prompt_tokens_est": len(GONE_FORMAT) // 4})
        usage, wanted = {}, set()
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "tester", GONE_FORMAT, ({"role": "user", "content": context},),
                metadata={"json": True, "tier": self.w.orchestrator.agents.get("tester").tier, "key": "gone_controls", "think": True, "project_id": run.project_id}))
            usage = response.usage
            numbers = (parse_agent_reply(response).get("artifact") or {}).get("wanted_gone") or []
            wanted = {gone[n - 1] for n in numbers if isinstance(n, int) and not isinstance(n, bool) and 0 < n <= len(gone)}
        except Exception:
            pass
        self._emit(run_id, "agent.completed", {"agent_id": "tester", "step": "controls that are gone", "usage": usage, "attempts": 1,
                                               "latency_ms": int((time.monotonic() - started) * 1000)})
        return wanted

    @staticmethod
    def _read_drawn(module: Path) -> Thread:
        """What the module draws now, read twice while the Builder writes its fix: what differs by itself is no change."""
        found: list[dict] = []

        def read():
            found.append(drawn_numbers(module))
            if found[0]:  # one that does not open in time is not tried again
                found.append(drawn_numbers(module))

        thread = Thread(target=read, daemon=True)
        thread.found = found
        thread.start()
        return thread

    @staticmethod
    def _numbers_moved(module: Path, fix: dict, look: Thread) -> list[dict]:
        """The plots that show other numbers with this fix, tried on a copy. Read from the running app: 0.6 added to every bar was written in
        nine ways, and the source showed one of them (2026-12-29)."""
        look.join()
        if len(look.found) != 2 or not all(look.found) or not any(f["path"].endswith(".py") for f in fix.get("files", [])):
            return []
        with tempfile.TemporaryDirectory(prefix="foundry-look-", ignore_cleanup_errors=True) as folder:
            copy = copied(module, Path(folder) / module.name)
            for item in fix["files"]:
                (copy / item["path"]).parent.mkdir(parents=True, exist_ok=True)
                (copy / item["path"]).write_text(item["content"], encoding="utf-8", newline="\n")
            for path in fix.get("delete") or []:
                (copy / path).unlink(missing_ok=True)
            return drawn.moved_numbers(look.found, drawn_numbers(copy, layout.python_for(module)))

    def _judge_drawn(self, run_id: str, module: Path, known: dict, fix: dict, listing: str, look: Thread | None = None, before: Path | None = None) -> str:
        """Why a fix for the look may not stand: it computes a plotted quantity in a way a criterion rules out. "" when it may. Code finds
        the changed columns, in the source and in what is drawn before (`look`) and after; only then does the strong model rule on them.
        Without a readable ruling the fix is refused. `before`: the originals, once the fix is written and was repaired; then only numbers
        the repair moved are ruled on."""
        changes = []
        for item in fix.get("files", []) if before is None else []:
            if item["path"].endswith(".py") and not item["path"].startswith("tests/") and (module / item["path"]).is_file():
                changes += [{**c, "path": item["path"]} for c in drawn.recomputed((module / item["path"]).read_text(encoding="utf-8", errors="replace"), item["content"])]
        try:
            moved = self._numbers_moved(module, fix, look) if look is not None else []
        except OSError:  # no copy could be made: what the source shows is still judged
            moved = []
        if look is not None:
            moved, look.moved = [c for c in moved if before is None or c not in look.moved], moved
        module = before or module
        changes += [{**c, "path": "Drawn with the default settings"} for c in moved]
        if not changes:
            return ""
        code = "\n".join("\n".join(difflib.unified_diff((module / item["path"]).read_text(encoding="utf-8", errors="replace").splitlines() if (module / item["path"]).is_file() else [],
                                                         item["content"].splitlines(), item["path"], item["path"], lineterm="", n=2)) for item in fix["files"] if item["path"].endswith(".py")) if moved else ""
        run, started = self.store.get(run_id), time.monotonic()
        criteria = "\n".join(f"- {c['id']}: {c.get('statement', '')}" for c in known.get("task_spec", {}).get("acceptance_criteria", []))
        context = "\n\n".join([f"Acceptance criteria:\n{criteria or '(none: a module written outside the platform)'}", f"Problems the fix answers:\n{listing}",
                               *(f"{c['path']}, plotted column {c['plotted']}\nBEFORE: {c['before'][:1500]}\nAFTER: {c['after'][:1500]}" for c in changes[:12]),
                               *([f"The fix in the code:\n{shortened(code, 12_000)}"] if code else []),
                               "Reply in English with the JSON object described in your instructions."])
        self._emit(run_id, "agent.started", {"agent_id": "tester", "step": "plot change review", "skills": [], "references": [], "prompt_tokens_est": len(DRAWN_FORMAT) // 4})
        usage, ruling = {}, {}
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "tester", DRAWN_FORMAT, ({"role": "user", "content": context},),
                metadata={"json": True, "tier": "strong", "key": "plot_judgement", "project_id": run.project_id}))
            usage, ruling = response.usage, parse_agent_reply(response).get("artifact") or {}
        except Exception as error:
            ruling = {"allowed": False, "reason": f"the change could not be reviewed ({str(error)[:120]})"}
        self._emit(run_id, "agent.completed", {"agent_id": "tester", "step": "plot change review", "usage": usage, "attempts": 1,
                                               "latency_ms": int((time.monotonic() - started) * 1000)})
        allowed = ruling.get("allowed") is True
        reason = str(ruling.get("reason") or "no ruling, so the plot stays as it was")[:400]
        self._emit(run_id, "plots.judged", {"plotted": [c["plotted"] for c in changes], "allowed": allowed, "reason": reason})
        return "" if allowed else reason

    # -- criterion questions ------------------------------------------------

    @staticmethod
    def criterion_failures(output: str, task_spec: dict, test_plan: dict | None = None, tests: list | None = None,
                           partial: bool = False) -> list[str]:
        """Criterion IDs behind the failing tests, or [] when any failure is a crash or an unnamed test. A test is
        tied to a criterion by the ID in its name (`test_ac3_...`), by the test_plan case it is named after
        (`test_tc_sci_21_...` -> that case's criterion_ids), or by the IDs its docstring names.
        `partial`: the criteria of the failing tests that name one, whatever else fails."""
        failed, errored = (list(found) for found in reports.failing_tests(output))
        for test in tests or []:  # the tail may have cut a crash's block: a live build asked about a threshold with 4 tests crashing
            bucket = {"FAIL": failed, "ERROR": errored}.get(test.get("status"))
            if bucket is not None and test["name"] not in bucket:
                bucket.append(test["name"])
        if not failed or (not partial and (errored or "failed to load as a Bokeh app" in output or "The Flask page" in output or re.search(r"^tests timed out after", output, re.M))):
            return []
        ids = checks.criterion_ids(task_spec)
        cases = [c for c in (test_plan or {}).get("cases", []) if isinstance(c, dict) and c.get("id")]
        docs = {t["name"]: t.get("doc", "") for t in (tests or test_results(output))}  # the tail may have cut the -v lines
        of = checks.tests_of_cases(cases, {name: docs.get(name, "") for name in failed})
        found: set[str] = set()
        for name in failed:
            matched = [cid for cid in ids if re.search(rf"(^|_){re.escape(cid.lower())}(_|$)", name.lower())]
            if not matched:
                matched = [cid for c in cases if name in of[c["id"]] for cid in c.get("criterion_ids", []) if cid in ids]
            if not matched:  # the criterion its docstring names: "T21 (AC2/AC3): the 95% interval covers ..."
                matched = [cid for cid in ids if re.search(rf"\b{re.escape(cid)}\b", docs.get(name, ""))]
            if not matched and not partial:
                return []
            found.update(matched)
        return sorted(found)

    def _asked_before(self, run_id: str) -> set[str]:
        """The criteria the developer was asked about since they last asked for something or pressed Keep going. Asked once per
        run, a second limit that cannot be met only bought repairs (audit, 2026-12-28)."""
        asked = set()
        for event in reversed(self.store.get(run_id).events):
            if event.type in ("plan.approved", "revision.requested") or (event.type == "build.continued" and not event.data.get("auto")):
                break
            if event.type == "criterion.question":
                asked.add(event.data.get("criterion_id"))
        return asked

    def _criterion_proposal(self, run_id: str, module: Path, known: dict, result: dict, first: dict | None = None) -> dict | None:
        """A question for the developer when a criterion, not the code, is the problem; None to keep repairing.

        A fast model gives up on a threshold too soon (live A/B, 2026-12-22: it called one unreachable in half its runs; a
        better estimator met it). So before the developer is interrupted the strong model reads the same evidence
        (`first`: the fast model's proposal); when it disagrees, its reason goes to the next repair instead."""
        if "task_spec" not in known:  # a module written outside the platform: no plan, no criteria
            return None
        settled = self._asked_before(run_id)
        find = lambda: [cid for cid in self.criterion_failures(result["output"], known["task_spec"], known.get("test_plan"), result.get("tests")) if cid not in settled]
        ids = find()
        if ids and result.get("partial"):  # another test may crash since: the developer is asked about a threshold only when it is all that is left
            result = self._checked(module, known, run_id=run_id)
            ids = find() if not result["passed"] else []
        if not ids:
            return None
        run = self.store.get(run_id)
        statements = {c["id"]: c["statement"] for c in known["task_spec"].get("acceptance_criteria", [])}
        agent = self.w.orchestrator.agents.get("builder")
        composed = self.w.skills.compose(agent, tuple(known.get("task_spec", {}).get("tags", ())))
        system = f"{composed.text}\n\n{PROPOSAL_FORMAT}\nThe `artifact` has these fields (`?` = optional):\n{self.w.schemas.describe('criterion_proposal')}\n"
        existing = {f["path"] for f in self.list_files(run)}
        context = "\n\n".join([
            "Failing acceptance criteria:\n" + "\n".join(f"- {cid}: {statements.get(cid, '')}" for cid in ids),
            f"Real test output (tail):\n{result['output']}",
            "Relevant files:\n" + self._repair_files(module, existing, result["output"], set()),
            *([f"A first reader answered: threshold, because {first['reason']} (proposed: {first.get('proposed', '')}). Do not take its word. Can the "
               "module meet the criterion as written with a better estimator, a finer default setting or another algorithm? Then the "
               "verdict is code_bug, and `reason` says exactly what to change and where. Answer threshold only if nothing in the module can."] if first else []),
            "Reply in English with the JSON object described in your instructions.",
        ])
        step = "criterion second opinion" if first else "criterion check"
        self._emit(run_id, "agent.started", {"agent_id": "builder", "step": step, "skills": list(composed.skills),
                                             "references": list(composed.references), "prompt_tokens_est": composed.tokens_est})
        started = time.monotonic()
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "builder", system, ({"role": "user", "content": context},),
                metadata={"json": True, "tier": "strong" if first else agent.tier, "purpose": "diagnosis", "key": "criterion_proposal", "project_id": run.project_id}))
            reply = parse_agent_reply(response)
        except Exception as error:  # a failed proposal only means: keep repairing as before
            self._emit(run_id, "criterion.checked", {"verdict": "unavailable", "error": str(error)[:200]})
            return first  # no second opinion to be had: the developer decides
        self._emit(run_id, "agent.completed", {"agent_id": "builder", "step": step, "usage": response.usage,
                                               "latency_ms": int((time.monotonic() - started) * 1000), "attempts": 1})
        proposal = reply.get("artifact")
        errors = ["artifact: an object is required"] if not isinstance(proposal, dict) else self.w.schemas.validate("criterion_proposal", proposal)
        if not errors:
            errors = checks.check_criterion_proposal(proposal, ids, result["output"])
        verdict = proposal.get("verdict") if isinstance(proposal, dict) else None
        reachable = bool(first and verdict == "code_bug" and str(proposal.get("reason", "")).strip())
        self._emit(run_id, "criterion.checked", {"verdict": verdict, "errors": errors[:4], "criteria": ids,
                                                 **({"second_opinion": True} if first else {}), **({"advice": proposal["reason"][:600]} if reachable else {})})
        if reachable:
            return None
        if errors or verdict != "threshold":
            return first
        proposal = {**proposal, "statement": statements.get(proposal["criterion_id"], "")}
        if first or agent.tier == "strong" or self._criterion_advice(run_id)[1] >= SECOND_OPINIONS:
            return proposal
        return self._criterion_proposal(run_id, module, known, result, first=proposal)

    def _criterion_advice(self, run_id: str) -> tuple[str, int]:
        """What the strong model said would meet the criterion, and how many times it was asked in this run."""
        seen = [e.data for e in self.store.get(run_id).events if e.type == "criterion.checked" and e.data.get("second_opinion")]
        return next((d["advice"] for d in reversed(seen) if d.get("advice")), ""), len(seen)

    def _ask_criterion(self, run_id: str, proposal: dict, label: str) -> None:
        run = self.store.get(run_id)
        text = (f"The tests for {proposal['criterion_id']} still fail after a repair, and the Builder thinks the threshold, not the code, is the problem.\n\n"
                f"Criterion: {proposal['statement']}\nMeasured: {proposal['measured']}\n"
                f"Current threshold: {proposal.get('current') or '(see the criterion)'}\nProposed: {proposal.get('proposed') or '(no proposal)'}\n"
                f"Why: {proposal['reason']}\n\nAccept the new threshold, keep it and let the Builder try again, or stop here and take the module as it is.")
        run.append_message(Message.create("agent", text, agent_id=MANAGER))
        run.append_event("criterion.question", {**{k: proposal.get(k) for k in ("criterion_id", "statement", "measured", "current", "proposed", "reason")}, "label": label})
        run.status = RunStatus.AWAITING_USER
        self.store.save(run)

    def pending_criterion(self, run: RunRecord) -> dict | None:
        if run.status != RunStatus.AWAITING_USER:
            return None
        for event in reversed(run.events):
            if event.type == "criterion.answered":
                return None
            if event.type == "criterion.question":
                return event.data
        return None

    def answer_criterion(self, run_id: str, decision: str, note: str = "") -> RunRecord:
        if decision not in ("accept", "keep", "stop"):
            raise ValueError("decision must be accept, keep or stop")
        self.w.claim(run_id)
        claimed = False
        try:
            run = self.store.get(run_id)
            question = self.pending_criterion(run)
            if not question:
                raise ValueError("there is no criterion question waiting for an answer")
            self._claim_project(run)
            claimed = True
            words = {"accept": f"Accept {question['criterion_id']}: {question.get('proposed')}", "keep": f"Keep {question['criterion_id']} as it is and fix the code",
                     "stop": "Stop the build"}[decision]
            run.append_message(Message.create("user", words + (f". {note}" if note else ""), target_agent="builder"))
            run.append_event("criterion.answered", {"decision": decision, "criterion_id": question["criterion_id"], "by": run.created_by,
                                                    **({"note": note.strip()[:1000]} if note.strip() else {})})
            run.status = RunStatus.ACTIVE
            self.store.save(run)
            Thread(target=self._guarded, args=(run_id, self._resume_after_criterion, (decision, question)), daemon=True).start()
        except Exception:
            self.w.release(run_id)
            if claimed:
                self._release_project(run.project_id)
            raise
        return run

    def _resume_after_criterion(self, run_id: str, decision: str, question: dict) -> None:
        run = self.store.get(run_id)
        known = self.w.artifacts(run)
        module = self.module_dir(run)
        feature = run.kind == "feature"
        restorable = feature and self._change_snapshot(run).active
        label = question.get("label") or ("feature" if feature else "build")
        start = self._work_start(run)
        change = start.data if start is not None and start.type == "revision.requested" else None

        def finish(result: dict, file_set: dict) -> None:
            if change is not None:
                self._finish_revision(run_id, change.get("number"), module, known, result, file_set, continued=True)
            else:
                self._finish_build(run_id, module, known, result, feature, restorable)

        written = {"files": [{"path": p} for p in dict.fromkeys(p for e in run.events if e.type == "build.files_written" and (start is None or e.sequence > start.sequence)
                                                                for p in e.data.get("files") or [])], "notes": ""}
        if decision == "stop":  # what is there is handed over as it is, without paying for another diagnosis
            finish({**self._checked(module, known, run_id=run_id), "diagnosed": True}, written)
            return
        if decision == "accept":
            existing = {f["path"] for f in self.list_files(run)}
            context = (f"The user approved a changed acceptance threshold for {question['criterion_id']} ({question['statement']}).\n"
                       f"Measured: {question['measured']}. Change the threshold from {question.get('current')} to {question.get('proposed')}.\n\n"
                       "Test files:\n" + self._files_block(module, {p for p in existing if p.startswith("tests/")}, only_in=question["criterion_id"].lower())
                       + "\n\nYour task: edit only the assertion(s) for this criterion, in every test that checks it, so they check the approved threshold. Change nothing else. Return only the files you change (complete content). Reply in English with the JSON object described in your instructions.")
            try:
                fix = self._builder(run_id, f"{label}: amend {question['criterion_id']}", context, known, initial=False, existing=existing, kind="amend")
            except Exception as error:  # nothing was changed yet, and going on without it would lose the developer's decision
                self._ask_again(run_id, question, str(error)[:300])
                return
            self._apply(run_id, module, fix, f"{label}: amend {question['criterion_id']}")
            self._emit(run_id, "criterion.amended", {k: question.get(k) for k in ("criterion_id", "measured", "current", "proposed")})
            old, current, proposed = str(question.get("statement") or ""), str(question.get("current") or ""), str(question.get("proposed") or "")
            self.w.amend_criterion(run_id, question["criterion_id"], old.replace(current, proposed) if current and old.count(current) == 1 else
                                   f"{old} (the user changed this limit from {current or 'the one stated'} to {proposed})", str(question.get("reason") or ""), "user")
            known = self.w.artifacts(self.store.get(run_id))  # the repairs, the Tester and the guard read the new limit from here on
        else:
            self._emit(run_id, "criterion.kept", {"criterion_id": question["criterion_id"]})
        result, file_set = self._check_and_repair(run_id, module, known, written, label, allow_question=True)
        result, file_set = self._keep_fixing(run_id, module, known, result, file_set, label, allow_question=True)
        if result.get("question"):
            self._ask_criterion(run_id, result["question"], label)
            return
        finish(result, file_set)

    def _ask_again(self, run_id: str, question: dict, why: str) -> None:
        run = self.store.get(run_id)
        run.append_message(Message.create("agent", f"The new threshold for {question['criterion_id']} could not be put into its test yet ({why.rstrip('.')}). "
                                          "Nothing was changed; answer the question again to go on.", agent_id=MANAGER))
        run.append_event("criterion.question", question)
        run.status = RunStatus.AWAITING_USER
        self.store.save(run)

    @staticmethod
    def _amendments(run: RunRecord) -> list[dict]:
        return [e.data for e in run.events if e.type == "criterion.amended"]

    def _verify(self, run_id: str, known: dict, result: dict, files: list[str]) -> dict:
        run = self.store.get(run_id)
        self._handoff(run_id, "tester", "Report evidence per test case from the real test output.")
        agent = self.w.orchestrator.agents.get("tester")
        composed = self.w.skills.compose(agent, tuple(known.get("task_spec", {}).get("tags", ())))
        system = f"{composed.text}\n\n{QA_FORMAT}\nThe `artifact` is a qa_report with these fields (`?` = optional):\n{self.w.schemas.describe('qa_report', omit=('verdict',))}\n"
        own = self._own_tests(run, self.module_dir(run), {t["name"] for t in result.get("tests") or []}) if run.kind == "feature" else None
        context = "\n\n".join([
            f"Goal: {run.goal}",
            "task_spec acceptance criteria:\n" + json.dumps(known["task_spec"].get("acceptance_criteria", known["task_spec"]), separators=(",", ":")),
            "test_plan (accepted):\n" + json.dumps(known["test_plan"], separators=(",", ":")),
            "Module files: " + ", ".join(files),
            f"Automated test run: command `{result['command']}` -> {'passed' if result['passed'] else 'every test passes' if works(result) else 'failed'}\n{result['output']}",
            *(["Found by code and listed for the user already. Report it neither as a defect nor as a failed case:\n" + "\n".join(f"- {fault}" for fault in result["app"])] if result.get("app") else []),
            *([self._case_map(known["test_plan"], result["tests"])] if result.get("tests") else []),
            *([self._browser_evidence(run)] if self._browser_evidence(run) else []),
            *(["Every test and its result (name [module.Class] docstring: result):\n" + "\n".join(
                f"- {t['name']} [{t['where']}]{(' ' + t['doc']) if t.get('doc') else ''}: {t['status']}" for t in result["tests"])[:9000]]
              if result.get("tests") else []),
            *(["Thresholds the user approved during this build (judge against these):\n" + "\n".join(f"- {a['criterion_id']}: {a['current']} -> {a['proposed']}" for a in self._amendments(run))] if self._amendments(run) else []),
            "Reply in English with the JSON object described in your instructions.",
        ])
        self._emit(run_id, "agent.started", {"agent_id": "tester", "step": "verify", "skills": list(composed.skills),
                                             "references": list(composed.references), "prompt_tokens_est": composed.tokens_est})
        msgs = [{"role": "user", "content": context}]
        usage: dict = {}
        started = time.monotonic()
        begun = self._work_start(run)
        again = next((e.data["artifact"] for e in reversed(run.events) if e.type == "artifact.accepted" and e.data.get("name") == "qa_report"
                      and (begun is None or e.sequence > begun.sequence)), None)
        fine = {t["name"] for t in result.get("tests") or [] if t["status"] == "ok"}
        shown = {r["case_id"]: r["evidence"] for r in (again or {}).get("results", []) if r["status"] == "passed" and fine & set(re.findall(r"\btest_?\w*", r["evidence"]))}
        for attempt in (1, 2):
            response = self.w.providers[self.w._provider_id(run)].generate(
                ModelRequest(run_id, "tester", system, tuple(msgs), metadata={"json": True, "tier": agent.tier, "key": "qa_report", "project_id": run.project_id}))
            _add_usage(usage, response.usage)
            reply = parse_agent_reply(response)
            artifact = reply["artifact"]
            if isinstance(artifact, dict):
                artifact.pop("verdict", None)  # worked out below
            self.w.schemas.settle("qa_report", artifact)
            errors = ["artifact: a qa_report object is required"] if not isinstance(artifact, dict) else self.w.schemas.validate("qa_report", artifact)
            corrected = not errors and checks.settle_cases(known["test_plan"], artifact, result.get("tests") or [], own)
            if (attempt == 2 or again) and not errors:  # asked once: a case for which no test is named is open, and gets its test in the next step
                without = checks.unproven(known["test_plan"], artifact, result.get("tests") or [])
                for entry in [r for r in artifact["results"] if r["case_id"] in without and r["status"] == "passed"]:
                    entry.update(evidence=shown[entry["case_id"]]) if entry["case_id"] in shown else entry.update(status="not_run", evidence="No test of the module checks this case.")
            errors = errors or checks.check_qa(known["test_plan"], artifact, result.get("tests"))
            if not errors:
                break
            self._emit(run_id, "artifact.rejected", {"agent_id": "tester", "name": "qa_report", "attempt": attempt, "errors": errors[:8]})
            if attempt == 2:
                self._emit(run_id, "agent.billed", {"agent_id": "tester", "step": "verify", "usage": usage, "outcome": "rejected"})
                raise ArtifactRejected(f"qa_report rejected after repair: {'; '.join(errors[:3])}")
            msgs += [{"role": "assistant", "content": response.text},
                     {"role": "user", "content": "The qa_report failed these checks. Return the full corrected JSON object.\n- " + "\n- ".join(errors[:8])}]
        run = self.store.get(run_id)
        for entry in artifact["results"]:
            # Failed in the Tester's words alone: it repeats what the visual review settles or hands over, or says that a test is missing.
            if result["passed"] and entry["status"] == "failed" and not delivery.defects(run, {"defects": [{"actual": entry["evidence"]}]}):
                entry["status"], corrected = "not_run", True
        counts = Counter(entry["status"] for entry in artifact["results"])
        wrong = not result["passed"] or counts["failed"] or any(d["severity"] != "minor" for d in delivery.defects(run, artifact))
        artifact["verdict"] = "needs_repair" if wrong else "ready_for_review"
        listed = ", ".join(f"{n} {status.replace('_', ' ')}" for status, n in sorted(counts.items()))
        if corrected or re.search(r"\bready\b" if wrong else r"needs? repair|\bblocked\b|not ready", f"{reply['message']} {reply['summary']}", re.I):
            reply["message"] = reply["summary"] = f"The planned cases, by the results of their tests: {listed}."
        run.append_message(Message.create("agent", reply["message"], agent_id="tester"))
        run.append_event("agent.completed", {"agent_id": "tester", "step": "verify", "latency_ms": int((time.monotonic() - started) * 1000),
                                             "usage": usage, "attempts": attempt})
        path = Path(run.workspace_path) / "artifacts" / "qa_report.json"
        path.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        run.append_event("artifact.accepted", {"agent_id": "tester", "name": "qa_report", "step": "verify", "path": "artifacts/qa_report.json",
                                               "summary": reply["summary"], "artifact": artifact})
        run.append_event("handoff.returned", {"from": "tester", "to": MANAGER,
                                              "summary": f"Verdict: {artifact['verdict'].replace('_', ' ')} ({listed})."})
        self.store.save(run)
        return artifact

    # -- helpers -----------------------------------------------------------

    def _finish_failed(self, run_id: str, text: str, rolled_back: bool = False) -> None:
        run = self.store.get(run_id)
        run.append_message(Message.create("agent", text, agent_id=MANAGER))
        if not rolled_back:
            # The kept module is now in the developer's hands: park the run in review so a change request can start from there.
            if run.stage == RunStage.REPAIR:
                run.transition(RunStage.QA, "build stopped after repair attempts")
            if run.stage == RunStage.QA:
                run.transition(RunStage.REVIEW, "build failed its tests; module kept for changes")
        run.status = RunStatus.NEEDS_REVIEW
        run.append_event("build.failed", {"reason": text, "rolled_back": rolled_back})
        self.store.save(run)

    def _stage(self, run_id: str, stage: RunStage, reason: str) -> None:
        run = self.store.get(run_id)
        if run.stage != stage:
            run.transition(stage, reason)
            self.store.save(run)

    def _say(self, run_id: str, text: str) -> None:
        run = self.store.get(run_id)
        run.append_message(Message.create("agent", text, agent_id=MANAGER))
        self.store.save(run)

    def _handoff(self, run_id: str, to: str, task: str) -> None:
        self._emit(run_id, "handoff.requested", {"from": MANAGER, "to": to, "task": task})

    def _emit(self, run_id: str, event_type: str, data: dict) -> None:
        self.w._emit(run_id, event_type, data)

    def _whole_change(self, run: RunRecord, module: Path, limit: int = 80_000) -> str:
        """Everything this change did to the module except its tests: new files whole, changed and removed ones as a diff."""
        parts, places = [], [snapshot for snapshot in (self._undo_snapshot(run), self._change_snapshot(run)) if snapshot.active]  # the older originals first: a press of Fix these goes on with earlier work
        for path in sorted({path for snapshot in places for path in snapshot.changed(module)}):
            old, new = next(s for s in places if path in s.recorded()).folder / "files" / path, module / path
            if path.startswith("tests/") or path in checks.PLATFORM_FILES or Path(path).suffix not in checks.ALLOWED_SUFFIXES:
                continue
            before, after = (file.read_text(encoding="utf-8", errors="replace").splitlines() if file.is_file() else [] for file in (old, new))
            parts.append(shortened("\n".join(difflib.unified_diff(before, after, path, path, lineterm="", n=2)), 20_000))
        return shortened("\n".join(parts), limit)

    def _code_since(self, run: RunRecord, module: Path, limit: int = 6_000) -> str:
        """What this feature or change did to the module's own code so far, as a diff (empty for a new module)."""
        kept, parts = self._change_snapshot(run), []
        for path in kept.changed(module):
            original = kept.folder / "files" / path
            if path.startswith(("engine/", "tabs/")) and path.endswith(".py") and original.is_file() and (module / path).is_file():
                parts.append("\n".join(difflib.unified_diff(original.read_text(encoding="utf-8", errors="replace").splitlines(),
                                                             (module / path).read_text(encoding="utf-8", errors="replace").splitlines(), path, path, lineterm="", n=1))[:3000])
        return "\n".join(parts)[:limit]

    @staticmethod
    def _design_context(run: RunRecord, known: dict, condensed: bool = False) -> str:
        parts = [module_environment_note(run.module_path).strip(), f"Goal: {run.goal}"]
        if "task_spec" not in known:  # a direct change to an uploaded module: no plan, the files are the spec
            parts.append("This module was written outside the platform. Keep its structure, style and conventions.")
            return "\n\n".join(parts)
        if run.kind == "module" and provided_files(run):
            parts.append(provided_files_note(Path(run.module_path), provided_files(run)).strip())
        parts.append("task_spec (accepted):\n" + json.dumps(known["task_spec"], separators=(",", ":")))
        if condensed:
            if "ui_spec" in known:
                parts.append("ui_spec (condensed):\n" + json.dumps(condense("ui_spec", known["ui_spec"]), separators=(",", ":")))
            parts.append("design_spec (condensed):\n" + json.dumps(condense("design_spec", known["design_spec"]), separators=(",", ":")))
        else:
            parts.append("research_brief (accepted):\n" + json.dumps(known["research_brief"], separators=(",", ":")))
            if "ui_spec" in known:  # the Designer's contract: tabs, controls, plots and page sections to implement exactly
                parts.append("ui_spec (accepted):\n" + json.dumps(known["ui_spec"], separators=(",", ":")))
            parts.append("design_spec (accepted):\n" + json.dumps(known["design_spec"], separators=(",", ":")))
            if "test_plan" in known:  # the Tester's cases: one test each, named after the case, so evidence can be cited
                parts.append(plan_cases(known["test_plan"]))
        return "\n\n".join(parts)

    def _read_for(self, run_id: str, module: Path, existing: set[str], known: dict, task: str, must: set[str] | None = None) -> str:
        """The module's files for a task: all of them when the module is small, else the ones the Builder picks from a file map."""
        own = {p for p in existing if p not in UNREAD and not history.is_note(p)}  # the notes are for planning
        if sum(item["bytes"] for item in module_files(module) if item["path"] in own and Path(item["path"]).suffix in checks.ALLOWED_SUFFIXES) <= READ_ALL_LIMIT:
            return self._files_block(module, own) + "\n\nAlso in the module, written by the platform (do not rewrite): " + ", ".join(sorted(existing & UNREAD)) + (LOOK if "templates/base.html" in existing else "")
        try:
            picked = self._pick_files(run_id, module, existing, known, task)
        except Exception as error:
            if not healing.retryable(error):
                raise
            self._emit(run_id, "build.files_read", {"paths": [], "reason": f"file choice failed ({str(error)[:200]}); reading the required files"})
            picked = set()
        # The page itself is always shown: written anew unread, it lost its title and the list of its sections (live, 2026-12-28).
        chosen = (picked | {p for p in {*(must or set()), "templates/index.html"} if p in existing})
        block, total = [], 0
        for path in sorted(chosen):
            text = design_kit.shown_text(module, path)
            if total + len(text) > READ_PICK_LIMIT:
                continue
            total += len(text)
            block.append(f"--- {path}\n{text}")
        return "\n".join(block) + "\n\nFile map of the whole module (files not shown above exist; do not rewrite them):\n" + file_index(module) + (LOOK if "templates/base.html" in existing else "")

    def _pick_files(self, run_id: str, module: Path, existing: set[str], known: dict, task: str) -> set[str]:
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("builder")
        system = f"You are the Module Builder of an interactive Bokeh + Flask teaching module.\n{PICK_FORMAT}"
        context = f"Task: {task}\n\nFile map:\n{file_index(module)}\n\nReply in English with the JSON object described in your instructions."
        started = time.monotonic()
        response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
            run_id, "builder", system, ({"role": "user", "content": context},),
            metadata={"json": True, "tier": agent.tier, "key": "file_request", "project_id": run.project_id}))
        reply = parse_agent_reply(response)
        artifact = reply.get("artifact") if isinstance(reply.get("artifact"), dict) else {}
        paths = {p for p in artifact.get("paths", []) if isinstance(p, str) and p in existing
                 and Path(p).suffix in checks.ALLOWED_SUFFIXES}
        self._emit(run_id, "agent.completed", {"agent_id": "builder", "step": "choose files", "usage": response.usage,
                                               "latency_ms": int((time.monotonic() - started) * 1000), "attempts": 1})
        self._emit(run_id, "build.files_read", {"paths": sorted(paths)[:40], "reason": str(artifact.get("reason", ""))[:300]})
        return paths

    @staticmethod
    def _repair_files(module: Path, existing: set[str], output: str, written: set[str]) -> str:
        """What the Builder reads to repair a failure: the files the output names, the module code they import
        (an assertion failure names only the test, never the tab or engine it exercises), then the files this
        change wrote, within READ_PICK_LIMIT characters."""
        named = {p for p in existing if p in output or Path(p).name in output}
        first = related_files(module, named) & existing
        rest = sorted((written & existing) - first)
        blocks, total = [], 0
        for path in sorted(first, key=lambda p: (p not in named, p)) + rest:
            file = module / path
            if not file.is_file() or Path(path).suffix not in checks.ALLOWED_SUFFIXES:
                continue
            text = file.read_text(encoding="utf-8", errors="replace")
            if total + len(text) > READ_PICK_LIMIT:
                continue
            total += len(text)
            blocks.append(f"--- {path}\n{text}")
        return "\n".join(blocks) or ModuleBuilder._files_block(module, existing)

    @staticmethod
    def _comes_and_goes(module: Path, result: dict) -> str:
        """For the Builder: failing tests that pass when run again alone. Without it, it looks for the fault in the science."""
        failed = [t for t in result.get("tests") or [] if t.get("status") in ("FAIL", "ERROR")]
        if result.get("partial") or result.get("with_tab") or not 0 < len(failed) <= 6:  # a partial run is alone already, with a teammate's tab the cause is known; many failures have one cause
            return ""
        try:
            names = rerun_alone(module, failed)
            result["seeds"] = other_seeds(module, [t for t in failed if t["name"] not in names])  # the Tester reads it too
        except Exception:  # a help, never a reason to stop
            return ""
        return (f"{result['seeds']}\n" if result["seeds"] else "") + (
                f"{', '.join(names)}: passes when run again alone with the same code. It depends on random numbers without a fixed seed, or on what "
                "another test leaves behind. Fix that, not the science.\n\n" if names else "")

    def _slow_note(self, run_id: str, module: Path, result: dict) -> str:
        """Once for each piece of work, with a step that is taken anyway, and only about tests it wrote itself."""
        run = self.store.get(run_id)
        start = self._work_start(run)
        if any(e.type == "tests.slow" and (start is None or e.sequence > start.sequence) for e in run.events):
            return ""
        note = slow_tests(result, self._own_tests(run, module, {t["name"] for t in result.get("tests") or []}))
        if note:
            self._emit(run_id, "tests.slow", {"seconds": round(result["duration_ms"] / 1000)})
        return f"{note}\n\n" if note else ""

    def _ask_about_test(self, run_id: str, module: Path, result: dict) -> str:
        """The Tester's word, once, on a test that alone still fails, with the same value to the last digit, after two repairs that changed only code."""
        run = self.store.get(run_id)
        failing = [t for t in result.get("tests") or [] if t.get("status") in ("FAIL", "ERROR")]
        repairs, results = ([e for e in run.events if e.type == kind] for kind in ("build.files_written", "build.checks"))
        repairs = repairs[-2:]
        before = [e for e in results if repairs and e.sequence < repairs[0].sequence][-1:]
        rounds = before + [e for e in results if before and e.sequence > repairs[0].sequence]  # more than three when the last word is a run of all tests
        if len(failing) != 1 or len(rounds) < 3 or colleagues.asked_so_far(run) >= colleagues.PER_RUN:
            return ""
        name, error = failing[0]["name"], str(failing[0].get("error") or "")[:200]
        if not error or any(p.startswith("tests/") for e in repairs for p in [*(e.data.get("files") or []), *(e.data.get("deleted") or [])]) or any(
                error not in str(e.data.get("output")) or failing_names({"output": e.data.get("output")})[0] != {name} for e in rounds) or any(
                e.type == "team.asked" and f"Only {name} still" in str(e.data.get("question")) for e in run.events):
            return ""
        path = module / "tests" / f"{failing[0].get('where', '').split('.')[0]}.py"
        text = checks.test_functions(path.read_text(encoding="utf-8", errors="replace")).get(name, ("",))[0] if path.is_file() else ""
        return "The Tester on this test, which two repairs of the code did not move: " + colleagues.ask(self.w, run_id, "builder", "tester", (
            f"Only {name} still fails, and two repairs of the code changed nothing about its value. Is the test itself right? Work out from the definition what it should "
            "expect, and say which line of the test is wrong, if one is."), f"{text}\n\nThe test output now:\n{str(result.get('output', ''))[-4_000:]}", may_correct=False)

    def _same_failure_note(self, run_id: str, output: str) -> str:
        """When the last repair changed only tests and the same test fails again, the code under test is the likelier cause."""
        run = self.store.get(run_id)
        checks_events = [e for e in run.events if e.type == "build.checks"]
        writes = [e for e in run.events if e.type == "build.files_written" and not str(e.data.get("label")).endswith(": limits")]  # that was no repair
        if len(checks_events) < 2 or not writes:
            return ""
        failing = set(re.findall(r"(?:FAIL|ERROR): (test\w+)", output))
        before = set(re.findall(r"(?:FAIL|ERROR): (test\w+)", str(checks_events[-2].data.get("output", ""))))
        last_files = writes[-1].data.get("files") or []
        # An edit that was refused was never written: it says nothing about the code.
        refused = {name for e in run.events if e.type == "build.repair_refused" and e.sequence > checks_events[-2].sequence for name in e.data.get("tests") or []}
        repeated = sorted((failing & before) - refused)
        if repeated and last_files and all(str(p).startswith("tests/") for p in last_files):
            return (f"\n\nNote: your last repair changed only tests, and {', '.join(repeated[:3])} still fails. The code under test "
                    "(the tab or engine file shown above) is now the likelier cause: read what the test does step by step "
                    "and fix the code so it behaves as the design says, unless the test truly contradicts the design.")
        return ""

    @staticmethod
    def _files_block(module: Path, paths: set[str], only_in: str | None = None) -> str:
        """These files for a prompt. A data file shows only how it begins: the 1.7 MB table of a catalysis module once made a
        request of 1.5 million tokens, which was refused each time the user pressed Keep going (2026-12-28)."""
        chosen = sorted(p for p in paths if only_in is None or p in only_in or Path(p).name in only_in) or sorted(paths)
        blocks = []
        for path in chosen:
            file = module / path
            if not file.is_file():
                continue
            if Path(path).suffix in checks.ALLOWED_SUFFIXES and file.stat().st_size <= READ_ALL_LIMIT:
                blocks.append(f"--- {path}\n{design_kit.shown_text(module, path)}")
            elif Path(path).suffix in SHOWN_AS_TEXT:
                with file.open(encoding="utf-8", errors="replace") as lines:
                    start = lines.read(SHOWN_OF_DATA)
                blocks.append(f"--- {path} ({file.stat().st_size} B; only its beginning is shown: never return this file)\n{start}")
            else:
                blocks.append(f"--- {path} ({file.stat().st_size} B, not text)")
        return "\n".join(blocks)

def plan_cases(test_plan: dict, only: set[str] | None = None) -> str:
    """The test_plan cases as the Builder needs them: id, layer, criteria and what to check."""
    with_test = {c["id"] for c in checks.testable_cases(test_plan)} | {c["id"] for c in test_plan.get("cases", []) if c["layer"] == "smoke"}
    lines = [f"- {c['id']} [{c['layer']}{', edge' if c.get('edge_case') else ''}] ({','.join(c.get('criterion_ids', []))}): {c['description']}"
             + (f" Expects {c['expected']}, worked out from {c['expression']}." if c.get("expression") and c.get("expected") is not None else "")
             + (f" -> {case_test_name(c['id'])}_<what>" if c["id"] in with_test else "")
             for c in test_plan.get("cases", []) if only is None or c["id"] in only]
    skip = test_plan.get("not_runnable") or []
    sizes = [f"- {m['case_id']}: plot {m['plot']} at {m.get('at', 'the point of the case')} is {m['expected']} (tolerance {m.get('tolerance', 'as the case says')}"
             + (f"; from {m['expression']})" if m.get("expression") else "; an estimate: correct it when theory gives another value)")
             for m in test_plan.get("magnitudes") or [] if m.get("case_id") and m.get("expected") is not None and (only is None or m["case_id"] in only)]
    return ("test_plan cases (write a test for each runnable one, under the name after the arrow; a test that checks a second case has its ID in the docstring):\n" + "\n".join(lines)
            + ("\nSizes these cases must pin, computed by the code that fills the plot:\n" + "\n".join(sizes) if sizes else "")
            + (f"\nNot runnable here (no test needed): {'; '.join(map(str, skip))[:600]}" if skip else ""))


def _first_difference(change: dict) -> str:
    """The first line that changed, before and after."""
    rows = [row for row in difflib.ndiff(change["before"].splitlines(), change["after"].splitlines()) if row[2:].strip()]
    old, new = (next((row[2:].strip()[:140] for row in rows if row.startswith(sign)), "") for sign in ("- ", "+ "))
    if change["after"].startswith("("):
        return change["after"].strip("()")
    return f"`{old}` -> `{new}`" if old and new else f"added `{new}`" if new else f"removed `{old}`"


def planned_cases(known: dict) -> tuple[list[dict], list[dict]]:
    """The cases and the criteria of the plan that automated tests can check here."""
    plan, spec = known.get("test_plan") or {}, known.get("task_spec") or {}
    elsewhere = " ".join(map(str, plan.get("not_runnable") or []))
    return ([c for c in plan.get("cases", []) if c.get("layer") != "browser" and c["id"] not in elsewhere],
            [c for c in spec.get("acceptance_criteria", []) if c.get("verification") not in ("manual", "browser_check")])


def _imports(source: str, path: str) -> bool:
    return bool(re.search(rf"\b(?:import|from)\b.*\b{re.escape(Path(path).stem)}\b", source))


def _refusal(moved: dict[str, str], ruling: dict | None, redesign: bool) -> str:
    """What the Builder is told after a refused test edit. It names the line: "changed the numbers" alone was answered with
    the same edit ten times (live, 2026-12-28)."""
    parts = []
    if moved:
        lost = "\n".join(f"- {name}: {why}" for name, why in moved.items())
        parts.append(f"Your earlier repair was refused for these tests, and they are as they were before it:\n{lost}\n" + (
            "You may measure something else, but every number the criterion states stays in the test." if redesign else
            "A limit, seed or input the criterion states stays in the line that uses it. Make the code pass the test as written. Only if a "
            "test contradicts the criterion it checks, correct its expected value and leave everything else in it."))
    if ruling:
        parts.append(f"Your earlier repair changed or removed what {', '.join(ruling['unfair'])} checks (its seed, threshold, inputs or assertions) "
                     f"and was refused. Make the code pass the test as written. The Tester's ruling: {ruling['reason']} {ruling['advice']}".rstrip())
    return "\n\n".join(parts)


def _verdicts(answer: dict, names: list[str]) -> dict[str, dict]:
    """{test: ruling}: one entry may rule on several tests."""
    given = [v for v in answer.get("verdicts") or [] if isinstance(v, dict)]
    ruled = {}
    for verdict in given:
        named = verdict.get("tests") if isinstance(verdict.get("tests"), list) else [verdict.get("test") or verdict.get("tests")]
        ruled |= {name: verdict for name in map(str, named) if name in names}
    return ruled or ({names[0]: given[0]} if len(names) == len(given) == 1 else {})  # one test, one ruling: whatever name it was given


def _shown_change(change: dict) -> str:
    """A changed test for the Tester. A long one is shown as a diff: cut at the start, a limit changed near its end looked
    the same before and after."""
    before, after = change["before"], change["after"]
    if max(len(before), len(after)) <= 3000:
        return f"Test {change['test']} BEFORE:\n{before}\n\nAFTER:\n{after}"
    diff = "\n".join(difflib.unified_diff(before.splitlines(), after.splitlines(), "before", "after", lineterm="", n=6))
    return f"Test {change['test']}, the changed lines (- before, + after):\n{diff}"


def repair_purpose(label: str) -> str:
    """The first repairs, and the first self-fix with its diagnosis, are ordinary. What still fails then is hard: the fast model
    went round five times on four failures of its own making (live, 2026-12-27) where the strong one needs a call or two."""
    round_ = re.search(r"\(self-fix (\d+)\)", label)
    return "hard_repair" if "(continued" in label or (round_ and int(round_.group(1)) >= 2) else "repair"


TRIED_NOTE = ("Earlier diagnoses in this build whose fixes were applied while these tests still fail, so the cause is "
              "elsewhere. Do not repeat them. Consider that the test itself may be wrong: how it finds plot sources or "
              "widgets (walking `.children` misses renderers; `list(layout.select({'type': ColumnDataSource}))` finds them; a class alone raises 'no attribute items'), what it calls, what it reads.\n")


def _tried_note(tried: list[dict]) -> str:
    listed = lambda refused: "\n".join(f"- [{d.get('at_fault')}] {str(d.get('cause', ''))[:300]}" for d in tried if bool(d.get("refused")) == refused)
    applied, refused = listed(False), listed(True)
    return "\n\n".join(part for part in (
        TRIED_NOTE + applied if applied else "",
        "Earlier diagnoses whose fix was refused by the Tester, so it was never tried in full. One of them may be right: then say how the test can check the same "
        "claim correctly.\n" + refused if refused else "") if part)


def _event(result: dict) -> dict:
    """A checks result as an event records it."""
    return {k: v for k, v in result.items() if k not in ("tests", "question", "halted", "page", "seeds")}


def _verdict(result: dict) -> dict:
    """What the checks said after an edit by hand; `app`: the module works, and these plots or tables are hard to read."""
    return {"checks_passed": result["passed"], **({"app": result["app"]} if not result["passed"] and works(result) else {})}


def page(result: dict) -> str:
    return f"{result['page']}\n\n" if result.get("page") else ""


def new_hypothesis(diagnosis: dict, tried: list[dict]) -> bool:
    """A diagnosis that blames something no earlier one did: another kind of fault, or a file none of them named."""
    faults = {d.get("at_fault") for d in tried}
    named = {f for d in tried for f in d.get("files", [])}
    return diagnosis.get("at_fault") not in faults or bool(set(diagnosis.get("files", [])) - named)


def salvage_files(text: str) -> list[dict]:
    """The complete {"path", "content"} objects of a file_set answer that was cut off part way, or has a slip in one of them or between two."""
    text = _fix_escapes(text or "")
    found = re.search(r'"files"\s*:\s*\[', text)
    if not found:
        return []
    decoder, index, files = json.JSONDecoder(strict=False), found.end(), []
    while start := re.compile(r'\{\s*"(?:path|content)"\s*:').search(text, index):
        try:
            item, index = decoder.raw_decode(text, start.start())
        except json.JSONDecodeError:
            index = start.end()  # the object with the slip, or the one the answer was cut in
            continue
        if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("content"), str):
            files.append({"path": item["path"], "content": item["content"]})
    return files


def _keeps_all(before: str, after: str) -> bool:
    """Every number and word of a data file is still there, whatever was added or however it is laid out now."""
    parts = lambda text: Counter(re.findall(r"[\w.+-]+", text))
    return not parts(before) - parts(after)


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def changed_since_attempt(module: Path, attempt: Path) -> list[str]:
    """Files of a kept attempt that are no longer as the rollback left them (nothing is known about older attempts)."""
    try:
        left = json.loads(attempt.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return sorted(path for path, known in left.items() if fingerprint(module / path) != known)


def _read_lock(lock: Path) -> dict | None:
    try:
        return json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
