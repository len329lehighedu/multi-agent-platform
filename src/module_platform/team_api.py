"""HTTP routes for team work (see `team.py`). A refusal is a 409 whose message says what to do next."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from .team import TeamService


def team_routes(team: TeamService, project_summary) -> Blueprint:
    routes = Blueprint("team", __name__, url_prefix="/api/v1")

    def body() -> dict:
        payload = request.get_json(silent=True)
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("JSON body must be an object")
        return payload or {}

    def wants_fetch() -> bool:
        return request.args.get("fetch") == "1"

    @routes.get("/module-folders")
    def module_folders():
        return jsonify(team.folders())

    @routes.get("/folders")
    def browse_folders():
        if request.remote_addr not in ("127.0.0.1", "::1"):  # the folders of this computer are for the person at it
            return jsonify(error={"code": "local_only", "message": "Folders can be browsed only on the computer the platform runs on."}), 403
        return jsonify(team.browse(request.args.get("path", "")))

    @routes.post("/projects/clone")
    def clone():
        payload = body()
        project = team.clone(payload.get("url", ""), str(payload.get("name") or ""), str(payload.get("created_by") or "local-user"))
        return jsonify(project_summary(project)), 201

    @routes.get("/projects/<project_id>/team")
    def state(project_id: str):
        return jsonify(team.state(project_id, fetch=wants_fetch()))

    @routes.post("/projects/<project_id>/team/publish")
    def publish(project_id: str):
        return jsonify(team.publish(project_id, body().get("remote_url", "")))

    @routes.post("/projects/<project_id>/team/pull")
    def pull(project_id: str):
        return jsonify(team.pull(project_id))

    @routes.post("/projects/<project_id>/team/combine")
    def combine(project_id: str):
        return jsonify(team.combine(project_id))

    @routes.post("/projects/<project_id>/team/resolve")
    def resolve(project_id: str):
        return jsonify(team.resolve(project_id))

    @routes.post("/projects/<project_id>/team/share")
    def share(project_id: str):
        payload = body()
        return jsonify(team.share(project_id, str(payload.get("message") or ""), payload.get("paths") or [], str(payload.get("mode") or "pull_request"),
                                  str(payload.get("title") or ""), str(payload.get("description") or ""), share_anyway=payload.get("share_anyway") is True))

    @routes.get("/projects/<project_id>/team/share-draft")
    def share_draft(project_id: str):
        return jsonify(team.share_draft(project_id))

    @routes.get("/projects/<project_id>/team/branches")
    def branches(project_id: str):
        return jsonify(team.branches(project_id, fetch=wants_fetch()))

    @routes.post("/projects/<project_id>/team/review")
    def review(project_id: str):
        return jsonify(team.review(project_id, str(body().get("branch") or "")))

    @routes.delete("/projects/<project_id>/team/review")
    def end_review(project_id: str):
        return jsonify(ended=team.end_review(project_id))

    return routes
