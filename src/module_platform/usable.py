"""Make the best of an artifact that still fails its checks after every retry, so a person gets a plan whenever one is usable.

Essential (without it the next agents have nothing to work from, and the step stops):
- task_spec: one acceptance criterion with a statement
- research_brief: the name of a method
- ui_spec: one tab
- design_spec: one file the Builder may write
- test_plan: one test case
- project_plan: nothing; code can write it from the other artifacts
Every other check in artifacts.py and config/schemas/ is advice. What code can put right is put right here (a missing file, a
name, an empty field); the rest becomes a remark on the plan.
"""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path

from . import artifacts as checks
from .recovery import ARTIFACTS

OPEN = "not given"
NUMBERED = {"acceptance_criteria": "AC", "cases": "T", "oracle_checks": "O"}  # how the items of a list are called when they have no id

# What is left after the repairs below, for a reader who does not know the artifacts.
REMARKS = (
    (r"no test case covers (.+)", "No test is planned for {0}: try it yourself when the module is built."),
    (r"cases: at least one edge case.*", "No test tries an unusual input."),
    (r"oracle_checks: .*", "No independent check of the science is planned: compare a result you know with what the module shows."),
    (r"research_brief\.covers .*: (.+)", "The research brief names no independent check for {0}."),
    (r"hyperparameter '(.+?)' .*has no control.*", "The setting '{0}' has no control on the page; the module uses its default."),
    (r"criteria_map: no implementation mapped for (.+)", "The code design does not say which part is for {0}."),
)


def remark(error: str) -> str:
    for pattern, text in REMARKS:
        found = re.fullmatch(pattern, error, re.S)
        if found:
            return text.format(*found.groups())
    return error[:1].upper() + error[1:]


# -- the shape: every field there, with a value of its type ---------------------

def _empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _mend(schema: dict, value, name: str, gaps: list[str]):
    """`value` in the shape of the schema. Fields that had to be left open are named in `gaps`."""
    kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    if "object" in kinds:
        value, required = dict(value) if isinstance(value, dict) else {}, schema.get("required", [])
        for key, sub in schema.get("properties", {}).items():
            if value.get(key) is not None:
                value[key] = _mend(sub, value[key], key, gaps)
            elif key in required:
                gaps.append(key)
                value[key] = _mend(sub, None, key, [])
            else:
                value.pop(key, None)
        return value
    if "array" in kinds:
        value = value if isinstance(value, list) else [] if _empty(value) else [value]
        return _mend_items(schema.get("items", {}), value, name, gaps)
    if any(checks._matches(kind, value) for kind in kinds) and not _empty(value):
        if "enum" not in schema or value in schema["enum"]:
            return value
        same = checks.label(schema["enum"], value)
        if same is None:
            gaps.append(name)
        return same or schema.get("default", schema["enum"][0])
    if kinds[0] == "string":
        text = "; ".join(map(str, value)) if isinstance(value, list) else str(value if value is not None else "")
        if text.strip():
            return _mend(schema, text, name, gaps)
        return schema.get("default", schema["enum"][0] if "enum" in schema else OPEN)
    if kinds[0] == "boolean":
        return str(value).strip().lower() in ("true", "yes")
    number = re.search(r"-?\d+(?:\.\d+)?", str(value)) if value is not None else None
    number = float(number.group()) if number else schema.get("default", 0)
    return int(number) if kinds[0] == "integer" else number


def _mend_items(schema: dict, items: list, name: str, gaps: list[str]) -> list:
    """The items of a list that can be used. One that does not say what it is about (its first required field) is left out;
    one without an id gets the next free number."""
    if schema.get("type") != "object":
        kept = [item for item in items if not _empty(item) and not isinstance(item, (dict, list))]
        if "enum" in schema:
            known = {checks.name_key(option): option for option in schema["enum"]}
            return list(dict.fromkeys(known[checks.name_key(item)] for item in kept if checks.name_key(item) in known))
        return [_mend(schema, item, name, gaps) for item in kept] if schema else kept
    first, kept = (schema.get("required") or [None])[0], []
    taken = {str(item.get("id")) for item in items if isinstance(item, dict)}
    for item in items:
        if not isinstance(item, dict):
            continue
        if first and _empty(item.get(first)):
            if first != "id":
                continue
            prefix = NUMBERED.get(name, name.rstrip("s") + "_")
            item = {**item, "id": next(f"{prefix}{n}" for n in range(1, len(items) + len(taken) + 2) if f"{prefix}{n}" not in taken)}
            taken.add(item["id"])
        kept.append(_mend(schema, item, name, gaps))
    return kept


# -- what each artifact needs ---------------------------------------------------

def settle(name: str, artifact, schema: dict, known: dict, existing: set[str] | None = None, goal: str = "",
           entry: str = "Module.py") -> tuple[dict, list[str]] | None:
    """(the artifact made usable, what stays open in plain words), or None when something essential is missing.
    `existing` is the set of module files when the run extends a module; `entry` the name of a new module's Bokeh file."""
    if not isinstance(artifact, dict) and name != "project_plan":
        return None
    gaps: list[str] = []
    artifact = _mend(schema, deepcopy(artifact), name, gaps)
    notes = _SETTLE[name](artifact, known, existing, goal, entry)
    if notes is None:
        return None
    if gaps and name != "project_plan":
        notes.append(f"{ARTIFACTS[name][:1].upper()}{ARTIFACTS[name][1:]} leaves these open: {', '.join(dict.fromkeys(g.replace('_', ' ') for g in gaps))}.")
    return artifact, notes


def _task(task: dict, known: dict, existing, goal: str, entry: str) -> list[str] | None:
    task["acceptance_criteria"] = [c for c in task["acceptance_criteria"] if c["statement"] != OPEN]
    if not task["acceptance_criteria"]:
        return None
    if task["title"] == OPEN and goal.strip():
        task["title"] = goal.strip()[:80]
    return []


def _research(brief: dict, known: dict, existing, goal: str, entry: str) -> list[str] | None:
    if brief["method"]["name"] == OPEN:
        return None
    _names(brief["hyperparameters"], "name", checks.HYPERPARAMETER_NAME, "setting")
    return []


def _names(items: list[dict], key: str, pattern, fallback: str) -> None:
    """Names that can be file names and identifiers, each used once."""
    taken = set()
    for item in items:
        name = item[key] if pattern.match(item[key]) else checks.name_key(item[key])[:36].strip("_")
        name = name if pattern.match(name) else f"{fallback}_{name}"[:36].strip("_")
        item[key] = next(n for n in [name, *(f"{name[:36]}_{i}" for i in range(2, len(items) + 2))] if n not in taken)
        taken.add(item[key])


def _ui(ui: dict, known: dict, existing, goal: str, entry: str) -> list[str] | None:
    if not ui["tabs"]:
        return None
    _names(ui["sections"], "name", checks.IDENTIFIER, "section")
    _names(ui["tabs"], "id", checks.IDENTIFIER, "tab")
    for tab in ui["tabs"]:
        if tab["plots"] and not any(plot["role"] == "main" for plot in tab["plots"]):
            tab["plots"][0]["role"] = "main"
    if existing is None:
        names = [section["name"] for section in ui["sections"]]
        if "storyline" in names:
            ui["sections"].insert(0, ui["sections"].pop(names.index("storyline")))
        else:
            ui["sections"].insert(0, {"name": "storyline", "label": "Storyline", "purpose": "What the module shows and why it matters",
                                      "outline": ["The question the module answers", "What to try first"]})
        if "questions" not in names and not checks.no_questions(ui):
            ui["sections"].append({"name": "questions", "label": "Check your understanding", "purpose": "Questions the learner answers with the app",
                                   "outline": ["Questions on what the plots show", "Answers to compare with"]})
    return []


def _design(design: dict, known: dict, existing, goal: str, entry: str) -> list[str] | None:
    files, notes = {}, []
    for item in design["files"]:
        item["path"] = re.sub(r"^(?:\./|[^/]+/(?=(?:tabs|engine|templates|tests)/))", "", item["path"].strip())
        path = item["path"]
        if path in checks.PLATFORM_FILES - (existing or set()):
            continue
        if not checks.safe_relative_path(path) or Path(path).suffix not in checks.WRITABLE_SUFFIXES:
            notes.append(f"The code design named a file that cannot be written, so it was left out: {path[:80]}.")
            continue
        files.setdefault(path, item)
    if not files:
        return None

    def add(path: str, role: str, responsibility: str) -> None:
        if path not in files and path not in (existing or set()):
            files[path] = {"path": path, "role": role, "responsibility": responsibility}

    for tab in known.get("ui_spec", {}).get("tabs", []):
        if f"tabs/{tab['id']}.py" not in {*files, *(existing or set())}:
            add(f"tabs/{tab['id']}_tab.py", "tab", f"the {tab['id']} tab of the ui_spec")
    for section in known.get("ui_spec", {}).get("sections", []):
        add(f"templates/fragment/{section['name']}.html", "page", f"the {section['name']} section of the ui_spec")
    if existing is None:
        if not any(path.startswith("engine/") for path in files):
            add("engine/model.py", "engine", "the science of the research_brief, without Bokeh")
        add("templates/index.html", "page", "the page; it extends base.html")
        if not any(path.startswith("templates/fragment/") for path in files):
            add("templates/fragment/storyline.html", "page", "what the module shows and why it matters")
        roots = [path for path in files if "/" not in path and path.endswith(".py")]
        start = next((path for path in roots if files[path]["role"] == "entry"), None) or (entry if entry in roots or not roots else roots[0])
        for item in files.values():
            if item["role"] == "entry":
                item["role"] = checks.FOLDER_ROLES.get(item["path"].split("/")[0], "config")
        add(start, "entry", "the Bokeh app: builds the tabs")
        files[start]["role"] = "entry"
    if not any(path.startswith("tests/") for path in files):
        files["tests/test_module.py"] = {"path": "tests/test_module.py", "role": "test", "responsibility": "the test_plan's cases"}
    design["files"] = list(files.values())
    return notes


def _tests(plan: dict, known: dict, existing, goal: str, entry: str) -> list[str] | None:
    return [] if plan["cases"] else None


NOT_WRITTEN = " is in the approved plan, but it was not written"


def files(file_set, errors: list[str], design: dict | None, existing: set[str] | None) -> dict | None:
    """The files of a rejected answer that can be written, with what is wrong or missing in `unfinished`: the finishing step asks for that once
    more, and the module's own checks say whether it matters. None when a new module (`existing` is None) would have no app file or no engine.
    One page section nobody wrote stopped a build whose 19 other files were good, after six paid answers (audit, 2026-12-29)."""
    writable = lambda path: checks.safe_relative_path(path) and Path(path).suffix in checks.WRITABLE_SUFFIXES
    kept: dict[str, dict] = {}
    for item in file_set.get("files") or [] if isinstance(file_set, dict) and isinstance(file_set.get("files"), list) else []:
        path, content = (item.get("path"), item.get("content")) if isinstance(item, dict) else (None, None)
        if isinstance(path, str) and isinstance(content, str) and (content.strip() or Path(path).name == "__init__.py") \
                and len(content) <= checks.MAX_FILE_CHARS and writable(path):
            kept[path] = {"path": path, "content": content}
    planned = (design or {}).get("files", [])
    # The app may have another name than the plan gave it: any script that draws a Bokeh page starts the module (see layout.find_entry).
    app = any(f["path"] in kept for f in planned if f.get("role") == "entry") or any(
        "/" not in path and path.endswith(".py") and path not in checks.PLATFORM_FILES and "curdoc(" in item["content"] for path, item in kept.items())
    if not kept or (existing is None and not (app and any(path.startswith("engine/") for path in kept))):
        return None
    absent = [f["path"] for f in planned if writable(f["path"]) and f["path"] not in kept and f["path"] not in (existing or ())]
    said = [error for error in errors if not error.startswith(("file_set", "design file not written", *(f"{path}: " for path in absent)))
            and "Python cannot read" not in error and "listed twice" not in error]  # the checks name the unreadable line
    notes, delete, more = str(file_set.get("notes") or "").strip(), file_set.get("delete"), file_set.get("unfinished")
    return {**file_set, "files": list(kept.values()), "notes": notes if len(notes) >= 3 else "(no notes)",
            "delete": [path for path in delete if isinstance(path, str) and checks.safe_relative_path(path)] if isinstance(delete, list) else [],
            "unfinished": list(dict.fromkeys([*(t for t in (more if isinstance(more, list) else []) if isinstance(t, str)), *(path + NOT_WRITTEN for path in absent),
                                              *(t.split(". Return that file")[0][:400] for t in said)]))}


def still_open(lines: list[str], module: Path) -> list[str]:
    """Those lines of `files` that the module's folder shows to be open still, after the step that was asked for them."""
    return [text for text in lines if (text.endswith(NOT_WRITTEN) and not (module / text.removesuffix(NOT_WRITTEN)).is_file())
            or (checks.NO_SUCH_TAB in text and (module / text.split(checks.NO_SUCH_TAB)[0]).is_file())]


def _plan(plan: dict, known: dict, existing, goal: str, entry: str) -> list[str]:
    """The Project Manager only sums up the accepted artifacts, so code can fill every hole from them."""
    task, method = known["task_spec"], known["research_brief"]["method"]
    cases, tabs = known.get("test_plan", {}).get("cases", []), known.get("ui_spec", {}).get("tabs", [])
    facts = {"summary": f"{task['title']}. Nothing has been built yet.", "what_it_does": task["learning_objectives"],
             "mvp_user_capabilities": [f"{tab['title']}: {tab['intro']}" for tab in tabs],
             "build_overview": [f"{len(known.get('design_spec', {}).get('files', []))} files: the science, the tabs, the page and the tests"],
             "verification_overview": [f"{len(cases)} planned test cases, run after the build"]}
    for key, value in facts.items():
        if plan[key] in (OPEN, []):
            plan[key] = value
    plan["algorithm"]["name"] = method["name"]
    if plan["algorithm"]["why"] == OPEN:
        plan["algorithm"]["why"] = method["rationale"]
    listed = {item["criterion_id"] for item in plan["success_definition"]}
    for criterion in task["acceptance_criteria"]:
        if criterion["id"] not in listed:
            tested = [case["id"] for case in cases if criterion["id"] in case["criterion_ids"]]
            plan["success_definition"].append({"criterion_id": criterion["id"], "statement": criterion["statement"],
                                               "how_measured": f"test case {', '.join(tested)}" if tested else "looked at by a person"})
    return []


_SETTLE = {"task_spec": _task, "research_brief": _research, "ui_spec": _ui, "design_spec": _design, "test_plan": _tests, "project_plan": _plan}
