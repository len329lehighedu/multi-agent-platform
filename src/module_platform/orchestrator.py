"""Explicit orchestration state; model/tool execution will attach here."""

from pathlib import Path

from .agents import AgentCatalog
from . import gitinfo
from .domain import Message, Refused, RunRecord, RunStage, RunStatus
from .store import JsonRunStore
from .store import JsonProjectStore
from .layout import find_entry
from .workspaces import WorkspaceManager, module_files


class Orchestrator:
    def __init__(self, store: JsonRunStore, agents: AgentCatalog, workspaces: WorkspaceManager, projects: JsonProjectStore | None = None):
        self.store = store
        self.projects = projects
        self.agents = agents
        self.workspaces = workspaces

    def create_project(self, name: str, created_by: str = "local-user", module_path: str | None = None):
        """A project whose module lives in the platform (named after the project, so a download unpacks as
        `<Name>/`), or, with `module_path`, in a folder of the developer's own (API only)."""
        from .layout import entry_stem

        project = self.projects.create(name, created_by, module_path)
        if not module_path:
            folder = self.workspaces.project_dir(project.id) / entry_stem(project.name)
            folder.mkdir(parents=True, exist_ok=True)
            project = self.projects.set_module_path(project.id, str(folder))
        else:
            Path(module_path).mkdir(exist_ok=True)
        return project

    def is_external(self, project) -> bool:
        """The module is in a developer's own folder rather than in the platform's data root."""
        return bool(project.module_path) and self.workspaces.root.resolve() not in Path(project.module_path).resolve().parents

    def module_dir(self, project_id: str) -> Path:
        """The project's module folder: its own folder when it has one, else the earlier location in the data root.

        A linked folder that is gone (moved, renamed, a disk not mounted) is never made again: an empty folder in its
        place would turn the next run into the build of a new module."""
        project = self.projects.get(project_id)
        if project.module_path:
            path = Path(project.module_path)
            if not self.is_external(project):
                path.mkdir(parents=True, exist_ok=True)
            return path
        return self.workspaces.project_module(project_id)

    def move_module(self, project_id: str, folder: Path) -> None:
        """The module now lives in `folder` (it was published): the project and its earlier runs work there from now on."""
        for run in self.store.list():
            if run.project_id == project_id:
                run.module_path = str(folder)
                self.store.save(run)
        self.projects.set_module_path(project_id, str(folder))

    def usable_module(self, project_id: str) -> Path:
        """The module folder, refused when agents or a download would work on something that is not a module: a linked
        folder that is missing, or one in the middle of a merge with unresolved files."""
        path = self.module_dir(project_id)
        if not self.is_external(self.projects.get(project_id)):
            return path
        if not path.is_dir():
            raise Refused(f"The module folder is missing: {path}. Put it back where it was, or link the project to its new place.", "folder_missing")
        unresolved = gitinfo.conflicts(path)
        if unresolved:
            raise Refused(f"{', '.join(unresolved[:4])}{'…' if len(unresolved) > 4 else ''} {'has' if len(unresolved) == 1 else 'have'} "
                          "unresolved merge conflicts. Open the folder in GitHub Desktop or your editor, choose what to keep, and commit; "
                          "then come back.", "unresolved_conflicts", files=unresolved)
        return path

    def create_run(self, goal: str, created_by: str = "local-user", provider: str | None = None, project_id: str | None = None,
                   mode: str | None = None, setup: bool = False) -> RunRecord:
        """`mode="change"` on a project that already has module files (an uploaded module) skips planning:
        the run starts in review, ready for direct change requests to the Builder, like after a build.
        `setup=True`: the first message starts the guided setup (brief.py) instead of the plan."""
        goal = goal.strip()
        if not goal:
            raise ValueError("goal is required")
        run = RunRecord.create(goal, created_by.strip() or "local-user")
        if project_id:
            if self.projects is None:
                raise ValueError("projects are not enabled")
            module = self.usable_module(project_id)
            run.project_id, run.module_path = project_id, str(module)
            # A folder with a Bokeh entry is a module to extend; files without one (a dataset) are the input of a new module.
            run.kind = "feature" if module_files(module) and find_entry(module) else "module"
            if mode == "change" and run.kind == "feature":
                run.kind, run.stage, run.status = "change", RunStage.REVIEW, RunStatus.READY_FOR_REVIEW
            run.workspace_path = str(self.workspaces.create(run.id, with_module=False))
            self.projects.touch(project_id)
        else:
            run.workspace_path = str(self.workspaces.create(run.id))
        provided = [f["path"] for f in module_files(run.module_path)] if run.kind == "module" and run.module_path else []
        run.append_event("run.created", {"goal": goal, "created_by": run.created_by, "provider": provider,
                                         "project_id": project_id, "kind": run.kind, **({"provided": provided} if provided else {}),
                                         **({"setup": True} if setup and run.kind != "change" else {})})
        return self.store.create(run)

    def delete_project(self, project_id: str) -> int:
        """Permanently remove a project and all its runs. Returns the number of runs removed.

        A module in its own folder stays on disk: it belongs to the developer. Only a module kept in the
        platform's data root (projects created without a folder) is removed with the project."""
        if self.projects is None:
            raise ValueError("projects are not enabled")
        self.projects.get(project_id)
        runs = [run for run in self.store.list() if run.project_id == project_id]
        if any(run.status == RunStatus.ACTIVE for run in runs):
            raise ValueError("a run in this project is still working; wait for it to finish before deleting")
        for run in runs:
            self.workspaces.delete_run(run.id)
            self.store.delete(run.id)
        self.workspaces.delete_project(project_id)
        self.projects.delete(project_id)
        return len(runs)

    def receive_message(self, run_id: str, content: str, target_agent: str | None = None) -> RunRecord:
        content = content.strip()
        if not content:
            raise ValueError("content is required")
        if target_agent is not None:
            self.agents.get(target_agent)
        run = self.store.get(run_id)
        run.append_message(Message.create("user", content, target_agent=target_agent))
        run.append_event("message.accepted", {"target_agent": target_agent})
        return self.store.save(run)

    def transition(self, run_id: str, stage: str, reason: str) -> RunRecord:
        reason = reason.strip()
        if not reason:
            raise ValueError("reason is required")
        run = self.store.get(run_id)
        run.transition(RunStage(stage), reason)
        return self.store.save(run)
