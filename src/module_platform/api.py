"""Thin Flask adapter over the orchestration domain."""

from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import time
import urllib.request
from dataclasses import asdict
from pathlib import Path
from collections.abc import Mapping

from flask import Flask, Response, jsonify, render_template, request, stream_with_context

from .agents import AgentCatalog
from .orchestrator import Orchestrator
from .servers import LiveServer
from .store import JsonProjectStore, JsonRunStore, ProjectNotFound, RunNotFound
from .workspaces import Baseline, WorkspaceManager, fingerprint, module_files as list_module_files, resolve_module_path
from . import transfer
from . import gitinfo
from . import recovery
from . import diagnostics
from .layout import COMMANDS, COMMANDS_BOKEH_ONLY, COMMANDS_OWN_PAGE, SELF_START_MARK, entry_stem, find_entry, has_page, python_for
from .domain import Refused, RunStatus
from .providers import AnthropicProvider, OpenAIProvider, ReplayProvider
from .providers.base import ProviderError
from .workflow import PlanningWorkflow
from .skills import SkillLibrary
from . import artifacts as checks
from .artifacts import ArtifactSchemas
from .build import ModuleBuilder
from .preview import PreviewManager
from . import visual
from .environment import available_packages
from .native import refused
from . import readiness
from . import brief
from . import reports
from . import board
from .team import TeamService
from .team_api import team_routes


ROOT = Path(__file__).resolve().parents[2]
KEY_NAMES = {"claude": "CLAUDE_API_KEY", "openai": "OPENAI_API_KEY"}


def load_env(root: Path) -> None:
    """Settings from .env; what the shell already sets wins. utf-8-sig: Notepad may put a byte-order mark first."""
    from dotenv import load_dotenv
    load_dotenv(Path(root) / ".env", encoding="utf-8-sig")


def provider_notice(wanted: str | None, in_use: str) -> str | None:
    """Plain words for "you asked for live agents and are not getting them", or None. Without a key every run is the recorded
    demo, which ends in a finished module and so looked like success."""
    if not wanted or wanted == in_use:
        return None
    instead = ("runs replay a recorded demo, whatever you ask for" if in_use == "replay" else f"runs use {in_use}")
    if wanted in KEY_NAMES:
        return (f"No API key for {wanted}, so {instead}. Put your key after {KEY_NAMES[wanted]}= in the .env file in the platform's folder, "
                "then stop the platform and start it again.")
    return f"MODULE_FOUNDRY_PROVIDER={wanted} in .env is not claude, openai or replay, so {instead}."


def create_app(project_root: Path | None = None, data_root: Path | None = None, providers: dict | None = None, stream_poll: float = 0.25, previews: PreviewManager | None = None,
               modules_root: Path | None = None) -> Flask:
    root = Path(project_root or ROOT)
    load_env(root)
    data = Path(data_root or os.environ.get("MODULE_FOUNDRY_DATA", root / "var"))
    orchestrator = Orchestrator(
        JsonRunStore(data / "runs", LiveServer(data / "servers")),
        AgentCatalog.load(root / "config" / "agents"),
        WorkspaceManager(data / "workspaces"),
        JsonProjectStore(data / "projects"),
    )
    if providers is None:
        providers = {"replay": ReplayProvider(root / "config" / "replay" / "demo.json", delay=float(os.environ.get("REPLAY_DELAY", "1.2")))}
        if os.environ.get("OPENAI_API_KEY"):
            providers["openai"] = OpenAIProvider()
        if os.environ.get("CLAUDE_API_KEY"):
            providers["claude"] = AnthropicProvider(ledger_path=data / "spend.json", debug_dir=data / "debug")
    # A paid provider is used only when MODULE_FOUNDRY_PROVIDER names it; the default is the free replay.
    wanted_provider = os.environ.get("MODULE_FOUNDRY_PROVIDER", "").strip().lower() or None
    default_provider = wanted_provider or "replay"
    if default_provider not in providers:
        default_provider = next(iter(providers))
    skills = SkillLibrary(root / "config" / "skills")
    skills.validate(orchestrator.agents)
    schemas = ArtifactSchemas.load(root / "config" / "schemas")
    workflow = PlanningWorkflow(orchestrator, providers, default_provider, skills, schemas)
    workflow.setup.recover()
    builder = ModuleBuilder(workflow)
    builder.recover_stopped()
    previews = previews or PreviewManager()
    loaded = readiness.platform_version(root)

    def screenshots(run, out_dir, tab_titles):
        """Start the module's preview and capture the page and each tab (visual review after a build)."""
        module = orchestrator.module_dir(run.project_id)
        log = orchestrator.workspaces.project_dir(run.project_id) / "preview-bokeh.log"
        with previews.hold(run.project_id):
            for last in (False, True):  # a second time when its server was closed meanwhile (the preview was started again, or stopped)
                info = previews.start(run.project_id, module, orchestrator.workspaces.project_dir(run.project_id))
                if info["state"] != "running":
                    return {"error": f"the preview did not start: {info.get('message')}"}
                start = log.stat().st_size if log.is_file() else 0
                result = visual.capture(info["url"], out_dir, tab_titles)
                if not visual.lost_server(result):
                    break
                if last:  # nothing it saw says anything about the module, so no agent is sent to repair it
                    return {"error": "the module's page lost its connection twice"}
        if log.is_file() and "error" not in result:
            with log.open(encoding="utf-8", errors="replace") as handle:
                handle.seek(start)
                result["server_errors"] = visual.server_errors(handle.read())
        return result

    if visual.available():
        builder.screenshots = screenshots
    app = Flask(__name__, template_folder=str(root / "apps" / "web" / "templates"), static_folder=str(root / "apps" / "web" / "static"))
    app.config["MAX_CONTENT_LENGTH"] = transfer.MAX_UPLOAD_BYTES + 10 * 1024 * 1024
    # Each module is a repository of its own next to the platform, never inside it.
    team = TeamService(orchestrator, builder, previews, Path(modules_root or os.environ.get("MODULE_FOUNDRY_MODULES") or root.parent / "modules").expanduser().absolute(),
                       [root, data])
    app.extensions["module_foundry"] = {"builder": builder, "workflow": workflow, "orchestrator": orchestrator, "team": team}

    @app.get("/")
    def home():
        return render_template("index.html")

    def error(code: str, message: str, status: int):
        return jsonify(error={"code": code, "message": message}), status

    def json_object() -> Mapping:
        payload = request.get_json(silent=True)
        if payload is None:
            return {}
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object")
        return payload

    @app.errorhandler(RunNotFound)
    def missing(_exception):
        return error("run_not_found", "run was not found", 404)

    @app.errorhandler(ProjectNotFound)
    def missing_project(_exception):
        return error("project_not_found", "project was not found", 404)

    @app.errorhandler(ValueError)
    def invalid(exception):
        return error("invalid_request", str(exception), 400)

    @app.errorhandler(Refused)
    def refused(exception):
        return jsonify(error={"code": exception.code, "message": str(exception), **exception.data}), 409

    def file_text(target: Path):
        """A module file as text, with its hash: the editor sends it back so a save never overwrites a newer version."""
        return Response(target.read_text(encoding="utf-8", errors="replace"), mimetype="text/plain", headers={"X-File-Hash": fingerprint(target)})

    @app.get("/api/v1/health")
    def health():
        return jsonify(status="ok", service="module-foundry")

    @app.get("/api/v1/config")
    def config():
        return jsonify(providers=[{"id": name} for name in providers], default_provider=default_provider,
                       wanted_provider=wanted_provider, notice=provider_notice(wanted_provider, default_provider) or updated())

    @app.get("/api/v1/readiness")
    def ready():
        return jsonify(readiness.look(provider_notice(wanted_provider, default_provider), default_provider))

    @app.post("/api/v1/readiness/github")
    def sign_in_to_github():
        if request.remote_addr not in ("127.0.0.1", "::1"):  # the page opens on this computer
            return error("local_only", "Sign in on the computer the platform runs on.", 403)
        return jsonify(signed_in=readiness.sign_in())

    @app.get("/api/v1/agents")
    def agents():
        provider = providers.get(default_provider)
        describe = getattr(provider, "describe", None)
        return jsonify(items=[{**item, **(describe(item["tier"]) if describe else {})} for item in orchestrator.agents.public_definitions()])

    @app.post("/api/v1/runs")
    def create_run():
        payload = json_object()
        provider = payload.get("provider") or default_provider
        if provider not in providers:
            raise ValueError(f"provider is not available: {provider}")
        run = orchestrator.create_run(str(payload.get("goal", "")), str(payload.get("created_by", "local-user")), provider,
                                      payload.get("project_id") or None, payload.get("mode") or None, payload.get("setup") is True)
        return jsonify(run.to_dict()), 201

    def run_summary(run, name):
        return {"id": run.id, "name": name, "goal": run.goal, "kind": run.kind, "status": run.status.value, "stage": run.stage.value,
                "created_at": run.created_at, "updated_at": run.updated_at,
                "built": board.has_module(run), "needs_you": board.needs_you(run)}

    def can_spend(run) -> bool:
        """The run's provider would take another call now (its budget was raised, or it has none)."""
        ledger = getattr(providers.get(workflow._provider_id(run)), "ledger", None)
        if ledger is None:
            return True
        try:
            ledger.check(run.project_id)
        except ProviderError:
            return False
        return True

    def updated() -> str | None:
        return readiness.UPDATED if readiness.platform_version(root) != loaded else None

    def before_going_on(run) -> str | None:
        """What to know before the next build or change starts, or None. It is said and refuses nothing."""
        if run.status == RunStatus.ACTIVE:
            return None
        said, types = [updated()], {e.type for e in run.events}
        change = builder.has_build(run)
        ledger = getattr(providers.get(workflow._provider_id(run)), "ledger", None)
        if ledger is not None and (change or "plan.ready" in types and "plan.approved" not in types):
            usual = reports.usual_cost(orchestrator.store.list(), change)
            if usual is not None and (left := ledger.left(run.project_id)) < usual:
                said.append(f"${left:.2f} is left of the spending limit, and {'a change' if change else 'a build'} usually costs about ${usual:.2f} here, so it may stop part way. "
                            "You can go on, or ask the owner to raise the limit first.")
        return " ".join(filter(None, said)) or None

    def project_spend(project_id: str):
        ledger = getattr(providers.get("claude"), "ledger", None)
        return ledger.snapshot()["by_project"].get(project_id, 0.0) if ledger else None

    def project_summary(project):
        runs = [r for r in orchestrator.store.list() if r.project_id == project.id]
        module = orchestrator.module_dir(project.id)
        files = len(list_module_files(module))
        state = board.project_state(runs, files, project_spend(project.id))
        external = orchestrator.is_external(project)
        names = board.run_names(runs, project.name)
        return {**project.to_dict(), **state, "runs": [run_summary(r, names[r.id]) for r in runs], "run_count": len(runs), "files": files,
                "module_dir": str(module), "external": external, "folder_missing": external and not module.is_dir(), "entry": find_entry(module), "has_page": has_page(module),
                "python": python_for(module) if files else None, "download_name": entry_stem(project.name)}

    app.register_blueprint(team_routes(team, project_summary))

    @app.get("/api/v1/runs/<run_id>/report")
    def run_report(run_id: str):
        return jsonify(reports.run_report(orchestrator.store.get(run_id)))

    @app.get("/api/v1/reports")
    def usage_report():
        runs = orchestrator.store.list()
        project_id = request.args.get("project_id")
        if project_id:
            runs = [r for r in runs if r.project_id == project_id]
        return jsonify(reports.aggregate(runs, include_replayed=request.args.get("include_replayed") == "1"))

    @app.get("/api/v1/spend")
    def spend():
        ledger = getattr(providers.get("claude"), "ledger", None)
        return jsonify(spend=ledger.snapshot() if ledger else None)

    @app.get("/api/v1/projects")
    def list_projects():
        return jsonify(items=[project_summary(p) for p in orchestrator.projects.list()])

    @app.post("/api/v1/projects")
    def create_project():
        payload = json_object()
        name, folder = str(payload.get("name", "")).strip(), None
        if payload.get("module_path"):
            # API only: a module in the developer's own folder; never inside the platform or its data root.
            path, _existing = resolve_module_path(str(payload["module_path"]), [root, data])
            folder = str(path)
            name = name or path.name
        project = orchestrator.create_project(name, str(payload.get("created_by", "local-user")), folder)
        return jsonify(project_summary(project)), 201

    @app.post("/api/v1/projects/upload")
    def upload_project():
        """An existing module, uploaded as a folder (many files with relative paths) or as one .zip.

        The files are copied into the platform; agents change this copy, never the developer's original."""
        uploaded = request.files.getlist("files")
        if not uploaded:
            raise ValueError("choose a module folder or a .zip file to upload")
        entries, suggested = transfer.read_upload([(item.filename or "", item.read()) for item in uploaded])
        name = str(request.form.get("name", "")).strip() or (suggested or "")
        project = orchestrator.create_project(name, str(request.form.get("created_by", "local-user")))
        module = orchestrator.module_dir(project.id)
        transfer.write_module(module, entries)
        Baseline(orchestrator.workspaces.project_dir(project.id) / "baseline").take(module, "upload")
        return jsonify(project_summary(project)), 201

    @app.get("/api/v1/projects/<project_id>/download")
    def download_project(project_id: str):
        project = orchestrator.projects.get(project_id)
        module = orchestrator.usable_module(project_id)
        if not list_module_files(module):
            raise ValueError("this project has no module files yet")
        name = entry_stem(project.name)
        payload = transfer.zip_module(module, name, extra=_commands_for(module))
        return Response(payload, mimetype="application/zip",
                        headers={"Content-Disposition": transfer.attachment(project.name, name)})

    def _commands_for(module: Path) -> dict[str, str]:
        """command.txt for the download when the module has none (nothing is written into the module)."""
        if (module / "command.txt").exists():
            return {}
        entry = find_entry(module)
        if not entry:
            return {}
        if has_page(module) and entry != "main.py":
            own = SELF_START_MARK not in (module / "flask_app.py").read_text(encoding="utf-8", errors="replace")
            return {"command.txt": COMMANDS_OWN_PAGE.replace("{entry}", entry) if own else COMMANDS}
        return {"command.txt": COMMANDS_BOKEH_ONLY.replace("{entry}", "." if entry == "main.py" else entry)}

    @app.post("/api/v1/module-folder")
    def check_module_folder():
        """What creating a project with this folder would do, before it is created."""
        path, existing = resolve_module_path(str(json_object().get("module_path", "")), [root, data])
        return jsonify(path=str(path), exists=path.exists(), has_files=existing, entry=find_entry(path) if existing else None,
                       has_page=has_page(path) if existing else False, git=gitinfo.status(path) if path.exists() else {"repo": False, "changes": []})

    @app.get("/api/v1/projects/<project_id>/changes")
    def module_changes(project_id: str):
        """Read-only. In the platform: files changed since the upload or the first build. In the developer's
        own folder: files that differ from the last commit of its git repository."""
        project = orchestrator.projects.get(project_id)
        module = orchestrator.module_dir(project_id)
        if orchestrator.is_external(project):
            return jsonify({**gitinfo.status(module), "since": "last commit"})
        baseline = Baseline(orchestrator.workspaces.project_dir(project_id) / "baseline")
        return jsonify(repo=False, branch=None, since=baseline.label(), changes=baseline.changes(module))

    @app.get("/api/v1/projects/<project_id>/files")
    def project_files(project_id: str):
        """The module's files, readable before any run exists (an existing module just opened)."""
        orchestrator.projects.get(project_id)
        return jsonify(items=list_module_files(orchestrator.module_dir(project_id)))

    @app.get("/api/v1/projects/<project_id>/files/<path:file_path>")
    def project_file(project_id: str, file_path: str):
        orchestrator.projects.get(project_id)
        if not checks.safe_relative_path(file_path):
            raise ValueError("invalid file path")
        target = orchestrator.module_dir(project_id) / file_path
        if not target.is_file():
            return error("file_not_found", "file was not found", 404)
        return file_text(target)

    @app.put("/api/v1/projects/<project_id>/files/<path:file_path>")
    def save_project_file(project_id: str, file_path: str):
        """A manual edit of a module that has no run yet (just linked or uploaded)."""
        payload = json_object()
        return jsonify(builder.save_project_file(project_id, file_path, payload.get("content"), str(payload.get("by", "local-user")), base_hash(payload)))

    @app.post("/api/v1/projects/<project_id>/revert-edit")
    def revert_project_edit(project_id: str):
        return jsonify(builder.revert_project_edit(project_id, str(json_object().get("edit", ""))))

    def base_hash(payload: Mapping) -> str | None:
        return str(payload["base_hash"]) if payload.get("base_hash") is not None else None

    @app.get("/api/v1/projects/<project_id>/diff")
    def module_diff(project_id: str):
        project, module = orchestrator.projects.get(project_id), orchestrator.module_dir(project_id)
        path = str(request.args.get("path", ""))
        # A linked module's hidden files (.gitignore) are among its changes, so their diff can be read too.
        if not checks.safe_relative_path(path) and not (orchestrator.is_external(project) and path in
                                                        {c["path"] for c in gitinfo.status(module)["changes"]}):
            raise ValueError("invalid file path")
        if orchestrator.is_external(project):
            return Response(gitinfo.diff(module, path), mimetype="text/plain")
        return Response(Baseline(orchestrator.workspaces.project_dir(project_id) / "baseline").diff(module, path), mimetype="text/plain")

    @app.get("/api/v1/projects/<project_id>")
    def get_project(project_id: str):
        return jsonify(project_summary(orchestrator.projects.get(project_id)))

    @app.get("/api/v1/projects/<project_id>/preview")
    def preview_status(project_id: str):
        orchestrator.projects.get(project_id)
        if not builder.writing(project_id):
            previews.refresh(project_id, orchestrator.module_dir(project_id), orchestrator.workspaces.project_dir(project_id))
        return jsonify(previews.status(project_id, orchestrator.module_dir(project_id), orchestrator.workspaces.project_dir(project_id)))

    @app.post("/api/v1/projects/<project_id>/preview")
    def preview_start(project_id: str):
        orchestrator.usable_module(project_id)
        return jsonify(previews.start(project_id, orchestrator.module_dir(project_id), orchestrator.workspaces.project_dir(project_id)))

    @app.delete("/api/v1/projects/<project_id>/preview")
    def preview_stop(project_id: str):
        orchestrator.projects.get(project_id)
        previews.stop(project_id)
        return jsonify(stopped=True)

    @app.delete("/api/v1/projects/<project_id>")
    def delete_project(project_id: str):
        previews.stop(project_id)
        team.end_review(project_id)
        return jsonify(deleted=True, runs_removed=orchestrator.delete_project(project_id))

    @app.get("/api/v1/runs")
    def list_runs():
        return jsonify(items=[run.to_dict() for run in orchestrator.store.list()])

    @app.get("/api/v1/runs/<run_id>")
    def get_run(run_id: str):
        run = orchestrator.store.get(run_id)
        can_retry = workflow.can_retry(run) or builder.can_retry(run) or builder.can_continue(run)
        return jsonify({**run.to_dict(), "can_retry": can_retry, "recovery": recovery.explain(run, can_retry, can_spend(run)), "brief": brief.latest(run),
                        "stale": builder.stale_plan(run), "notice": before_going_on(run)})

    @app.get("/api/v1/runs/<run_id>/problem-report")
    def problem_report(run_id: str):
        """A text file for whoever helps: what was asked, where it stopped and why, the last steps, the versions; no keys."""
        run = orchestrator.store.get(run_id)
        can_retry = workflow.can_retry(run) or builder.can_retry(run) or builder.can_continue(run)
        changes = gitinfo.status(Path(run.module_path)) if run.module_path else None
        text = diagnostics.report(run, root, can_retry, workflow._provider_id(run), visual.available(), changes)
        return Response(text, mimetype="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="problem-report-{run.id[:8]}.md"'})

    @app.post("/api/v1/runs/<run_id>/messages")
    def add_message(run_id: str):
        payload = json_object()
        run = orchestrator.receive_message(run_id, str(payload.get("content", "")), payload.get("target_agent"))
        return jsonify(run.to_dict()), 201

    @app.post("/api/v1/runs/<run_id>/chat")
    def chat(run_id: str):
        payload = json_object()
        content = str(payload.get("content", ""))
        current = orchestrator.store.get(run_id)
        if current.project_id:
            orchestrator.usable_module(current.project_id)
        if builder.pending_criterion(current):
            raise ValueError("answer the criterion question first: accept, keep or stop")
        run = builder.revise(run_id, content) if builder.has_build(current) else workflow.submit(run_id, content)
        return jsonify(run.to_dict()), 202

    @app.post("/api/v1/runs/<run_id>/brief")
    def answer_brief(run_id: str):
        """Confirm the open brief, or refine it for another round (guided setup)."""
        run = workflow.setup.answer(run_id, dict(json_object()))
        return jsonify({**run.to_dict(), "brief": brief.latest(run)}), 202

    @app.post("/api/v1/runs/<run_id>/approve")
    def approve(run_id: str):
        run = builder.approve(run_id)
        return jsonify({**run.to_dict(), "stale": builder.stale_plan(run)}), 202

    @app.post("/api/v1/runs/<run_id>/criteria")
    def edit_criterion(run_id: str):
        """Reword one criterion of a plan that waits for approval: {"criterion_id", "statement"}."""
        payload = json_object()
        run = workflow.edit_criterion(run_id, str(payload.get("criterion_id", "")), str(payload.get("statement", "")))
        return jsonify({**run.to_dict(), "stale": builder.stale_plan(run)})

    @app.post("/api/v1/runs/<run_id>/criterion")
    def answer_criterion(run_id: str):
        payload = json_object()
        return jsonify(builder.answer_criterion(run_id, str(payload.get("decision", "")), str(payload.get("note", ""))[:500]).to_dict()), 202

    @app.post("/api/v1/runs/<run_id>/retry")
    def retry(run_id: str):
        run = orchestrator.store.get(run_id)
        if run.project_id:
            orchestrator.usable_module(run.project_id)
        payload = request.get_json(silent=True) or {}
        payload = payload if isinstance(payload, dict) else {}
        note = str(payload.get("note", ""))[:1000]
        if payload.get("restart") is True:  # write this part again from the clean module, with the approved plan
            return jsonify(builder.retry(run_id, note, restart=True).to_dict()), 202
        if workflow.can_retry(run):  # a planning step failed: run it again, keeping the accepted artifacts
            return jsonify(workflow.retry(run_id, note).to_dict()), 202
        if builder.can_continue(run):  # tests failed after repairs: continue from the attempt, with the diagnosis and the note
            return jsonify(builder.continue_fix(run_id, note).to_dict()), 202
        return jsonify(builder.retry(run_id, note).to_dict()), 202

    @app.post("/api/v1/runs/<run_id>/stop")
    def stop(run_id: str):
        """The person changed their mind: the agents stop after what they are in the middle of, and the module goes back to how it was."""
        orchestrator.store.get(run_id)
        return jsonify(workflow.stop(run_id).to_dict()), 202

    @app.post("/api/v1/runs/<run_id>/accept")
    def accept(run_id: str):
        """Keep work that was handed over with open points as it is."""
        return jsonify(builder.accept(run_id).to_dict())

    @app.post("/api/v1/runs/<run_id>/undo")
    def undo(run_id: str):
        """Put the module back to how it was before work that was handed over with open points."""
        return jsonify(builder.undo(run_id).to_dict())

    @app.get("/api/v1/runs/<run_id>/files")
    def module_files(run_id: str):
        return jsonify(items=builder.list_files(orchestrator.store.get(run_id)))

    @app.get("/api/v1/runs/<run_id>/files/<path:file_path>")
    def module_file(run_id: str, file_path: str):
        run = orchestrator.store.get(run_id)
        if not checks.safe_relative_path(file_path):
            raise ValueError("invalid file path")
        target = builder.module_dir(run) / file_path
        if not target.is_file():
            return error("file_not_found", "file was not found", 404)
        return file_text(target)

    @app.put("/api/v1/runs/<run_id>/files/<path:file_path>")
    def save_module_file(run_id: str, file_path: str):
        payload = json_object()
        return jsonify(builder.save_file(run_id, file_path, payload.get("content"), str(payload.get("by", "local-user")), base_hash(payload)))

    @app.post("/api/v1/runs/<run_id>/revert-edit")
    def revert_module_edit(run_id: str):
        return jsonify(builder.revert_edit(run_id, str(json_object().get("edit", ""))))

    @app.get("/api/v1/runs/<run_id>/events")
    def events(run_id: str):
        try:
            after = int(request.args.get("after", 0))
        except ValueError as exception:
            raise ValueError("after must be an integer") from exception
        if after < 0:
            raise ValueError("after must be non-negative")
        run = orchestrator.store.get(run_id)
        return jsonify(items=[event.__dict__ if hasattr(event, "__dict__") else {
            "sequence": event.sequence, "type": event.type, "created_at": event.created_at, "data": event.data
        } for event in run.events if event.sequence > after])

    @app.get("/api/v1/runs/<run_id>/artifacts")
    def run_artifacts(run_id: str):
        return jsonify(workflow.artifacts(orchestrator.store.get(run_id)))

    @app.get("/api/v1/runs/<run_id>/events/stream")
    def event_stream(run_id: str):
        orchestrator.store.get(run_id)
        try:
            cursor = max(int(request.args.get("after", 0)), int(request.headers.get("Last-Event-ID", 0)))
        except ValueError as exception:
            raise ValueError("after must be an integer") from exception

        def generate():
            nonlocal cursor
            deadline, told = time.monotonic() + 900, 0
            while time.monotonic() < deadline:
                run = orchestrator.store.get(run_id)
                fresh = [event for event in run.events if event.sequence > cursor]
                for event in fresh:
                    cursor = event.sequence
                    yield f"id: {event.sequence}\nevent: run_event\ndata: {json.dumps(asdict(event))}\n\n"
                if run.status == RunStatus.ACTIVE:
                    told, lines = workflow.activity.since(run_id, told)
                    if lines:  # no id: a connection that is made again gets the lines of now, not the ones it missed
                        yield f"event: activity\ndata: {json.dumps(lines)}\n\n"
                if run.status != RunStatus.ACTIVE and not fresh:
                    yield "event: end\ndata: {}\n\n"
                    return
                time.sleep(stream_poll)

        return Response(stream_with_context(generate()), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/v1/runs/<run_id>/transitions")
    def transition(run_id: str):
        payload = json_object()
        run = orchestrator.transition(run_id, str(payload.get("stage", "")), str(payload.get("reason", "")))
        return jsonify(run.to_dict())

    return app


def startup_notes(provider: str, wanted: str | None, browser: bool, packages: dict) -> list[str]:
    """What a developer must know before the first run; each of these used to degrade silently on a fresh clone."""
    notes = [f"Agents: {provider}" + (" (a free recorded run; set MODULE_FOUNDRY_PROVIDER=claude for live agents)" if provider == "replay" and not wanted else "")]
    notice = provider_notice(wanted, provider)
    if notice:
        notes.append(f"WARNING: {notice}")
    notes.append("Browser check after a build: on" if browser else
                 "WARNING: the browser check is off, so a module can pass its tests and still be blank. Install Google Chrome, "
                 f"or run: {_this_python()} -m playwright install chromium")
    blocked = refused()
    if blocked:
        notes.append(f"WARNING: this computer refuses to load {', '.join(sorted(blocked))} ({next(iter(blocked.values()))}). "
                     "Agents build without it where they can; see \"When Windows blocks a file\" in docs/user-guide.md.")
    missing = [name for name in ("numpy", "scipy", "pandas", "scikit-learn") if name not in packages and name not in blocked]
    if missing:
        notes.append(f"WARNING: agents cannot use {', '.join(missing)} (not installed). Run: {_this_python()} -m pip install -r requirements.lock.txt")
    return notes


def _this_python() -> str:
    """The interpreter to type in a command: a plain `python` is usually another one, without the platform's packages."""
    try:
        return str(Path(sys.executable).relative_to(Path.cwd()))
    except ValueError:
        return f'"{sys.executable}"' if " " in sys.executable else sys.executable


def chosen_port() -> int:
    text = os.environ.get("PORT", "").strip() or "8080"
    if not text.isdecimal() or not 0 < int(text) < 65536:
        sys.exit(f"PORT={text} is not a port number: use one from 1024 to 65535, for example PORT=8090.")
    return int(text)


def port_problem(port: int) -> str | None:
    """Why the platform cannot listen on this port, or None. Checked before anything else starts.

    On Windows a second copy would otherwise share the port without an error (the web server asks for address reuse, which
    there means "take it anyway"), and requests would reach either copy; an exclusive bind sees the first one."""
    with socket.socket() as sock:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # a port just released is free
        try:
            sock.bind(("127.0.0.1", port))
            return None
        except OSError:
            pass
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=2) as response:
            ours = json.load(response).get("service") == "module-foundry"
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        ours = False
    who = f"The platform is already running at http://127.0.0.1:{port}: use that one, or stop it first." if ours else f"Port {port} cannot be used: another program has it, or the system keeps it."
    return f"{who} To start on another port, set PORT in .env (for example PORT={port + 10 if port < 65000 else 8090})."


def main() -> None:
    load_env(ROOT)  # before PORT is read: it may be set there
    port = chosen_port()
    problem = port_problem(port)
    if problem:
        sys.exit(problem)
    app = create_app()
    for note in startup_notes(app.extensions["module_foundry"]["workflow"].default_provider,
                              os.environ.get("MODULE_FOUNDRY_PROVIDER", "").strip().lower() or None, visual.available(), available_packages()):
        print(note, flush=True)
    print(f"Open http://127.0.0.1:{port} in your browser (Ctrl+C here stops the platform)", flush=True)
    socket.getfqdn = lambda name="": name or "localhost"  # the web server asks for it before it listens; slow with a slow name service
    app.run(host="127.0.0.1", port=port, debug=False)
