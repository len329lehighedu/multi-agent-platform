"""Drive Module Foundry runs through the HTTP API, the way a developer would in the console.

Used for the test campaign (docs/test-campaign.md). The platform must be running
(PYTHONPATH=src .venv/bin/python -m module_platform) with the provider you want.

  python scripts/campaign.py new "Name" prompt.txt [--auto] [--setup]   create a project and a run, send the prompt, follow it
  python scripts/campaign.py follow RUN [--auto]              print events until the run needs a human or ends
  python scripts/campaign.py answer RUN "text"                answer a question, then follow
  python scripts/campaign.py approve RUN                      approve the plan, then follow
  python scripts/campaign.py criterion RUN accept|keep|stop   answer a criterion question, then follow
  python scripts/campaign.py change RUN "text"                send a change request after a build, then follow
  python scripts/campaign.py retry RUN                        retry a failed step, then follow
  python scripts/campaign.py report RUN                       cost and problems of one run

--auto answers each specialist question with its recommended answer and approves the plan,
so a run goes from prompt to build without stopping (criterion questions still stop).
--setup starts with the guided setup and confirms its brief with the recommended answers.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("FOUNDRY_URL", "http://127.0.0.1:8090") + "/api/v1"


def call(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raise SystemExit(f"{method} {path} -> {error.code}: {error.read().decode()[:500]}")


def short(value, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def describe(event: dict) -> str:
    kind, data = event["type"], event.get("data") or {}
    if kind == "agent.started":
        return f"{data.get('agent_id')} started (~{data.get('prompt_tokens_est', '?')} prompt tokens)"
    if kind == "agent.completed":
        return f"{data.get('agent_id')} replied in {data.get('latency_s', data.get('seconds', '?'))}s"
    if kind == "artifact.rejected":
        return f"REJECTED {data.get('name')} attempt {data.get('attempt')}: {short(data.get('errors'), 900)}"
    if kind == "artifact.accepted":
        return f"accepted {data.get('name')}"
    if kind == "question.asked":
        return f"QUESTION from {data.get('agent_id')}: {short(data.get('question'), 900)}"
    if kind == "brief.proposed":
        features = "; ".join(f"{'+' if f['selected'] else '-'}{f['title']} ({f['level']})" for f in data.get("features", []))
        questions = "".join(f"\n      {q['id']} {q['question']} -> {', '.join(q['recommended'])}" for q in data.get("questions", []))
        return f"BRIEF round {data.get('round')}: {short(data.get('understanding'), 400)}\n      features: {features}{questions}"
    if kind == "criterion.question":
        return f"CRITERION QUESTION: {short(data, 900)}"
    if kind == "build.checks":
        mark = "passed" if data.get("passed") else "FAILED"
        tail = "" if data.get("passed") else "\n      " + "\n      ".join(str(data.get("output", "")).splitlines()[-25:])
        return f"checks round {data.get('round')} {mark}{tail}"
    if kind == "build.files_written":
        return f"files written: {len(data.get('files', []))} (+scaffolded {data.get('scaffolded', [])})"
    if kind in ("visual.reviewed", "visual.skipped", "visual.fixed", "visual.captured"):
        return f"{kind}: {short(data, 900)}"
    if kind in ("build.failed", "agent.failed", "revision.failed", "workflow.completed", "build.completed",
                "revision.completed", "criterion.checked", "module.restored"):
        return f"{kind}: {short(data, 600)}"
    return f"{kind}"


def recommended(question) -> str:
    if isinstance(question, dict):
        for key in ("recommended", "recommendation", "recommended_answer", "default"):
            if question.get(key):
                return str(question[key])
    return "Use your recommended answer."


def follow(run_id: str, auto: bool, after: int = 0, setup: bool = False) -> None:
    seen = after
    while True:
        run = call("GET", f"/runs/{run_id}")
        events = run.get("events", [])
        for event in events[seen:]:
            print(f"[{event['sequence']:>3}] {event['created_at'][11:19]} {describe(event)}", flush=True)
        seen = len(events)
        status = run["status"]
        types = [e["type"] for e in events]
        if status == "active":
            time.sleep(4)
            continue
        last = types[-1] if types else ""
        pending_question = next((e for e in reversed(events) if e["type"] in ("question.asked", "criterion.question")), None)
        if status == "awaiting_user" and (run.get("brief") or {}).get("status") == "proposed" and (auto or setup):
            print("      -> confirm the brief with the recommendations", flush=True)
            call("POST", f"/runs/{run_id}/brief", {"action": "confirm"})
            time.sleep(2)
            continue
        if status == "awaiting_user" and pending_question and pending_question["type"] == "question.asked" and auto:
            answer = recommended(pending_question["data"].get("question"))
            print(f"      -> auto answer: {short(answer, 400)}", flush=True)
            call("POST", f"/runs/{run_id}/chat", {"content": answer})
            time.sleep(2)
            continue
        if "plan.ready" in types and "plan.approved" not in types and auto:
            print("      -> auto approve plan", flush=True)
            call("POST", f"/runs/{run_id}/approve")
            time.sleep(2)
            continue
        print(f"STOP: status={status} stage={run.get('stage')} last={last}", flush=True)
        print_report(run_id)
        return


def print_report(run_id: str) -> None:
    report = call("GET", f"/runs/{run_id}/report")
    keep = {k: report.get(k) for k in ("cost_usd", "calls", "repair_rounds", "revisions", "rejected", "failed_checks")}
    print("REPORT", short(keep, 1200))
    for agent in report.get("agents", []) if isinstance(report.get("agents"), list) else []:
        print("   ", short(agent, 300))
    spend = call("GET", "/spend").get("spend") or {}
    print(f"SPEND total ${spend.get('total_usd', 0):.4f}")


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    auto = "--auto" in argv
    setup = "--setup" in argv
    args = [a for a in argv if a not in ("--auto", "--setup")]
    command = args[0]
    if command == "new":
        name, prompt_file = args[1], args[2]
        prompt = open(prompt_file, encoding="utf-8").read().strip()
        existing = [p for p in call("GET", "/projects").get("items", []) if p["name"].lower() == name.lower()]
        project = existing[0] if existing else call("POST", "/projects", {"name": name})
        run = call("POST", "/runs", {"goal": prompt, "project_id": project["id"], "provider": "claude",
                                      **({"setup": True} if setup else {})})
        print(f"project {project['id']} run {run['id']}", flush=True)
        call("POST", f"/runs/{run['id']}/chat", {"content": prompt})
        follow(run["id"], auto, setup=setup)
    elif command == "follow":
        follow(args[1], auto, int(args[2]) if len(args) > 2 else 0, setup)
    elif command in ("answer", "change"):
        before = len(call("GET", f"/runs/{args[1]}")["events"])
        call("POST", f"/runs/{args[1]}/chat", {"content": args[2]})
        follow(args[1], auto, before)
    elif command == "approve":
        before = len(call("GET", f"/runs/{args[1]}")["events"])
        call("POST", f"/runs/{args[1]}/approve")
        follow(args[1], auto, before)
    elif command == "criterion":
        before = len(call("GET", f"/runs/{args[1]}")["events"])
        call("POST", f"/runs/{args[1]}/criterion", {"decision": args[2]})
        follow(args[1], auto, before)
    elif command == "retry":
        before = len(call("GET", f"/runs/{args[1]}")["events"])
        call("POST", f"/runs/{args[1]}/retry")
        follow(args[1], auto, before)
    elif command == "report":
        print_report(args[1])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
