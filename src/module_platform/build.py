"""Build and revision phases that follow an approved plan.

The Builder returns whole files as a schema-validated `file_set`; the orchestrator
writes them into the run's module workspace, runs the module's own tests as a
subprocess (deterministic, no model tokens) and feeds real failure output back for
at most two repair rounds. The Tester then reports evidence per planned test case.
After a successful build the user can request changes; each revision is applied
and re-checked, and rolled back if it cannot be made to pass.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import shutil
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Condition, Thread
from uuid import uuid4

from . import artifacts as checks
from . import brief
from . import design_kit
from . import drawn
from . import gitinfo
from . import healing
from . import history
from . import layout
from . import loose_ends
from . import reports
from . import shared_files
from . import test_edits
from . import visual
from .domain import Message, Refused, RunEvent, RunRecord, RunStage, RunStatus
from .environment import LIBRARY_PATH, UTF8_ENV, UTF8_TEXT, module_environment_note
from .providers.base import ModelRequest, ModelResponse, ProviderError, _fix_escapes
from .shared_files import ModuleChanged
from .workspaces import (Baseline, Snapshot, file_index, fingerprint, importers, module_files, provided_files, provided_files_note,
                         related_files)
from .workflow import MANAGER, PLANNED_FROM, ArtifactRejected, PlanningWorkflow, _add_usage, condense, parse_agent_reply

MAX_REPAIRS = 2
CHECK_TIMEOUT = 180
OUTPUT_TAIL = 3500

BUILD_FORMAT = """
Build mode: you write real files. Reply with one JSON object and nothing else:
{"message": "at most 80 words: what you wrote or changed. Never claim it works; the orchestrator runs the tests and reports results", "question": null, "handoff_summary": "at most 40 words", "artifact": <file_set described below>}
Every file is complete (never a diff or a fragment). Paths are relative to the module root.
`unfinished`: one line for each thing this answer still needs in a file you did not write, without which what was asked does not work
(a key no other file stores yet, a setting the engine does not read), with that file's path. Say it here, not only in `notes`: you are
then given those files to finish it. [] when nothing is missing.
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
Not fair: a test removed, skipped, expected to fail, left before its assertions, or with its failure caught; a wider tolerance, a longer or shorter run, a smaller step, another seed, input or sample size, or a dropped assertion that
makes the check easier while the module itself still behaves as before; a test "at the defaults" that no longer uses the module's defaults.
After a time-out, fewer iterations or a coarser grid is fair only when no criterion states that size and the limit stays as strict.
A measured value just outside the old limit is no reason by itself. When unsure, it is not fair.
An expected value that is plainly wrong (an index, a count, an arithmetic slip in the test) is corrected fairly when you get the new
value yourself from the definition, even if the module returned it too.
Where a number comes from matters. One an acceptance criterion states belongs to the user and stays. A limit only the test plan or the
test itself has is an estimate made before anything ran, and it can be impossible: two things that differ by definition (ridge with a
small penalty and least squares) do not agree to 1e-6. Then work out what a correct implementation gives here; when it misses the old
limit too, a new limit of that order is fair.
Reply with one JSON object and nothing else:
{"message": "at most 40 words", "question": null, "handoff_summary": "at most 20 words", "artifact": {
  "verdicts": [{"test": "name", "fair": true | false, "reason": "one or two sentences with the theory or the number that decides it"}],
  "advice": "when something is not fair: what to change in the module (estimator, default, algorithm) so the original test passes, or
   that the original limit cannot be met and why (at most 60 words)"}}
"""
DRAWN_FORMAT = """
A fix for the look of a page in a science teaching module changed how something it plots is computed. Every test already passed before
the fix, and the tests may not look at the plot itself, so you decide whether the change may stand.
Judge the code: compare BEFORE with AFTER as mathematics. The problem list says what was asked for, which is not always what was done.
Allowed: the same quantity written another way; a quantity that was missing, empty or raised an error and is now drawn; realistic example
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
  "cause": "one or two plain sentences a scientist who does not program can follow: what goes wrong, and where",
  "at_fault": "code" | "test" | "design" | "request",
  "fix": "the concrete change: which file and function, and what it must do instead (at most 80 words)",
  "files": ["paths to change"]}}
at_fault: "code" when the module's code does not do what the design says; "test" when a test contradicts the design or never performs
the action it checks; "design" when the plan itself cannot work as written, including a test that expects what the mathematics rules
out (a minimum of a quantity that never rises by construction, equality of two things that differ by definition): say what would show
the intended effect; "request" when what was asked cannot be done with this data or method (say what can). Never propose weakening
a scientific check.
"""
UNNAMED_WAIT = 900  # seconds after which an active run that names no server (saved by an earlier version) counts as stopped
CONTINUE_LIMIT = 4  # times a developer can let the Builder continue from a failed attempt in one run
SECOND_OPINIONS = 2  # strong-model readings of a criterion per run; after that the developer is asked
SALVAGE_LIMIT = 5  # calls one file set may take while a cut-off answer keeps adding complete files
GAP_LIMIT = 15  # planned test cases the Builder is asked to cover after QA, at most
JUDGED_CHARS = 10_000  # of one changed test shown to the Tester
VISUAL_ROUNDS = 2  # fixes of what the browser shows before the build reports what is still wrong
AUTO_CONTINUES_MAX = 6  # ... more while each round changes what fails
AUTO_CONTINUES = 2  # times the Builder diagnoses a failing attempt and repairs again on its own before a run fails
QA_FORMAT = """
Verification mode: you cannot run anything yourself. The orchestrator already ran the module's automated tests; their real output is in your context. Reply with one JSON object and nothing else:
{"message": "at most 80 words", "question": null, "handoff_summary": "at most 40 words", "artifact": <qa_report described below>}
Report one result per test_plan case. Mark a case passed only when the test output supports it; a case the automated tests do not exercise (browser, oracle) is not_run with the reason as evidence. Never invent evidence.
"""


REVIEW_FORMAT = """
Visual review: you see screenshots of the module just built, as a learner sees it, and the ui_spec it implements. Report only
problems a learner would notice: the app or a plot missing or empty, text overlapping or cut off, axes without labels or units,
a plot that does not answer its question, two series you cannot tell apart (same colour and line style), a broken layout,
equations shown as raw $...$ or plain text, raw long floats in tables, an app that is not centered or leaves the page width
unused (plots pushed to one side), a time-series plot too narrow to follow the trajectory or whose x-axis stops before the data
ends. Each tab was captured after pressing its buttons with the
default settings (the caption says which): a plot that is still empty, or shows only a flat line, means a default or a callback is
wrong, and that is an issue (name the default to change). A tab whose caption names no button pressed may be empty by design.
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


class ModuleBuilder:
    def __init__(self, workflow: PlanningWorkflow):
        self.w = workflow
        self.store = workflow.orchestrator.store
        self._guard = Condition()  # also signalled when a project is released
        self._writing: set[str] = set()
        # (run, out_dir, tab_titles) -> visual.capture result; set by the API when a browser is available.
        self.screenshots = None
        self._shown: dict[str, dict] = {}  # run -> the files as the Builder saw them, until its answer is written
        self._ends: dict[str, list] = {}  # run -> the module's loose ends before this work (see loose_ends)
        self._controls: dict[str, dict] = {}  # run -> the controls the module had before this work (see drawn.controls)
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
            # Files the developer provided (a dataset) are the module's input, not a module.
            if run.kind == "module" and {f["path"] for f in self.list_files(run)} - set(provided_files(run)):
                raise ValueError("this project already has a module: start a new feature instead")
            self._claim_project(run)
            claimed = True
            moved = self.stale_plan(run)
            run.append_event("plan.approved", {"by": run.created_by})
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
        if Path(path).suffix not in checks.ALLOWED_SUFFIXES:
            raise ValueError(f"file type not allowed (use {', '.join(sorted(checks.ALLOWED_SUFFIXES))})")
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
            self._record_edit(run, "file.edited", {"path": path, "by": author, "edit": edit, "checks_passed": result["passed"]})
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
            self._record_edit(run, "file.edit_reverted", {"edit": edit, "path": meta["path"], "checks_passed": result["passed"]})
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
    def _step_snapshot(run: RunRecord) -> Snapshot:
        """A step inside a change (a visual fix, the test-gap round) is undone on its own, without touching the
        change's snapshot: a feature that failed later must still go back whole, not to the state before that step."""
        return Snapshot(Path(run.workspace_path) / "snapshot-step")

    def can_retry(self, run: RunRecord) -> bool:
        """A build or change that stopped before the Builder had written anything can be run again from its start: the
        approved plan, or the change request."""
        return self._redo(run) is not None

    def _redo(self, run: RunRecord) -> tuple | None:
        """What `retry` runs again, with its arguments."""
        stopped, start = self._stopped(run), self._work_start(run)
        if stopped is None or start is None or self._wrote(run):
            return None
        if start.type == "revision.requested":
            return self._revise, (start.data.get("number"), start.data.get("request", ""))
        return (self._build, None) if stopped.type in self.HALTED and run.stage in (RunStage.REVIEW, RunStage.BUILDING) else None

    @staticmethod
    def _work_start(run: RunRecord) -> RunEvent | None:
        """What the Builder was last asked for: the approved build, or a change after it."""
        return next((e for e in reversed(run.events) if e.type in ("plan.approved", "revision.requested")), None)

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
        way just as failing tests do, so it is read as one of those."""
        event = next(e for e in reversed(run.events) if e.type in ("build.failed", "revision.failed", *self.HALTED))
        if event.type not in self.HALTED:
            return event
        start = self._work_start(run)
        change = start.type == "revision.requested"
        restored = any(e.type == "module.restored" and e.sequence > start.sequence for e in run.events)
        return RunEvent(event.sequence, "revision.failed" if change else "build.failed", event.created_at,
                        {"rolled_back": restored and (change or run.kind == "feature"), **({"number": start.data.get("number")} if change else {})})

    def retry(self, run_id: str) -> RunRecord:
        self.w.claim(run_id)
        claimed = False
        try:
            run = self.store.get(run_id)
            redo = self._redo(run)
            if redo is None:
                raise ValueError("only a build or change that stopped while the Builder was writing can be retried")
            self._claim_project(run)
            claimed = True
            run.append_event("build.retried", {"by": run.created_by})
            run.status = RunStatus.ACTIVE
            self.store.save(run)
            Thread(target=self._guarded, args=(run_id, *redo), daemon=True).start()
        except Exception:
            self.w.release(run_id)
            if claimed:
                self._release_project(run.project_id)
            raise
        return run

    # -- continue after a failure ------------------------------------------

    HALTED = ("agent.failed", "run.interrupted")  # stopped by an exception, or by closing the platform, not by its tests
    TERMINAL = ("build.failed", "revision.failed", "build.completed", "revision.completed")

    def can_continue(self, run: RunRecord) -> bool:
        """A build, feature or change that failed its tests, or was stopped by an exception or a closed platform after the
        Builder wrote its files, can continue from where it stopped: the Builder picks up the attempt (put back from the
        records when it was rolled back) and fixes it with the diagnosis and the developer's note. Only continues after
        failing tests are counted: a spent budget (live audit, 2026-12-27) must not use them up."""
        stopped = self._stopped(run)
        if stopped is None or (stopped.type in self.HALTED and not self._wrote(run)):
            return False
        used = sum(e.type == "build.continued" and not e.data.get("auto") and e.data.get("after") not in self.HALTED for e in run.events)
        if stopped.type not in self.HALTED and used >= CONTINUE_LIMIT:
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
            run.append_event("build.continued", {"after": self._stopped(run).type, **({"note": note.strip()[:1000]} if note.strip() else {})})
            run.status = RunStatus.ACTIVE
            self.store.save(run)
            Thread(target=self._guarded, args=(run_id, self._continue_stopped, (failure.type, note.strip()[:1000])), daemon=True).start()
        except Exception:
            self.w.release(run_id)
            if claimed:
                self._release_project(run.project_id)
            raise
        return run

    def _continue_stopped(self, run_id: str, after: str, note: str) -> None:
        self._undo_unfinished(self.store.get(run_id), "an unfinished change is put back before it continues")
        self._continue(run_id, after, note)

    def _continue(self, run_id: str, after: str, note: str) -> None:
        run = self.store.get(run_id)
        known = self.w.artifacts(run)
        module = self.module_dir(run)
        failure = self._failure(run)
        rolled_back = bool(failure.data.get("rolled_back"))
        label = f"revision {failure.data.get('number')}" if after == "revision.failed" else ("feature" if run.kind == "feature" else "build")
        snapshot = self._change_snapshot(run)
        snapshot.begin({"why": f"continue {label}"})
        attempt = self._attempt_dir(run) if rolled_back else None
        if rolled_back:
            self._watch_ends(run_id, module)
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
        hint = "\n".join(part for part in (
            f"Diagnosis of the earlier attempt: {diagnosis.get('cause', '')} Fix: {diagnosis.get('fix', '')}" if diagnosis else "",
            f"The developer adds: {note}" if note else "") if part)
        if self.store.get(run_id).stage == RunStage.REVIEW:
            self._stage(run_id, RunStage.REPAIR, f"{label}: continuing")
        if self.store.get(run_id).stage in (RunStage.REPAIR, RunStage.BUILDING):
            self._stage(run_id, RunStage.QA, f"{label}: continuing")
        if moved_on:
            hint = "\n".join(part for part in (hint, self._merge_attempt(run_id, module, known, attempt, moved_on, label)) if part)
        written = {"files": [{"path": p} for p in (attempt and [p.relative_to(attempt).as_posix() for p in attempt.rglob("*") if p.is_file()] or [])], "notes": ""}
        # The first round runs the checks as the attempt left them; then the repair rounds follow, with the diagnosis.
        result, written = self._check_and_repair(run_id, module, known, written, f"{label} (continued)", hint=hint,
                                                 allow_question=after == "build.failed")
        result, written = self._keep_fixing(run_id, module, known, result, written, f"{label} (continued)",
                                            allow_question=after == "build.failed")
        if result.get("question"):
            self._ask_criterion(run_id, result["question"], label)
            return
        if after == "build.failed":
            self._finish_build(run_id, module, known, result, run.kind == "feature", restorable=rolled_back, label=label)
            return
        run = self.store.get(run_id)
        number = failure.data.get("number")
        if result["passed"]:
            asked = next((e.data.get("request", "") for e in reversed(run.events) if e.type == "revision.requested"), "")
            result, left, more = self._tie_ends(run_id, module, known, result, label, asked)
            run = self.store.get(run_id)
            files = sorted({p["path"] for p in written["files"] + more})
            snapshot.clear()
            run.append_message(Message.create("agent", f"Revision {number} now passes its checks after continuing from the failed attempt."
                                              + self._still_open(left) + (self._untested(files) if not left else "") + self._gone_controls(run_id, module), agent_id=MANAGER))
            run.append_event("revision.completed", {"number": number, "files": files, "checks_passed": True, "continued": True,
                                                    **({"unfinished": left} if left else {})})
        else:
            self._diagnose(run_id, module, known, result, label)
            self._restore(self.store.get(run_id), f"{label} failed again")
            run = self.store.get(run_id)
            run.append_message(Message.create("agent", f"Revision {number} still fails after continuing, so the module was restored to its previous version.", agent_id=MANAGER))
            run.append_event("revision.failed", {"number": number, "rolled_back": True, "continued": True})
        if run.stage == RunStage.REPAIR:
            run.transition(RunStage.QA, f"{label} checks finished")
        if run.stage != RunStage.REVIEW:
            run.transition(RunStage.REVIEW, f"{label} finished")
        run.status = RunStatus.READY_FOR_REVIEW
        self.store.save(run)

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
                     "these files (complete content). Reply with the JSON object described in your instructions.")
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

    def _diagnose(self, run_id: str, module: Path, known: dict, result: dict, label: str, tried: list | None = None) -> dict | None:
        """Before a failed attempt is given up: why it fails, in plain words, and what would fix it. `tried`: earlier
        diagnoses whose fixes were applied without making the tests pass, so this one looks elsewhere.

        Stored as `build.diagnosed`; the failure card shows it and offers to continue with that fix. Never fatal.
        A result already diagnosed by the self-fix loop (`diagnosed`) is not diagnosed again."""
        if result.get("diagnosed"):
            return None
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("builder")
        composed = self.w.skills.compose(agent, tuple(known.get("task_spec", {}).get("tags", ())))
        existing = {f["path"] for f in self.list_files(run)}
        written = {p for e in run.events if e.type == "build.files_written" for p in (e.data.get("files") or [])}
        context = "\n\n".join([
            f"What was being built: {run.goal[:600]}",
            f"Real test output (tail):\n{str(result.get('output', ''))[-6000:]}",
            "Code (the failing tests, what they exercise, and what this change wrote):\n" + self._repair_files(module, existing, str(result.get("output", "")), written),
            *([TRIED_NOTE + "\n".join(f"{n}. [{d['at_fault']}] {d['cause'][:300]}" for n, d in enumerate(tried, 1))] if tried else []),
            "Reply with the JSON object described in your instructions.",
        ])
        self._emit(run_id, "agent.started", {"agent_id": "builder", "step": "diagnosis", "skills": list(composed.skills),
                                             "references": [], "prompt_tokens_est": composed.tokens_est})
        started = time.monotonic()
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "builder", f"{composed.text}\n\n{DIAGNOSE_FORMAT}", ({"role": "user", "content": context},),
                metadata={"json": True, "tier": agent.tier, "purpose": "diagnosis", "key": "diagnosis", "project_id": run.project_id}))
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
                     "fix": str(artifact.get("fix", ""))[:800], "files": [str(f) for f in artifact.get("files", []) if isinstance(f, str)][:8]}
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
        except Exception as error:
            text = str(error)[:400]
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
        if feature:
            self._change_snapshot(run).begin({"why": "feature"})
        self._build_files(run_id, run, feature, label, module)  # an exception puts a feature back (_guarded)

    def _build_files(self, run_id: str, run: RunRecord, feature: bool, label: str, module: Path) -> None:
        known = self.w.artifacts(run)
        self._watch_ends(run_id, module if feature else None)
        self._stage(run_id, RunStage.BUILDING, "plan approved")
        self._handoff(run_id, "builder", "Write the files from the approved design, then the orchestrator will run the tests." if not feature
                      else "Add the approved feature to the existing module, then the orchestrator will run all tests.")
        context = self._design_context(run, known)
        if feature:
            existing = {f["path"] for f in self.list_files(run)}
            planned = {f["path"] for f in known["design_spec"]["files"]}
            entry = layout.find_entry(module)
            # Callers break when a changed function's signature changes (a tab that starts returning (layout, actions)
            # while the entry still passes it to TabPanel): show them with the files the feature changes.
            must = planned | importers(module, planned & existing) | ({entry} if entry else set())
            context += "\n\nExisting module files (extend them; every existing test must keep passing):\n" + self._read_for(
                run_id, module, existing, known, "Add this feature: " + run.goal, must=must)
            context += "\n\nYour task: write every file listed in design_spec.files (new files, and the complete new content of files you change), integrated with the existing code. The design and the ui_spec describe only what is added or changed: every control, action key, title and plot a file has now stays, with its name and what it does, unless the user asked to remove it. Put the tests of the new feature in a new file under tests/ named after it, and leave the existing test files alone unless the feature changes what they check: teammates may be adding their own. Include tests for the new feature, one test method per runnable test_plan case, named after it (case T-ENG-01 -> test_t_eng_01_<what>). Do not rewrite unrelated files. " + FLOW_TEST + " Reply with the JSON object described in your instructions."
        else:
            context += "\n\nYour task: write every file listed in design_spec.files, complete and consistent with the design and the engine_api. Include the tests named in design_spec so the module's own test suite can run, with one test method per runnable test_plan case, named after it (case TC-ENG-01 -> test_tc_eng_01_<what>). Reply with the JSON object described in your instructions."
        # A feature's design lists existing files it builds on: they need not be rewritten.
        file_set = self._builder(run_id, label, context, known, initial=True,
                                 existing={f["path"] for f in self.list_files(run)} if feature else None)
        self._apply(run_id, module, file_set, label)
        checks_result, file_set = self._check_and_repair(run_id, module, known, file_set, label, allow_question=True)
        if checks_result.get("question"):
            self._ask_criterion(run_id, checks_result["question"], label)
            return
        checks_result, file_set = self._keep_fixing(run_id, module, known, checks_result, file_set, label, allow_question=True)
        if checks_result.get("question"):
            self._ask_criterion(run_id, checks_result["question"], label)
            return
        self._finish_build(run_id, module, known, checks_result, feature, feature)

    def _finish_build(self, run_id: str, module: Path, known: dict, checks_result: dict, feature: bool, restorable: bool,
                      label: str = "build") -> None:
        if not checks_result["passed"]:
            self._diagnose(run_id, module, known, checks_result, label)
            if restorable:
                self._restore(self.store.get(run_id), "failed feature")
            self._finish_failed(run_id, "The feature does not pass its tests yet, so the module was put back to its previous version; the attempt is kept. Keep going and the Builder picks it up with its diagnosis." if feature
                                else "A few tests still fail after the automatic repairs. The files are kept; keep going and the Builder picks up from here with its diagnosis.",
                                rolled_back=feature)
            return
        checks_result, left, _ = self._tie_ends(run_id, module, known, checks_result, label, self.store.get(run_id).goal)
        checks_result, seen = self._visual_check(run_id, module, known, checks_result)
        files = [f["path"] for f in self.list_files(self.store.get(run_id))]
        qa = self._verify_healing(run_id, known, checks_result, files)
        gaps = self._gaps(known, qa)
        if gaps:
            # The Tester found planned cases no test exercises: the Builder writes those tests, then the Tester looks again.
            closed = self._close_gaps(run_id, module, known, gaps)
            if closed:
                checks_result = closed
                files = [f["path"] for f in self.list_files(self.store.get(run_id))]
                qa = self._verify_healing(run_id, known, checks_result, files) or qa
        self._note_for_the_team(run_id, module)
        run = self.store.get(run_id)
        version = self._version(run)
        text = checks.render_build_summary(known["task_spec"], qa, files, checks_result, version)
        features = brief.feature_report(run, known, qa, checks_result.get("tests"))
        if features:
            text += "\n\n" + brief.render_features(features)
        skipped = next((e.data.get("reason", "") for e in reversed(run.events) if e.type == "qa.skipped"), "") if qa is None else ""
        if skipped:
            text += f"\n\nThe Tester's report was not made ({skipped[:200].rstrip('.')}). The automated checks above passed without it."
        if seen:
            text += "\n\n" + seen
        text += self._still_open(left)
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
        if run.stage != RunStage.REVIEW:
            run.transition(RunStage.REVIEW, "build verified")
        run.status = RunStatus.READY_FOR_REVIEW
        self._change_snapshot(run).clear()
        self._step_snapshot(run).clear()
        if run.project_id:  # changes are shown against the first build (an uploaded module has its baseline already)
            baseline = Baseline(self.w.orchestrator.workspaces.project_dir(run.project_id) / "baseline")
            if not baseline.active:
                baseline.take(module, "first build")
        run.append_event("build.completed", {"version": version, "files": files, "checks_passed": True, "kind": run.kind,
                                              "verdict": qa["verdict"] if qa else None, "module_path": str(module),
                                              **({"features": features} if features else {}), **({"unfinished": left} if left else {})})
        self.store.save(run)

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
        """Which tests are named after which planned case (found by code, so the Tester need not guess)."""
        lines = []
        for case in test_plan.get("cases", []):
            stem = case_test_name(case["id"])
            named = [f"{t['name']}: {t['status']}" for t in tests if t["name"] == stem or t["name"].startswith(stem + "_")]
            lines.append(f"- {case['id']}: " + ("; ".join(named) if named else "no test named after it (look for one by what it checks)"))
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
        plan = known["test_plan"]
        cases = {c["id"]: c for c in plan.get("cases", [])}
        skipped = " ".join(map(str, plan.get("not_runnable") or []))
        return [r["case_id"] for r in qa.get("results", []) if r.get("status") == "not_run" and r["case_id"] in cases
                and cases[r["case_id"]]["layer"] != "browser" and r["case_id"] not in skipped][:GAP_LIMIT]

    def _watch_ends(self, run_id: str, module: Path | None) -> None:
        """Remember the controls and the loose ends the module already had (None: a new module): the developer's own are not
        this work's to report. Those the last change left, and the developer was told about, stay open."""
        before = loose_ends.find(module) if module else []
        self._controls[run_id] = drawn.controls(module) if module else {}
        done = next((e for e in reversed(self.store.get(run_id).events) if e.type in ("revision.completed", "build.completed")), None)
        told = " ".join(done.data.get("unfinished") or []) if done else ""
        self._ends[run_id] = [end for end in before if f'"{end["name"]}"' not in told]
        self._left.pop(run_id, None)

    def _gone_controls(self, run_id: str, module: Path) -> str:
        """For the summary of a change: controls the module had before it and has no longer."""
        gone = drawn.gone(self._controls.pop(run_id, {}), module)
        return "\n\nControls that were there before and are gone now (say so if you want them back):\n" + "\n".join(f"- {line}" for line in gone[:12]) if gone else ""

    def _tie_ends(self, run_id: str, module: Path, known: dict, result: dict, label: str, request: str) -> tuple[dict, list[str], list[dict]]:
        """What passing tests do not show: a part this work left unconnected, found by code (`loose_ends`) or named by the
        Builder itself (`unfinished`). The Builder gets one step to finish it, with the files it needs; when that cannot be
        made to pass, the step is undone and the developer is told what does not work yet.

        Returns the checks result, what is still open, and the files the step wrote."""
        def still_open() -> list[str]:
            found = loose_ends.added(self._ends[run_id], module) if run_id in self._ends else []
            return [loose_ends.line(end) for end in found]

        # A feature adds: a control it dropped goes back. What a change request removes may be just what the user asked for.
        dropped = lambda: [f"the module had the control {line} before this change, and it is gone" for line in
                           (drawn.gone(self._controls.get(run_id, {}), module) if self.store.get(run_id).kind == "feature" else [])]
        found, said = still_open() + dropped(), self._left.pop(run_id, [])
        if not found and not said:
            self._ends.pop(run_id, None)
            return result, [], []
        self._emit(run_id, "change.unfinished", {"label": label, "found": found, "said": said})
        self._handoff(run_id, "builder", f"Finish what {label} left unconnected ({len(found) + len(said)}).")
        run = self.store.get(run_id)
        snapshot = self._step_snapshot(run)
        snapshot.begin({"why": "unfinished parts"})
        existing = {f["path"] for f in self.list_files(run)}
        missing = "\n".join(f"- {text}" for text in found + said)
        # The files that name each other's data: the reader, the tabs and engine files the Builder mentions, and what it picks.
        must = {path for path in existing if path.endswith(".py") and re.search(rf"(?<![\w/]){re.escape(path)}\b", missing)}
        step = {"files": []}
        try:
            context = (self._design_context(run, known, condensed=True) + "\n\nCurrent module files:\n"
                       + self._read_for(run_id, module, existing, known, f"Finish this change: {request}\nStill missing:\n{missing}", must=must)
                       + f"\n\nThe user asked for:\n{request}\n\nYour change is written and the tests pass, but these parts are not connected yet, so "
                         f"what the user asked for does not fully work:\n{missing}\n\nYour task: connect each one with the smallest edit, in the file that has "
                         "the data or uses the setting. Do not remove the control or the feature, and do not hide the gap behind a default or an "
                         "error message. A control that is gone comes back beside the new ones, with its title and what it did, unless what the user "
                         "asked for says to remove or replace it. " + FLOW_TEST + " Reply with the JSON object described in your instructions.")
            step = self._builder(run_id, f"{label}: finish", context, known, initial=False, existing=existing, kind="finish")
            self._apply(run_id, module, step, f"{label}: finish")
            after, step = self._check_and_repair(run_id, module, known, step, f"{label}: finish", hint=(
                "The module passed before this step, which connects parts an earlier step left unconnected:\n" + missing
                + "\nIf a new test fails, it most likely shows that the connection is still missing: fix the code."))
        except Exception as error:  # the change itself passes: whatever goes wrong here, it stands and the developer is told
            after = {"passed": False, "output": str(error)}
        if self.store.get(run_id).stage == RunStage.REPAIR:
            self._stage(run_id, RunStage.QA, f"{label}: finish checked")
        if after["passed"]:
            snapshot.clear()
            left = still_open() + self._left.pop(run_id, [])
            result, files = after, step["files"]
        else:
            self._restore(self.store.get(run_id), "the unfinished parts could not be connected", step=True)
            left, files = [line for line in found if line not in dropped()] + said, []  # the summary names those itself
        self._ends.pop(run_id, None)
        self._left.pop(run_id, None)
        self._emit(run_id, "change.finished", {"label": label, "passed": after["passed"], "files": [f["path"] for f in files], "left": left})
        return result, left, files

    @staticmethod
    def _still_open(left: list[str]) -> str:
        if not left:
            return ""
        return ("\n\nNot finished. The tests pass, but these parts are not connected, so they do not work yet:\n" + "\n".join(f"- {line}" for line in left)
                + "\nAsk for them to be finished and the Builder goes on from here.\n\n")

    @staticmethod
    def _untested(files: list[str]) -> str:
        """Said when a change to the module's code came without a test: passing then only means nothing else broke."""
        if any(f.startswith("tests/") for f in files) or not any(f.startswith(("engine/", "tabs/")) and f.endswith(".py") for f in files):
            return ""
        return " No test was written for this change, so the checks only show that what worked before still works: try the change once yourself."

    def _close_gaps(self, run_id: str, module: Path, known: dict, gaps: list[str]) -> dict | None:
        """The Builder writes tests for planned cases nothing exercises; checks and repairs follow. Returns the new checks
        result, or None (the module is put back as it was) when the new tests cannot be made to pass."""
        run = self.store.get(run_id)
        self._emit(run_id, "qa.gaps", {"cases": gaps})
        self._handoff(run_id, "builder", f"Write tests for {len(gaps)} planned case(s) no test exercises yet.")
        snapshot = self._step_snapshot(run)
        snapshot.begin({"why": "test gaps"})
        existing = {f["path"] for f in self.list_files(run)}
        tests = {p for p in existing if p.startswith("tests/")}
        shown = related_files(module, tests, depth=1) & existing
        context = (self._design_context(run, known, condensed=True) + "\n\n" + plan_cases(known["test_plan"], set(gaps))
                   + "\n\nTest names to use: " + ", ".join(f"{g} -> {case_test_name(g)}_<what>" for g in gaps)
                   + "\n\nCurrent tests and the code they exercise:\n" + self._files_block(module, shown - UNREAD)
                   + "\n\nYour task: the Tester found no test for the cases above. Write them, in new test files or by extending existing "
                     "ones (complete content), testing the code as it is. Change only files under tests/. Reply with the JSON object described in your instructions.")
        try:
            fix = self._builder(run_id, "test gaps", context, known, initial=False, existing=existing, kind="tests")
            fix["files"] = [f for f in fix["files"] if f["path"].startswith("tests/")]
            if not fix["files"]:
                raise ArtifactRejected("no test files in the answer")
            self._apply(run_id, module, fix, "test gaps")
            result, _ = self._check_and_repair(run_id, module, known, fix, "test gaps", hint=(
                "These failures come from new tests for planned cases; the module passed before them. If a new test shows a real defect, "
                "fix the code; if the test is wrong, fix the test."))
        except Exception as error:  # extra coverage: whatever goes wrong here, the passing build stands
            result, fix = {"passed": False, "output": str(error)}, {"files": []}
        if self.store.get(run_id).stage == RunStage.REPAIR:
            self._stage(run_id, RunStage.QA, "test gaps checked")
        if not result["passed"]:
            self._restore(self.store.get(run_id), "the new tests could not be made to pass", step=True)
            self._emit(run_id, "qa.gaps_closed", {"passed": False, "files": [f["path"] for f in fix["files"]]})
            return None
        snapshot.clear()
        self._emit(run_id, "qa.gaps_closed", {"passed": True, "files": [f["path"] for f in fix["files"]]})
        return result

    def _restore(self, run: RunRecord, why: str, step: bool = False) -> None:
        """Undo this change (or, with `step`, only the step inside it): every file it wrote goes back to its earlier
        content, files it created are removed.

        Files the change never touched (the developer's own work, data, git) are left exactly as they are, and so are
        files someone else changed after the platform wrote them: their earlier content would undo that work."""
        snapshot, module = (self._step_snapshot(run) if step else self._change_snapshot(run)), self.module_dir(run)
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
        context = (self._design_context(run, known, condensed=True) + "\n\nCurrent module files:\n" + self._read_for(run_id, module, existing, known, request)
                   + f"\n\nChange request from the user:\n{request}\n\nYour task: apply exactly this change with the smallest edit. Return only the files you change or add (complete content) and list removed files in `delete`. Do not alter behaviour the user did not mention; keep the existing tests passing and update a test only if the behaviour it checks was requested to change. "
                   + FLOW_TEST + " Reply with the JSON object described in your instructions.")
        try:
            file_set = self._builder(run_id, f"revision {number}", context, known, initial=False, existing=existing, kind="revision")
            self._apply(run_id, module, file_set, f"revision {number}")
            result, file_set = self._check_and_repair(run_id, module, known, file_set, f"revision {number}")
            result, file_set = self._keep_fixing(run_id, module, known, result, file_set, f"revision {number}")
            ok = result["passed"]
        except ArtifactRejected as error:
            ok, file_set, result = False, None, {"output": str(error)}
        left: list[str] = []
        if ok:
            result, left, more = self._tie_ends(run_id, module, known, result, f"revision {number}", request)
            file_set = {**file_set, "files": file_set["files"] + more}
        run = self.store.get(run_id)
        if not ok:
            if file_set is not None:
                self._diagnose(run_id, module, known, result, f"revision {number}")
            self._restore(self.store.get(run_id), f"revision {number} failed")
            run = self.store.get(run_id)
            run.append_message(Message.create("agent", f"Revision {number} could not be applied safely, so the module was restored to its previous version. Reason: {str(result.get('output', ''))[-400:].strip()}\nThe attempt is kept; keep going and the Builder picks it up.", agent_id=MANAGER))
            run.append_event("revision.failed", {"number": number, "rolled_back": True})
        else:
            files = list(dict.fromkeys(f["path"] for f in file_set["files"]))
            run.append_message(Message.create("agent", f"Revision {number} applied to {len(files)} file(s): {', '.join(files)}. Automated checks: PASSED."
                                              + self._still_open(left) + (self._untested(files) if not left else "") + " Anything else to change?"
                                              + self._gone_controls(run_id, module) + self._changed_expectations(run, module), agent_id=MANAGER))
            run.append_event("revision.completed", {"number": number, "files": files, "checks_passed": True, **({"unfinished": left} if left else {})})
            self._change_snapshot(run).clear()
        if run.stage == RunStage.REPAIR:
            run.transition(RunStage.QA, f"revision {number} checks finished")
        if run.stage != RunStage.REVIEW:
            run.transition(RunStage.REVIEW, f"revision {number} finished")
        run.status = RunStatus.READY_FOR_REVIEW
        self.store.save(run)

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
        stated = set().union(*(checks.statement_numbers(c.get("statement", "")) for c in known["task_spec"].get("acceptance_criteria", [])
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
                found |= {name: "its file is deleted" for name in sorted(gone)}
        return found

    def _test_changes(self, module: Path, result: dict, fix: dict) -> list[dict]:
        """The failing tests this repair changes, deletes or takes the support out from under (see test_edits)."""
        failing, unloaded = failing_names(result)
        tests = [f for f in fix.get("files", []) if f["path"].startswith("tests/") and f["path"].endswith(".py")]
        touched = {f["path"]: f["content"] for f in tests} | {p: None for p in fix.get("delete") or [] if p.startswith("tests/") and p.endswith(".py")}
        changes = []
        for path, after in touched.items():
            if not (module / path).is_file():
                continue
            before = (module / path).read_text(encoding="utf-8", errors="replace")
            whole = Path(path).stem in unloaded  # the file itself failed: none of its tests ran
            found = test_edits.changed_tests(before, after, None if whole else failing, tuple(f["content"] for f in tests if f["path"] != path),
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

    def _judge_tests(self, run_id: str, module: Path, known: dict, result: dict, fix: dict, hint: str = "") -> dict | None:
        """The Tester, on the strong model, rules on a repair that changes what a failing test checks, one call for all of
        them: the Builder does not approve its own test edits. None when no such change; else {"unfair": [tests], "paths": [files], "reason", "advice"},
        with `unfair` empty when every change is fair. Without a readable ruling the change is refused."""
        output = result.get("output", "")
        changes = self._test_changes(module, result, fix)
        if not changes:
            return None
        run = self.store.get(run_id)
        if any(c.get("broken") for c in changes):  # nothing to rule on
            paths = sorted({c["path"] for c in changes if c.get("broken")})
            ruling = {"unfair": [c["test"] for c in changes], "paths": sorted({c["path"] for c in changes}), "fair": {},
                      "reason": f"{', '.join(paths)} would no longer parse", "advice": "Return the whole file as valid Python."}
            self._emit(run_id, "tests.judged", {"tests": ruling["unfair"], **ruling})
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
        criteria = "\n".join(f"- {c['id']}: {c.get('statement', '')}" for c in known.get("task_spec", {}).get("acceptance_criteria", []))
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
                others.append(f"new file {item['path']}\n{item['content'][:3000]}")
            elif not item["path"].startswith("tests/") and (module / item["path"]).is_file():
                before = (module / item["path"]).read_text(encoding="utf-8", errors="replace")
                others.append("\n".join(difflib.unified_diff(before.splitlines(), item["content"].splitlines(), item["path"], item["path"], lineterm="", n=1))[:3000])
        advised = self._criterion_advice(run_id)[0]
        planned = [f"- {case['id']}: {case.get('description', '')}" for case in (known.get("test_plan") or {}).get("cases", [])
                   if any(c["test"].startswith(case_test_name(case["id"])) for c in changes)]
        # Three refusals in a row of the same right correction (live, 2026-12-27): the plan had asked for agreement to 1e-6
        # of two estimators that differ by definition, and the referee was not told where the number came from.
        refused = sum(bool({c["test"] for c in changes} & set(e.data.get("unfair") or [])) for e in run.events if e.type == "tests.judged")
        context = "\n\n".join(part for part in [
            f"Acceptance criteria:\n{criteria}", "Real failures before the change, with the measured values:\n" + "\n".join(digest[:12]),
            *(shown[c["test"]][:JUDGED_CHARS] for c in changes),
            f"The Builder's explanation: {str(fix.get('notes', ''))[:900]}", f"Diagnosis it was given: {hint[:900]}" if hint else "",
            f"An earlier check of the criterion advised: {advised}" if advised else "",
            "What the test plan asks of these tests:\n" + "\n".join(planned) if planned else "",
            (f"You refused {refused} earlier change(s) to these tests, and the module still misses the original limit. Do not repeat yourself: work out the value a "
             "correct implementation gives in this case, from the code and the numbers in the test. If it misses the original limit too, the limit was wrong and a new "
             "one of that order is fair; if it does not, name the exact line of the module that is wrong.") if refused else "",
            "Changes to the module in the same repair:\n" + ("\n".join(others) or "(none)"),
            "Code under test (before the change):\n" + "\n".join(code) if code else "", "Reply with the JSON object described in your instructions."] if part)
        self._emit(run_id, "agent.started", {"agent_id": "tester", "step": "test change review", "skills": [], "references": [],
                                             "prompt_tokens_est": len(JUDGE_FORMAT) // 4})
        names, started = [c["test"] for c in changes], time.monotonic()
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "tester", JUDGE_FORMAT, ({"role": "user", "content": context},),
                metadata={"json": True, "tier": "strong", "key": "test_judgement", "project_id": run.project_id}))
            artifact = parse_agent_reply(response).get("artifact") or {}
            self._emit(run_id, "agent.completed", {"agent_id": "tester", "step": "test change review", "usage": response.usage,
                                                   "latency_ms": int((time.monotonic() - started) * 1000), "attempts": 1})
            verdicts = {v.get("test"): v for v in artifact.get("verdicts", []) if isinstance(v, dict)}
            if len(names) == len(verdicts) == 1:  # one test, one ruling: whatever name it was given
                verdicts = {names[0]: next(iter(verdicts.values()))}
        except Exception as error:
            self._emit(run_id, "agent.completed", {"agent_id": "tester", "step": "test change review", "usage": {}, "latency_ms": int((time.monotonic() - started) * 1000),
                                                   "attempts": 1, "outcome": "unavailable", "error": str(error)[:200]})
            artifact, verdicts = {}, {}
        verdicts |= {name: {"reason": "the change is too long to rule on; change only the lines that are wrong"} for name in too_long}
        unfair = [name for name in names if verdicts.get(name, {}).get("fair") is not True]
        reason = "; ".join(f"{name}: {str(verdicts.get(name, {}).get('reason') or 'no ruling, so the original stands')[:300]}" for name in (unfair or names))
        ruling = {"unfair": unfair, "paths": sorted({c["path"] for c in changes if c["test"] in unfair}), "reason": reason,
                  "advice": str(artifact.get("advice") or "")[:500] if unfair else "",
                  "fair": {name: str(verdicts[name].get("reason") or "")[:300] for name in names if name not in unfair}}
        self._emit(run_id, "tests.judged", {"tests": names, **ruling})
        return ruling

    def _keep_fixing(self, run_id: str, module: Path, known: dict, result: dict, file_set: dict, label: str,
                     allow_question: bool = False) -> tuple[dict, dict]:
        """Tests still failing after the repair rounds: diagnose why, then repair again with that diagnosis, up to
        AUTO_CONTINUES times, before the run is reported as failed. Stops early when the diagnosis says the request
        itself cannot be met as written (only the developer can change that)."""
        attempt, limit, seen, tried, pending = 0, AUTO_CONTINUES, {failing_set(result)}, [], None
        while attempt < limit:
            attempt += 1
            if result.get("passed") or result.get("question"):
                break
            if allow_question and attempt == 1 and not self._asked_before(run_id):
                # Only a criterion test still fails: if the threshold, not the code, is the problem, that is the developer's call.
                proposal = self._criterion_proposal(run_id, module, known, result)
                if proposal:
                    return {**result, "question": proposal}, file_set
            diagnosis, pending = pending or self._diagnose(run_id, module, known, result, label, tried=tried), None
            if diagnosis and diagnosis.get("at_fault") == "request":
                result = {**result, "diagnosed": True}
                break
            if diagnosis:
                tried.append(diagnosis)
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
            if not result.get("passed") and not result.get("question") and attempt == limit and limit < AUTO_CONTINUES_MAX:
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
            # Before the run is reported as failed: a test can fail alone and pass among the others.
            result = {**self._checked(module, known), **({"diagnosed": True} if result.get("diagnosed") else {})}
            self._emit(run_id, "build.checks", {"label": label, "round": MAX_REPAIRS, **{k: v for k, v in result.items() if k not in ("tests", "question")},
                                                "counts": _counts(result.get("tests", []))})
        return result, file_set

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
        attempt, limit = 0, 2
        while True:
            attempt += 1
            try:
                response = self.w.providers[self.w._provider_id(run)].generate(
                    ModelRequest(run_id, "builder", system, tuple(msgs), metadata={"json": True, "tier": agent.tier, **({"purpose": repair_purpose(label)} if kind in ("repair", "visual") else {}), "key": f"file_set:{kind}", "project_id": run.project_id}))
            except ProviderError as error:
                # Cut off at the output limit: keep every file that came through complete and ask only for the rest.
                salvaged = salvage_files(error.partial) if healing.CUT_OFF.search(str(error)) else []
                have = {f["path"] for f in (kept or {}).get("files", [])}
                if not [f for f in salvaged if f["path"] not in have] or attempt >= SALVAGE_LIMIT:
                    raise
                kept = self._merge_file_sets(kept or {"files": [], "notes": "(no notes)"}, {"files": salvaged})
                done = sorted(f["path"] for f in kept["files"])
                remaining = sorted({f["path"] for f in design["files"]} - set(done) - (existing or set())) if design else None
                self._emit(run_id, "build.salvaged", {"label": label, "attempt": attempt, "kept": done, "remaining": remaining})
                if remaining == []:
                    response = ModelResponse(text="", structured_output={"message": "Wrote the designed files.", "artifact": {"files": [], "notes": ""}})
                else:
                    limit = max(limit, attempt + 1)
                    msgs = [{"role": "user", "content": context + "\n\nYour previous answer was cut off at the output limit. These files came through complete and are kept: "
                             + ", ".join(done) + ". Return the same JSON object with `files` holding ONLY "
                             + ("these remaining files: " + ", ".join(remaining) if remaining else "the files you had not written yet")
                             + " (complete content). Write compactly: short docstrings and comments. Do not repeat the kept files."}]
                    continue
            _add_usage(usage, response.usage)
            reply = parse_agent_reply(response)
            checks.strip_folder_prefix(reply["artifact"], Path(run.module_path).name if run.module_path else None)
            if kept is not None and isinstance(reply["artifact"], dict) and isinstance(reply["artifact"].get("files"), list):
                reply["artifact"] = self._merge_file_sets(kept, reply["artifact"])
            if isinstance(reply["artifact"], dict) and existing is not None and isinstance(reply["artifact"].get("files"), list) and len(reply["artifact"]["files"]) > 1:
                dropped = checks.drop_kit_files(reply["artifact"], self.module_dir(run))
                if dropped:
                    self._emit(run_id, "artifact.tidied", {"agent_id": "builder", "name": "file_set", "changes": [f"{path}: the platform's own file, left as it is" for path in dropped]})
            errors = self._validate_file_set(reply["artifact"], design, existing)
            if not errors and run.kind == "module":
                errors = checks.check_kit_usage(reply["artifact"])
            if not errors:
                break
            self._emit(run_id, "artifact.rejected", {"agent_id": "builder", "name": "file_set", "attempt": attempt, "errors": errors[:8],
                                                     **({"reply_head": response.text[:300]} if reply["artifact"] is None else {})})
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
        if run.kind in ("module", "feature") and kind != "revision":
            registered = checks.register_parts(reply["artifact"], known.get("ui_spec"), self.module_dir(run))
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
        files = {f["path"]: f for f in first.get("files", []) if isinstance(f, dict) and "path" in f}
        files.update({f["path"]: f for f in second.get("files", []) if isinstance(f, dict) and "path" in f})
        merged = {**first, **{k: v for k, v in second.items() if k not in ("files", "delete")}, "files": list(files.values())}
        delete = list(dict.fromkeys(list(first.get("delete", []) or []) + list(second.get("delete", []) or [])))
        if delete:
            merged["delete"] = delete
        if not str(merged.get("notes", "")).strip():
            merged["notes"] = first.get("notes", "")
        return merged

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
            # A hidden placeholder (data/.gitkeep) is harmless noise: drop it instead of rejecting the whole file set.
            artifact["files"] = [f for f in artifact["files"] if not checks.hidden_placeholder(f["path"])]
            if not artifact["files"]:
                return ["files: no module files left after dropping hidden placeholder files"]
        return errors or checks.check_file_set(artifact, design, existing)

    def _apply(self, run_id: str, module: Path, file_set: dict, label: str) -> None:
        touched = [item["path"] for item in file_set["files"]] + list(file_set.get("delete", [])) + ["flask_app.py", "command.txt", *design_kit.KIT_FILES]
        if not module.is_dir():
            raise ModuleChanged(f"The module folder is missing: {module}. Put it back, then keep going.")
        seen = self._shown.pop(run_id, None)
        stale = shared_files.changed(module, seen, shared_files.touched(file_set)) if seen is not None else []
        if stale:
            self._emit(run_id, "module.changed_during_run", {"step": label, "files": stale, "asked_again": False})
            raise ModuleChanged(shared_files.stopped(stale))
        run = self.store.get(run_id)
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
                                                    **({"unfinished": file_set["unfinished"]} if file_set.get("unfinished") else {})})

    def _check_and_repair(self, run_id: str, module: Path, known: dict, file_set: dict, label: str,
                          allow_question: bool = False, hint: str = "", result: dict | None = None,
                          redesign: bool = False) -> tuple[dict, dict]:
        self._stage(run_id, RunStage.QA, f"{label}: running tests")
        result = result if result is not None else self._checked(module, known)
        asked, excused = False, set()  # excused: failing tests the Tester agreed to see changed or removed
        for round_number in range(0, MAX_REPAIRS + 1):
            self._emit(run_id, "build.checks", {"label": label, "round": round_number, **{k: v for k, v in result.items() if k not in ("tests", "question")},
                                                "counts": _counts(result.get("tests", []))})
            if result["passed"]:
                break
            # After at least one honest repair, a failure that is only a criterion threshold goes to the human.
            if allow_question and not asked and round_number >= 1 and not self._asked_before(run_id):
                asked = True
                proposal = self._criterion_proposal(run_id, module, known, result)
                if proposal:
                    return {**result, "question": proposal}, file_set
            if round_number == MAX_REPAIRS:
                break
            self._stage(run_id, RunStage.REPAIR, f"{label}: repair round {round_number + 1}")
            existing = {f["path"] for f in self.list_files(self.store.get(run_id))}
            context = (self._design_context(self.store.get(run_id), known, condensed=True)
                       + f"\n\nThe module's automated checks failed. Real output (tail):\n{result['output']}\n\nRelevant files:\n"
                       + self._repair_files(module, existing, result["output"], {f["path"] for f in file_set["files"]})
                       + self._same_failure_note(run_id, result["output"])
                       + (f"\n\n{hint}" if hint else "")
                       + (f"\n\nA stronger reader checked whether the criterion can be met as written, and says it can: {advice}"
                          if (advice := self._criterion_advice(run_id)[0]) else "")
                       + "\n\nYour task: fix the cause of the failure with the smallest edit; return only the files you change (complete content). If a test is wrong because it contradicts the design, or checks the result of an action it never performs (asserts that a model was trained without calling the Train handler), fix the test so it performs the action; never weaken what it asserts about the science, and never change a criterion test's seed, threshold, sample size or inputs to make it pass. Reply with the JSON object described in your instructions.")
            try:
                fix = self._builder(run_id, f"{label} repair {round_number + 1}", context, known, initial=False, existing=existing, kind="repair")
            except Exception as error:
                if not healing.retryable(error):
                    raise
                # A repair answer that never passed its checks loses this round only; the next round starts fresh.
                self._emit(run_id, "build.repair_skipped", {"label": label, "round": round_number + 1, "error": str(error)[:400]})
                continue
            # Moving a criterion test's seed or threshold until it passes is not a fix (a live SEIR run swapped seed 42
            # for 0): refuse it, and let the developer decide on the threshold when the Builder thinks it is the problem.
            # Only the tests that do so are refused; the rest of the repair is kept, and its test edits go to the Tester.
            moved = self._weakened(module, known, result, fix, redesign)
            if moved:
                fix = self._without(module, result, fix, set(moved), set(moved))
            ruling = self._judge_tests(run_id, module, known, result, fix, hint) if fix["files"] or fix.get("delete") else None
            unfair = ruling["unfair"] if ruling else []
            if moved or unfair:
                if unfair:
                    fix = self._without(module, result, fix, {*moved, *unfair}, set(ruling["paths"]), fair=set(ruling["fair"]))
                kept, names = fix["files"], [*moved, *unfair]
                reason = "; ".join([*(f"{name}: {why}" for name, why in moved.items()), *([ruling["reason"]] if unfair else [])])
                self._emit(run_id, "build.repair_refused", {"label": label, "round": round_number + 1, "tests": names, "reason": reason,
                                                            **({"kept": [f["path"] for f in kept]} if kept else {})})
                if not kept and allow_question and not asked and not self._asked_before(run_id):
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
                result = self._run_checks(module)
                continue
            self._stage(run_id, RunStage.QA, f"{label}: re-running tests")
            result = self._checked(module, known, result, excused)
            file_set = {"files": file_set["files"] + fix["files"], "notes": fix["notes"]}
        return result, file_set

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
        return "\n\nTests a repair changed in what they expect:\n" + "\n".join(lines) if lines else ""

    def _moved_starts(self, run: RunRecord, module: Path) -> list[str]:
        """For the summary of a change: controls and example data the module already had that now start at something else."""
        kept, lines = self._change_snapshot(run).folder / "files", []
        for original in sorted(kept.rglob("*.py")) if kept.is_dir() else []:
            path = original.relative_to(kept)
            if path.parts[0] != "tests" and (module / path).is_file():
                lines += [f"{line} ({path.as_posix()})" for line in drawn.moved_starts(original.read_text(encoding="utf-8", errors="replace"),
                                                                                      (module / path).read_text(encoding="utf-8", errors="replace"))]
        return lines[:12]

    def _checked(self, module: Path, known: dict, before: dict | None = None, excused: set[str] = frozenset()) -> dict:
        """`_run_checks`, and what its exit code hides: a planned test that was skipped, and a test that failed `before`
        and is now skipped or gone without the Tester's word (`excused`). unittest calls both a pass.

        The tests that failed `before` run first, and the whole suite only once they pass: in the recorded builds 54 % of
        the repair time went into running everything again to see the same test fail (audit, 2026-12-27). A result with
        `partial` says nothing about the other tests, and only a failing one is ever partial."""
        again = [f"{t['where']}.{t['name']}" for t in (before or {}).get("tests") or []
                 if t.get("status") in ("FAIL", "ERROR", "timeout") and t.get("where") and not t["where"].startswith("unittest.")]
        everything = not (before or {}).get("partial") and len(again) == len((before or {}).get("tests") or [])
        result = self._run_checks(module, again) if again and not everything else {"passed": True}
        if result["passed"] or not result.get("tests") or any(str(t.get("where", "")).startswith("unittest.") for t in result["tests"]):
            result = self._run_checks(module)  # they pass now, or were renamed: every test, the app and its pages
        else:
            result["partial"] = True
        tests = result.get("tests") or []
        if not tests:
            return result
        failed = {t["name"] for t in (before or {}).get("tests") or [] if t.get("status") in ("FAIL", "ERROR", "timeout")
                  and not str(t.get("where", "")).startswith("unittest.")} | set((before or {}).get("must_run") or [])
        skipped = {t["name"] for t in tests if t["status"] in ("skipped", "expected failure")}
        gone = failed - {t["name"] for t in tests} if len(tests) < TESTS_READ else set()
        if not result["passed"]:  # remembered for the round in which everything else passes
            owed = sorted(((failed & skipped) | gone) - excused)
            return {**result, "must_run": owed} if owed else result
        planned = {name for name in skipped if name.startswith(tuple(f"{stem}_" for stem in planned_tests(known))) or name in planned_tests(known)}
        missing = sorted((planned | (failed & skipped) | gone) - excused)
        if not missing:
            return result
        why = (f"\n\nFAILED: {len(missing)} test(s) did not run: {', '.join(missing[:8])}. A planned test, or one that failed before, may not be "
               "skipped, expected to fail or removed. Put it back and make the code pass it.")
        return {**result, "passed": False, "output": result["output"] + why, "must_run": missing}

    # -- visual review -------------------------------------------------------

    def _visual_check(self, run_id: str, module: Path, known: dict, checks_result: dict) -> tuple[dict, str]:
        """Open the built module in a browser; the Designer reviews the screenshots; the Builder fixes what was found.

        What code can see (the app missing from the page, a browser or server error, a missing tab) is looked at again
        after each fix, up to VISUAL_ROUNDS fixes: a module that passes its tests but is blank in the browser is not done
        (a live GP module's plots never drew: "expected a 2D array"). Returns the checks result to verify against and a
        line for the build summary."""
        run = self.store.get(run_id)
        if self.screenshots is None or not run.project_id or self.w._provider_id(run) == "replay" or not layout.has_page(module):
            return checks_result, ""
        ui, spec = known.get("ui_spec") or {}, known.get("task_spec") or {}
        fixed: list[str] = []
        designer_issues: list[dict] = []
        pending: dict | None = None
        for round_number in range(1, VISUAL_ROUNDS + 2):
            try:
                shots = self.screenshots(run, Path(run.workspace_path) / "artifacts" / "screens", [t["title"] for t in ui.get("tabs", [])])
            except Exception as error:  # the review is an extra; a broken browser never fails a build
                shots = {"error": str(error)}
            if shots.get("error"):
                self._step_snapshot(self.store.get(run_id)).clear()  # nothing to judge the last fix by: it stands
                self._emit(run_id, "visual.skipped", {"reason": str(shots["error"])[:300]})
                return checks_result, ""
            found = self._seen_by_code(module, shots)
            self._emit(run_id, "visual.captured", {"round": round_number, "shots": [s["name"] for s in shots["shots"]], "app_rendered": shots["app_rendered"],
                                                   "missing_tabs": shots["missing_tabs"], "console_errors": shots["console_errors"][:5],
                                                   "pressed": shots.get("pressed", {}), "server_errors": shots.get("server_errors", []),
                                                   **({"layout": shots["layout"]} if shots.get("layout") else {})})
            if pending:  # the last fix passed the checks; it stays only if the app still draws as well as before it
                broke = self.broke_in_browser(pending["shots"], shots)
                if broke:
                    # A live MCMC fix's colour column made BokehJS throw "invalid color array": the tests passed and the app was blank.
                    self._restore(self.store.get(run_id), "visual fix broke the app in the browser: " + broke, step=True)
                    done = f" {len(pending['fixed'])} earlier fix(es) are kept." if pending["fixed"] else ""
                    return pending["checks"], (f"Visual review: a fix for the look made the app stop working in the browser ({broke}), "
                                               f"so it was undone and the module is as it was before that fix.{done}")
                self._step_snapshot(self.store.get(run_id)).clear()
                pending = None
            if round_number > VISUAL_ROUNDS:
                if found:
                    return checks_result, (f"Visual review: after {len(fixed)} fix(es) the app still has problems in the browser: "
                                           + "; ".join(i["problem"] for i in found[:3]))
                if designer_issues:  # the last fix's look is checked once more, with nothing left to fix it
                    still = (self._designer_review(run_id, shots, ui, found, earlier=designer_issues, spec=spec) or {}).get("issues", [])
                    self._emit(run_id, "visual.reviewed", {"round": round_number, "verdict": "fix" if still else "looks_right", "issues": still})
                    if still:
                        return checks_result, (f"Visual review: after {len(fixed)} fix(es) the Designer still sees: "
                                               + "; ".join(str(i.get("problem", "")) for i in still[:3]))
                break
            # The Designer judges the look; after a fix of what it found it looks again at those issues only.
            review = (self._designer_review(run_id, shots, ui, found, spec=spec) if round_number == 1 else
                      self._designer_review(run_id, shots, ui, found, earlier=designer_issues, spec=spec) if designer_issues else None)
            designer_issues = (review or {}).get("issues", [])
            issues = (found + designer_issues)[:8]
            self._emit(run_id, "visual.reviewed", {"round": round_number, "verdict": "fix" if issues else "looks_right", "issues": issues})
            if not issues:
                break
            before = {"shots": shots, "checks": checks_result, "fixed": list(fixed)}
            result = self._visual_fix(run_id, module, known, issues, shots)
            if not result:
                return checks_result, "Visual review: issues found but the fix did not pass the checks, so it was undone: " + "; ".join(i["problem"] for i in issues[:3])
            pending = before
            checks_result = result
            fixed += [i["problem"] for i in issues]
        if not fixed:
            return checks_result, "Visual review: the page and every tab look as designed."
        return checks_result, f"Visual review: {len(fixed)} issue(s) found and fixed (" + "; ".join(fixed[:3]) + ")."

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
        found += layout_problems(shots.get("layout") or {})
        return found

    def _designer_review(self, run_id: str, shots: dict, ui: dict, found: list[dict], earlier: list[dict] | None = None, spec: dict | None = None) -> dict | None:
        """The Designer's look at the screenshots. With `earlier` (issues it found before the Builder's fix) it reports
        only those still visible, and nothing new unless it makes a plot unreadable, so the loop ends."""
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("designer")
        composed = self.w.skills.compose(agent, ())
        system = f"{composed.text}\n\n{REVIEW_FORMAT}\nThe `artifact` has these fields (`?` = optional):\n{self.w.schemas.describe('visual_review')}\n"
        notes = [f"ui_spec (condensed):\n{json.dumps(condense('ui_spec', ui), separators=(',', ':'))}" if ui else "No ui_spec (an uploaded module)."]
        criteria = [f"- {c.get('id', '')}: {c.get('statement', '')}" for c in (spec or {}).get("acceptance_criteria", [])]
        if criteria:
            notes.append("Acceptance criteria (settled, do not ask for anything that breaks one):\n" + "\n".join(criteria))
        if earlier:
            notes.insert(0, "These screenshots were taken after the Builder fixed the issues you found before:\n"
                         + "\n".join(f"- {i.get('where', '')}: {i.get('problem', '')}" for i in earlier)
                         + "\nReport only those still visible (verdict looks_right if none is), plus a new issue only if it makes a plot or control unreadable.")
        if found:
            notes.append("Already found by code (do not repeat):\n" + "\n".join(f"- {i['problem']}" for i in found))
        if shots["console_errors"]:
            notes.append("Browser console errors:\n" + "\n".join(f"- {e}" for e in shots["console_errors"][:5]))
        content = [{"type": "text", "text": "\n\n".join(notes)}] + visual.image_blocks(shots["shots"]) + [
            {"type": "text", "text": "Reply with the JSON object described in your instructions."}]
        self._handoff(run_id, "designer", "Review screenshots of the built module against the ui_spec.")
        self._emit(run_id, "agent.started", {"agent_id": "designer", "step": "visual review", "skills": list(composed.skills),
                                             "references": [], "prompt_tokens_est": composed.tokens_est})
        started = time.monotonic()
        try:
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, "designer", system, ({"role": "user", "content": content},),
                metadata={"json": True, "tier": agent.tier, "key": "visual_review", "project_id": run.project_id}))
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

    def _visual_fix(self, run_id: str, module: Path, known: dict, issues: list[dict], shots: dict | None = None) -> dict | None:
        run = self.store.get(run_id)
        snapshot = self._step_snapshot(run)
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
                     "is that they are missing or raise an error. Reply with the JSON object described in your instructions.")
        try:
            fix = self._builder(run_id, "visual fix", context, known, initial=False, existing=existing, kind="visual")
            refused = self._judge_drawn(run_id, module, known, fix, listing)
            if refused:  # once more, told why; what it may not do is left as it was
                fix = self._builder(run_id, "visual fix", context + f"\n\nAn earlier answer was refused: {refused} Fix the other problems and leave "
                                    "that computation exactly as it is in the files above.", known, initial=False, existing=existing, kind="visual")
                if self._judge_drawn(run_id, module, known, fix, listing):
                    raise ValueError("the fix changed what a plot computes, against the criteria")
            self._apply(run_id, module, fix, "visual fix")
            # A fix that breaks a test is repaired, not thrown away (a live fix changed a tab's arguments and broke the entry).
            result, _ = self._check_and_repair(run_id, module, known, fix, "visual fix",
                                               hint="These repairs follow a fix for problems seen in the browser:\n" + listing
                                                    + "\nKeep that fix; repair only what it broke.")
        except Exception as error:  # the review is an extra: whatever goes wrong here, the passing build stands
            result, fix = {"passed": False, "output": str(error)}, {"files": []}
        if self.store.get(run_id).stage == RunStage.REPAIR:
            self._stage(run_id, RunStage.QA, "visual fix checked")
        if not result["passed"]:
            self._restore(self.store.get(run_id), "visual fix broke the checks", step=True)
            self._emit(run_id, "visual.fixed", {"passed": False, "files": [f["path"] for f in fix["files"]]})
            return None
        # The snapshot stays until the next capture shows the app still draws (_visual_check clears or restores it).
        self._emit(run_id, "visual.fixed", {"passed": True, "files": [f["path"] for f in fix["files"]]})
        return result

    def _judge_drawn(self, run_id: str, module: Path, known: dict, fix: dict, listing: str) -> str:
        """Why a fix for the look may not stand: it computes a plotted quantity in a way a criterion rules out. "" when it may. Code finds
        the changed columns; only then does the strong model rule on them. Without a readable ruling the fix is refused."""
        changes = []
        for item in fix.get("files", []):
            if item["path"].endswith(".py") and not item["path"].startswith("tests/") and (module / item["path"]).is_file():
                changes += [{**c, "path": item["path"]} for c in drawn.recomputed((module / item["path"]).read_text(encoding="utf-8", errors="replace"), item["content"])]
        if not changes:
            return ""
        run, started = self.store.get(run_id), time.monotonic()
        criteria = "\n".join(f"- {c['id']}: {c.get('statement', '')}" for c in known.get("task_spec", {}).get("acceptance_criteria", []))
        context = "\n\n".join([f"Acceptance criteria:\n{criteria or '(none: a module written outside the platform)'}", f"Problems the fix answers:\n{listing}",
                               *(f"{c['path']}, plotted column {c['plotted']}\nBEFORE: {c['before'][:1500]}\nAFTER: {c['after'][:1500]}" for c in changes[:12]),
                               "Reply with the JSON object described in your instructions."])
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
        cases = [(case_test_name(c["id"]), [cid for cid in c.get("criterion_ids", []) if cid in ids])
                 for c in (test_plan or {}).get("cases", []) if isinstance(c, dict) and c.get("id")]
        docs = {t["name"]: t.get("doc", "") for t in (tests or test_results(output))}  # the tail may have cut the -v lines
        found: set[str] = set()
        for name in failed:
            matched = [cid for cid in ids if re.search(rf"(^|_){re.escape(cid.lower())}(_|$)", name.lower())]
            if not matched:
                matched = next((crit for stem, crit in cases if crit and (name == stem or name.startswith(stem + "_"))), [])
            if not matched:  # the criterion its docstring names: "T21 (AC2/AC3): the 95% interval covers ..."
                matched = [cid for cid in ids if re.search(rf"\b{re.escape(cid)}\b", docs.get(name, ""))]
            if not matched and not partial:
                return []
            found.update(matched)
        return sorted(found)

    def _asked_before(self, run_id: str) -> bool:
        return any(e.type == "criterion.question" for e in self.store.get(run_id).events)

    def _criterion_proposal(self, run_id: str, module: Path, known: dict, result: dict, first: dict | None = None) -> dict | None:
        """A question for the developer when a criterion, not the code, is the problem; None to keep repairing.

        A fast model gives up on a threshold too soon (live A/B, 2026-12-22: it called one unreachable in half its runs; a
        better estimator met it). So before the developer is interrupted the strong model reads the same evidence
        (`first`: the fast model's proposal); when it disagrees, its reason goes to the next repair instead."""
        find = lambda: self.criterion_failures(result["output"], known["task_spec"], known.get("test_plan"), result.get("tests"))
        ids = find()
        if ids and result.get("partial"):  # another test may crash since: the developer is asked about a threshold only when it is all that is left
            result = self._checked(module, known)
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
            "Reply with the JSON object described in your instructions.",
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
                f"Why: {proposal['reason']}\n\nAccept the new threshold, keep it and let the Builder try again, or stop the build.")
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
            run.append_event("criterion.answered", {"decision": decision, "criterion_id": question["criterion_id"], "by": run.created_by})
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
        if decision == "stop":
            self._finish_build(run_id, module, known, {"passed": False}, feature, restorable)
            return
        if decision == "accept":
            existing = {f["path"] for f in self.list_files(run)}
            context = (f"The user approved a changed acceptance threshold for {question['criterion_id']} ({question['statement']}).\n"
                       f"Measured: {question['measured']}. Change the threshold from {question.get('current')} to {question.get('proposed')}.\n\n"
                       "Test files:\n" + self._files_block(module, {p for p in existing if p.startswith("tests/")}, only_in=question["criterion_id"].lower())
                       + "\n\nYour task: edit only the assertion(s) for this criterion so they check the approved threshold. Change nothing else. Return only the files you change (complete content). Reply with the JSON object described in your instructions.")
            try:
                fix = self._builder(run_id, f"{label}: amend {question['criterion_id']}", context, known, initial=False, existing=existing, kind="amend")
            except Exception as error:  # nothing was changed yet, and going on without it would lose the developer's decision
                self._ask_again(run_id, question, str(error)[:300])
                return
            self._apply(run_id, module, fix, f"{label}: amend {question['criterion_id']}")
            self._emit(run_id, "criterion.amended", {k: question.get(k) for k in ("criterion_id", "measured", "current", "proposed")})
        else:
            self._emit(run_id, "criterion.kept", {"criterion_id": question["criterion_id"]})
        result, file_set = self._check_and_repair(run_id, module, known, {"files": [], "notes": ""}, label, allow_question=False)
        result, _ = self._keep_fixing(run_id, module, known, result, file_set, label)
        self._finish_build(run_id, module, known, result, feature, restorable)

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
        system = f"{composed.text}\n\n{QA_FORMAT}\nThe `artifact` is a qa_report with these fields (`?` = optional):\n{self.w.schemas.describe('qa_report')}\n"
        context = "\n\n".join([
            f"Goal: {run.goal}",
            "task_spec acceptance criteria:\n" + json.dumps(known["task_spec"].get("acceptance_criteria", known["task_spec"]), separators=(",", ":")),
            "test_plan (accepted):\n" + json.dumps(known["test_plan"], separators=(",", ":")),
            "Module files: " + ", ".join(files),
            f"Automated test run: command `{result['command']}` -> {'passed' if result['passed'] else 'failed'}\n{result['output']}",
            *([self._case_map(known["test_plan"], result["tests"])] if result.get("tests") else []),
            *([self._browser_evidence(run)] if self._browser_evidence(run) else []),
            *(["Every test and its result (name [module.Class] docstring: result):\n" + "\n".join(
                f"- {t['name']} [{t['where']}]{(' ' + t['doc']) if t.get('doc') else ''}: {t['status']}" for t in result["tests"])[:9000]]
              if result.get("tests") else []),
            *(["Thresholds the user approved during this build (judge against these):\n" + "\n".join(f"- {a['criterion_id']}: {a['current']} -> {a['proposed']}" for a in self._amendments(run))] if self._amendments(run) else []),
            "Reply with the JSON object described in your instructions.",
        ])
        self._emit(run_id, "agent.started", {"agent_id": "tester", "step": "verify", "skills": list(composed.skills),
                                             "references": list(composed.references), "prompt_tokens_est": composed.tokens_est})
        msgs = [{"role": "user", "content": context}]
        usage: dict = {}
        started = time.monotonic()
        for attempt in (1, 2):
            response = self.w.providers[self.w._provider_id(run)].generate(
                ModelRequest(run_id, "tester", system, tuple(msgs), metadata={"json": True, "tier": agent.tier, "key": "qa_report", "project_id": run.project_id}))
            _add_usage(usage, response.usage)
            reply = parse_agent_reply(response)
            artifact = reply["artifact"]
            errors = ["artifact: a qa_report object is required"] if not isinstance(artifact, dict) else (
                self.w.schemas.validate("qa_report", artifact) or checks.check_qa(known["test_plan"], artifact))
            if not errors:
                break
            self._emit(run_id, "artifact.rejected", {"agent_id": "tester", "name": "qa_report", "attempt": attempt, "errors": errors[:8]})
            if attempt == 2:
                self._emit(run_id, "agent.billed", {"agent_id": "tester", "step": "verify", "usage": usage, "outcome": "rejected"})
                raise ArtifactRejected(f"qa_report rejected after repair: {'; '.join(errors[:3])}")
            msgs += [{"role": "assistant", "content": response.text},
                     {"role": "user", "content": "The qa_report failed these checks. Return the full corrected JSON object.\n- " + "\n- ".join(errors[:8])}]
        run = self.store.get(run_id)
        run.append_message(Message.create("agent", reply["message"], agent_id="tester"))
        run.append_event("agent.completed", {"agent_id": "tester", "step": "verify", "latency_ms": int((time.monotonic() - started) * 1000),
                                             "usage": usage, "attempts": attempt})
        path = Path(run.workspace_path) / "artifacts" / "qa_report.json"
        path.write_text(json.dumps(artifact, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        run.append_event("artifact.accepted", {"agent_id": "tester", "name": "qa_report", "step": "verify", "path": "artifacts/qa_report.json",
                                               "summary": reply["summary"], "artifact": artifact})
        counts = {}
        for result in artifact["results"]:
            counts[result["status"]] = counts.get(result["status"], 0) + 1
        run.append_event("handoff.returned", {"from": "tester", "to": MANAGER,
                                              "summary": f"Verdict: {artifact['verdict'].replace('_', ' ')} ({', '.join(f'{n} {s.replace(chr(95), chr(32))}' for s, n in sorted(counts.items()))})."})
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
            return self._files_block(module, own) + "\n\nAlso in the module, written by the platform (do not rewrite): " + ", ".join(sorted(existing & UNREAD))
        try:
            picked = self._pick_files(run_id, module, existing, known, task)
        except Exception as error:
            if not healing.retryable(error):
                raise
            self._emit(run_id, "build.files_read", {"paths": [], "reason": f"file choice failed ({str(error)[:200]}); reading the required files"})
            picked = set()
        chosen = (picked | {p for p in (must or set()) if p in existing})
        block, total = [], 0
        for path in sorted(chosen):
            file = module / path
            text = file.read_text(encoding="utf-8", errors="replace")
            if total + len(text) > READ_PICK_LIMIT:
                break
            total += len(text)
            block.append(f"--- {path}\n{text}")
        return "\n".join(block) + "\n\nFile map of the whole module (files not shown above exist; do not rewrite them):\n" + file_index(module)

    def _pick_files(self, run_id: str, module: Path, existing: set[str], known: dict, task: str) -> set[str]:
        run = self.store.get(run_id)
        agent = self.w.orchestrator.agents.get("builder")
        system = f"You are the Module Builder of an interactive Bokeh + Flask teaching module.\n{PICK_FORMAT}"
        context = f"Task: {task}\n\nFile map:\n{file_index(module)}\n\nReply with the JSON object described in your instructions."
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

    def _same_failure_note(self, run_id: str, output: str) -> str:
        """When the last repair changed only tests and the same test fails again, the code under test is the likelier cause."""
        run = self.store.get(run_id)
        checks_events = [e for e in run.events if e.type == "build.checks"]
        writes = [e for e in run.events if e.type == "build.files_written"]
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
        chosen = sorted(p for p in paths if only_in is None or p in only_in or Path(p).name in only_in) or sorted(paths)
        blocks = []
        for path in chosen:
            file = module / path
            if file.is_file():
                blocks.append(f"--- {path}\n{file.read_text(encoding='utf-8', errors='replace')}")
        return "\n".join(blocks)

    @staticmethod
    def _run_checks(module: Path, only: list[str] | None = None) -> dict:
        """The module's tests, then its app and pages. `only`: just these tests ("test_file.Class.test"), nothing after them."""
        python = layout.python_for(module)
        # -v names every test with its result, so the Tester can cite evidence per case (dots alone left every QA "blocked").
        command = [python, "-m", "unittest", "discover", "-s", "tests", "-t", "tests", "-v"]
        shown = "python -m unittest discover -s tests" + ("" if python == sys.executable else f" (with {python})")
        if only:
            command = [python, "-c", ONLY_THESE, *only]
            shown = f"python -m unittest, first the {len(only)} test(s) that failed"
        started = time.monotonic()
        if not (module / "tests").is_dir():
            return {"passed": False, "command": shown, "output": "tests/ directory is missing", "duration_ms": 0}
        # Plain output: colour codes (FORCE_COLOR in the server's environment) hide the FAIL lines the platform parses.
        env = {**{k: v for k, v in os.environ.items() if k not in ("FORCE_COLOR", "CLICOLOR_FORCE")},
               **UTF8_ENV, "PYTHONPATH": os.pathsep.join([str(CHECK_HOOKS), str(module)]), "FOUNDRY_STACK_AFTER": str(CHECK_TIMEOUT - 15), "PYTHONDONTWRITEBYTECODE": "1", "PYTHON_COLORS": "0", "NO_COLOR": "1"}
        try:
            done = subprocess.run(command, cwd=module, env=env, capture_output=True, timeout=CHECK_TIMEOUT, **UTF8_TEXT)
            output, passed = (done.stdout + done.stderr), done.returncode == 0
            tests = test_results(output)
            if passed and UNEVEN_SOURCE in output:
                # Bokeh only warns, but the browser then draws nothing or garbage for that plot.
                where = re.search(r"Current lengths: [^\n]*", output)
                output, passed = output + (f"\n\nFAILED: a ColumnDataSource got columns of different lengths ({where.group(0) if where else 'see the warning above'}). "
                                           "The plot that uses it will not draw correctly in the browser. Assign the whole `source.data = dict(...)` at once "
                                           "with columns of equal length, never one column at a time."), False
            entry = layout.find_entry(module) if not only else None
            if passed and entry:
                # Unit tests cannot see Bokeh's own checks (callback signatures, bad properties) or a broken page:
                # load the app the way `bokeh serve` does, then render every page of the Flask app.
                loaded = subprocess.run([python, "-c", layout.APP_LOAD_CHECK, str(module), entry], cwd=module, env=env,
                                        capture_output=True, timeout=CHECK_TIMEOUT, **UTF8_TEXT)
                shown += f" + load {entry} as a Bokeh app" + (" + render the Flask pages" if (module / "flask_app.py").is_file() else "")
                if loaded.returncode != 0:
                    output, passed = (output + "\n" + loaded.stdout + loaded.stderr), False
        except subprocess.TimeoutExpired as error:
            output, passed = _timeout_report(error), False
            tests = _finished(error)
        return {"passed": passed, "command": shown, "output": _tail(reports.plain(output).strip()), "tests": tests, "duration_ms": int((time.monotonic() - started) * 1000)}


VERBOSE_LINE = re.compile(r"^(test\w*) \(([\w.]+)\)(?:\n(?!test\w* \()([^\n]*?))? \.\.\. ", re.M)
# A test's result follows its " ... ", but whatever the module prints while the test runs comes in between.
VERBOSE_STATUS = re.compile(r"(?:^|(?<=\.\.\. ))(?:(ok|FAIL|ERROR|expected failure|unexpected success)[ \t]*$|(skipped)\b)", re.M)


def plan_cases(test_plan: dict, only: set[str] | None = None) -> str:
    """The test_plan cases as the Builder needs them: id, layer, criteria and what to check."""
    lines = [f"- {c['id']} [{c['layer']}{', edge' if c.get('edge_case') else ''}] ({','.join(c.get('criterion_ids', []))}): {c['description']}"
             for c in test_plan.get("cases", []) if only is None or c["id"] in only]
    skip = test_plan.get("not_runnable") or []
    sizes = [f"- {m['case_id']}: plot {m['plot']} at {m.get('at', 'the point of the case')} is {m['expected']} (tolerance {m.get('tolerance', 'as the case says')})"
             for m in test_plan.get("magnitudes") or [] if m.get("case_id") and m.get("expected") is not None and (only is None or m["case_id"] in only)]
    return ("test_plan cases (write a test for each runnable one):\n" + "\n".join(lines)
            + ("\nSizes these cases must pin, computed by the code that fills the plot:\n" + "\n".join(sizes) if sizes else "")
            + (f"\nNot runnable here (no test needed): {'; '.join(map(str, skip))[:600]}" if skip else ""))


def _first_difference(change: dict) -> str:
    """The first line that changed, before and after."""
    rows = [row for row in difflib.ndiff(change["before"].splitlines(), change["after"].splitlines()) if row[2:].strip()]
    old, new = (next((row[2:].strip()[:140] for row in rows if row.startswith(sign)), "") for sign in ("- ", "+ "))
    if change["after"].startswith("("):
        return change["after"].strip("()")
    return f"`{old}` -> `{new}`" if old and new else f"added `{new}`" if new else f"removed `{old}`"


def planned_tests(known: dict) -> list[str]:
    """How the tests of the plan are named: after a case or a criterion that automated tests can check here."""
    plan, spec = known.get("test_plan") or {}, known.get("task_spec") or {}
    elsewhere = " ".join(map(str, plan.get("not_runnable") or []))
    return ([case_test_name(c["id"]) for c in plan.get("cases", []) if c.get("layer") != "browser" and c["id"] not in elsewhere]
            + [case_test_name(c["id"]) for c in spec.get("acceptance_criteria", []) if c.get("verification") not in ("manual", "browser_check")])


def failing_names(result: dict) -> tuple[set[str], set[str]]:
    """(tests that fail, test files that failed as a whole). A suite that ran out of time names the test it was in; an
    import error or a failing setUpClass names no test, so every test of that file counts."""
    output = reports.plain(str(result.get("output", "")))
    names = set().union(*reports.failing_tests(output)) | set(result.get("must_run") or [])
    names |= {t["name"] for t in result.get("tests") or [] if t.get("status") in ("FAIL", "ERROR", "timeout")}
    names |= set(re.findall(r"while running (test\w*)", output))
    loader = set(re.findall(r"^ERROR: (\w+) \(unittest\.loader\._FailedTest", output, re.M))
    fixtures = {part for where in re.findall(r"^ERROR: (?:setUp|tearDown)(?:Class|Module) \(([\w.]+)\)", output, re.M) for part in where.split(".")}
    return names - loader, loader | fixtures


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


def _shown_change(change: dict) -> str:
    """A changed test for the Tester. A long one is shown as a diff: cut at the start, a limit changed near its end looked
    the same before and after."""
    before, after = change["before"], change["after"]
    if max(len(before), len(after)) <= 3000:
        return f"Test {change['test']} BEFORE:\n{before}\n\nAFTER:\n{after}"
    diff = "\n".join(difflib.unified_diff(before.splitlines(), after.splitlines(), "before", "after", lineterm="", n=6))
    return f"Test {change['test']}, the changed lines (- before, + after):\n{diff}"


def case_test_name(case_id: str) -> str:
    return "test_" + re.sub(r"[^a-z0-9]+", "_", case_id.lower()).strip("_")


def test_results(output: str) -> list[dict]:
    """Every test of a `unittest -v` run: name, module.Class, first docstring line and result."""
    text, found = reports.plain(output), []
    heads = list(VERBOSE_LINE.finditer(text))
    for index, m in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        status = VERBOSE_STATUS.search(text, m.end(), end)
        if status:
            found.append({"name": m.group(1), "where": m.group(2).rsplit(".", 1)[0],
                          **({"doc": m.group(3).strip()[:160]} if m.group(3) else {}), "status": status.group(1) or status.group(2)})
    return found[:TESTS_READ]


TESTS_READ = 400  # test results kept of one run
# The same names and import path as `unittest discover -s tests -t tests -v`, for a few tests by name.
ONLY_THESE = "import os, sys, unittest; sys.path.insert(0, os.path.abspath('tests')); unittest.main(module=None, argv=['unittest', '-v', *sys.argv[1:]])"
UNEVEN_SOURCE = "ColumnDataSource's columns must be of the same length"
RELEASE_WAIT = 3.0  # seconds a request waits for a run of the same project that is finishing
CHECK_HOOKS = Path(__file__).parent / "check_hooks"  # sitecustomize: errors a handler shows in a status Div reach the test output


def _partial(error: subprocess.TimeoutExpired) -> str:
    return reports.plain("".join(part.decode("utf-8", "replace") if isinstance(part, bytes) else (part or "") for part in (error.stdout, error.stderr)))


def _finished(error: subprocess.TimeoutExpired) -> list[dict]:
    """The tests of a suite that ran out of time: those that finished, and the one it was in (status "timeout")."""
    partial = _partial(error)
    done = test_results(partial)
    running = next(((name, where) for name, where in reversed(re.findall(r"^(test\w*) \(([\w.]+)\)", partial, re.M))
                    if name not in {t["name"] for t in done}), None)
    return done + ([{"name": running[0], "where": running[1].rsplit(".", 1)[0], "status": "timeout"}] if running else [])


def _timeout_report(error: subprocess.TimeoutExpired) -> str:
    """A suite that ran out of time: which test was running when it stopped and which had finished (from the -v output so far)."""
    partial = _partial(error)
    done = test_results(partial)
    started = re.findall(r"^(test\w*) \(([\w.]+)\)", partial, re.M)
    running = next((f"{name} ({where})" for name, where in reversed(started) if name not in {t["name"] for t in done}), None)
    stack = slow_stack(partial)
    return (f"tests timed out after {CHECK_TIMEOUT}s" + (f" while running {running}" if running else "") + f"; {len(done)} test(s) had finished. "
            "Every test must finish in seconds: make the slow test and the code it calls fast (fewer iterations, a smaller grid or "
            "sample, a cached result, a warm start), without weakening what it asserts."
            + (f"\n\nWhere the time was going when it stopped (most recent call first):\n{stack}" if stack else "")
            + "\n\n" + partial.split("Timeout (", 1)[0][-2500:])


def slow_stack(output: str, limit: int = 10) -> str:
    """The main thread's stack from the check hook's faulthandler dump: the module's own frames, plus the library call
    it was inside (the first frame), so the Builder sees which line spent the time."""
    dump = output.split("Timeout (", 1)
    if len(dump) < 2:
        return ""
    thread = re.split(r"\n\s*\n|\nThread 0x", dump[1].split("most recent call first):", 1)[-1])[0]
    frames = re.findall(r'File "([^"]+)", line (\d+) in (\w+)', thread)
    kept = [f for index, f in enumerate(frames) if index == 0 or not LIBRARY_PATH.search(f[0])]
    return "\n".join(f"  {path.rsplit('/', 2)[-2] + '/' + path.rsplit('/', 1)[-1] if '/' in path else path}:{line} in {name}"
                     for path, line, name in kept[:limit])


def _counts(tests: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for test in tests:
        counts[test["status"]] = counts.get(test["status"], 0) + 1
    return counts


def failing_set(result: dict) -> frozenset:
    """What fails: each failing test with its kind of error, or the first line of the output when nothing is named
    (a timeout, a load error)."""
    output = reports.plain(str(result.get("output", "")))
    found = set()
    for block in re.split(r"\n={60,}\n", output)[1:]:
        head = re.match(r"(FAIL|ERROR): (\w+)", block)
        if head:
            error = re.findall(r"^(\w+(?:Error|Exception))\b", block, re.M)
            found.add((head.group(2), error[-1] if error else head.group(1)))
    return frozenset(found) or frozenset([output.strip()[:160]])


def repair_purpose(label: str) -> str:
    """The first repairs, and the first self-fix with its diagnosis, are ordinary. What still fails then is hard: the fast model
    went round five times on four failures of its own making (live, 2026-12-27) where the strong one needs a call or two."""
    round_ = re.search(r"\(self-fix (\d+)\)", label)
    return "hard_repair" if "(continued" in label or (round_ and int(round_.group(1)) >= 2) else "repair"


def failure_digest(output: str) -> str:
    """One line per failing test: the test, the error, and the deepest line of the module's own code in its traceback.
    The tail alone shows only the last traceback, so repairs fixed one failure per round."""
    lines = []
    for block in re.split(r"\n={60,}\n", output)[1:]:
        head = re.match(r"(FAIL|ERROR): (\w+) \(([\w.]+)\)", block)
        if not head:
            continue
        body = block.split("\n" + "-" * 70, 1)[-1]
        frames = [f for f in re.findall(r'File "([^"]+)", line (\d+), in (\w+)(?:\n    (?!File ")\s*(\S[^\n]*))?', body)
                  if not LIBRARY_PATH.search(f[0])]
        error = next((l.strip() for l in reversed(body.strip().splitlines()) if re.match(r"\s*\w+(\.\w+)*(Error|Exception|Warning)?:|\s*\w+Error\b", l)), "")
        where = f" [at {Path(frames[-1][0]).name}:{frames[-1][1]} in {frames[-1][2]}]" if frames else ""
        code = frames[-1][3][:160] if frames else ""
        if code:
            where += f" at the line `{code}`"
        # "unexpected attribute 'text' to Button" reads like Button(text=...), but on a line that only reads `.text` it is
        # the wrong object (a live Haiku build rewrote the tab's buttons six times; the test had picked the wrong child).
        wrong = re.search(r"unexpected attribute '(\w+)' to (\w+)", error)
        if wrong and code and f"{wrong.group(2)}(" not in code and f".{wrong.group(1)}" in code:
            where += f" (this line reads .{wrong.group(1)} on a {wrong.group(2)}: it holds the wrong widget, so fix how it is looked up)"
        lines.append(f"- {head.group(1)} {head.group(2)} ({head.group(3).rsplit('.', 1)[0]}): {error[:200]}{where}")
    return f"{len(lines)} failing test(s):\n" + "\n".join(lines[:20]) if len(lines) > 1 else ""


def _tail(output: str) -> str:
    """The end of the output, where a failure's traceback is; with -v the long list of passing tests is cut first.
    With several failures a digest of all of them comes first."""
    digest = "\n\n".join(part for part in (failure_digest(output), hook_reports(output)) if part)
    if digest:
        room = max(OUTPUT_TAIL - len(digest) - 2, 1200)
        return digest + "\n\n" + _tail_only(output, room)
    return _tail_only(output, OUTPUT_TAIL)


SQUEEZED = 0.3  # the widest plot of a tab under this share of the app's width: the layout does not stretch
OFF_CENTER = 0.2  # left and right space differing by more than this share of the width: content pushed to one side


WIDTHS = {"wide": " on a large screen", "narrow": " in a narrow window"}


def layout_problems(measured: dict) -> list[dict]:
    """Layout faults the browser measured (visual.capture's `layout`): plots squeezed into a sliver of the page or pushed
    past its right edge, an empty side, controls cut off. A Designer may miss them; code does not. Each kind of
    fault is reported once per tab, with the first width that has it."""
    found = []
    for title, m in measured.items():
        if not isinstance(m, dict):
            continue
        kinds = {}
        for key in ("", *WIDTHS):
            for kind, problem in _layout_at(title, m.get(key) or {} if key else m, key):
                kinds.setdefault(kind, problem)
        found += kinds.values()
    return found


def _layout_at(title: str, m: dict, key: str) -> list[tuple[str, dict]]:
    found, at = [], WIDTHS.get(key, "")
    if m.get("plots"):
        app, widest = m.get("app_width") or 0, m.get("widest_plot") or 0
        where = f"tab {title}" if title else "Bokeh app"
        if app and widest < SQUEEZED * app and key != "narrow":  # two small plots side by side are fine there
            root = f" (the app's tabs are {m['root_width']}px wide)" if m.get("root_width") else ""
            found.append(("squeezed", {"where": where, "problem": f"The plots are squeezed{at}: the widest is {widest}px of the {app}px the app has{root}.",
                          "fix": "Give every container from the root down to the figures sizing_mode=\"stretch_width\": "
                                 "Tabs(..., sizing_mode=\"stretch_width\"), the tab's row and its plot column, and each figure; "
                                 "only the controls column keeps width=CONTROL_WIDTH."}))
        left, right = m.get("left_gap"), m.get("right_gap")
        if app and left is not None and right is not None and abs(left - right) > OFF_CENTER * app:
            side = "left" if left < right else "right"
            found.append(("side", {"where": where, "problem": f"The content sits against the {side} edge{at}: {left}px of space on the left, {right}px on the right.",
                          "fix": "Center it and use the page width: the root Tabs, the tab's row and its plot column get "
                                 "sizing_mode=\"stretch_width\" so the plots fill the space beside the controls column."}))
        if m.get("past_right_edge"):
            found.append(("edge", {"where": where, "problem": f"{m['past_right_edge']} plot(s) run past the right edge of the app{at}.",
                          "fix": "Fixed widths add up to more than the page: give plots sizing_mode=\"stretch_width\" instead of width=..., "
                                 "or put diagnostics in a column instead of a row."}))
        if m.get("cut_controls"):
            found.append(("cut", {"where": where, "problem": f"{m['cut_controls']} control(s) lose their right end{at}: the column is narrower than its widgets with their margins.",
                          "fix": "Give the controls column width=CONTROL_WIDTH + 20 for widgets of width=CONTROL_WIDTH, "
                                 "without overflow hidden and without its own sizing_mode."}))
    return found


TRIED_NOTE = ("Earlier diagnoses in this build; their fixes were applied and these tests still fail, so the cause is "
              "elsewhere. Do not repeat them. Consider that the test itself may be wrong: how it finds plot sources or "
              "widgets (walking `.children` misses renderers; `list(layout.select({'type': ColumnDataSource}))` finds them; a class alone raises 'no attribute items'), what it calls, what it reads.\n")


def new_hypothesis(diagnosis: dict, tried: list[dict]) -> bool:
    """A diagnosis that blames something no earlier one did: another kind of fault, or a file none of them named."""
    faults = {d.get("at_fault") for d in tried}
    named = {f for d in tried for f in d.get("files", [])}
    return diagnosis.get("at_fault") not in faults or bool(set(diagnosis.get("files", [])) - named)


HOOK_LINE = "[platform check hook]"


def hook_reports(output: str, limit: int = 1800) -> str:
    """Errors the app showed in a status text while the tests ran (printed by check_hooks), each once, with the end of
    its traceback. They sit among the passing tests, which the tail cuts, so they are lifted out here."""
    blocks, seen = [], set()
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith(HOOK_LINE):
            continue
        message = line[len(HOOK_LINE):].strip()
        if message in seen:
            continue
        seen.add(message)
        block, rest = [message], lines[index + 1:index + 40]
        if rest and rest[0].startswith("Traceback"):
            frames = []
            for follow in rest[1:]:
                frames.append(follow)
                if not follow.startswith(" "):
                    break
            block += frames[-5:]
        blocks.append("\n".join(block))
    if not blocks:
        return ""
    return ("Errors the app caught and showed in a status text while the tests ran (printed by the platform):\n"
            + "\n\n".join(blocks))[:limit]


def _tail_only(output: str, limit: int) -> str:
    if len(output) <= limit:
        return output
    details = output.find("\n" + "=" * 70)
    if 0 <= details and len(output) - details <= limit:
        return "(passing tests listed above cut)" + output[details:]
    return output[-limit:]


def salvage_files(text: str) -> list[dict]:
    """The complete {"path", "content"} objects of a file_set answer that was cut off part way."""
    text = _fix_escapes(text or "")
    found = re.search(r'"files"\s*:\s*\[', text)
    if not found:
        return []
    decoder, index, files = json.JSONDecoder(strict=False), found.end(), []
    while True:
        while index < len(text) and text[index] in " \t\r\n,":
            index += 1
        if index >= len(text) or text[index] != "{":
            break
        try:
            item, index = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            break  # the object the answer was cut in
        if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("content"), str):
            files.append({"path": item["path"], "content": item["content"]})
    return files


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
