"""Typed agent artifacts: schema validation and cross-artifact consistency.

Everything here is deterministic code. Agents return JSON artifacts; the
orchestrator validates them without spending model tokens, and downstream agents
receive these artifacts instead of the chat history.
"""

from __future__ import annotations

import ast
import json
import math
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from .formula import evaluate

MAX_PLOTS_PER_TAB = 9  # the skill says five; more only when somebody asks for them (six countries side by side)
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}


class ArtifactSchemas:
    def __init__(self, schemas: dict[str, dict]):
        self._schemas = schemas

    @classmethod
    def load(cls, root: Path) -> "ArtifactSchemas":
        return cls({p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(root).glob("*.json"))})

    def schema(self, name: str) -> dict:
        return self._schemas[name]

    def names(self) -> tuple[str, ...]:
        return tuple(self._schemas)

    def validate(self, name: str, data) -> list[str]:
        if name not in self._schemas:
            raise ValueError(f"unknown artifact: {name}")
        errors: list[str] = []
        _check(self._schemas[name], data, name, errors)
        return errors

    def settle(self, name: str, data) -> list[str]:
        """What a schema settles by itself: a required value that was left out and has a default, a label written another way or by a
        plain synonym, and a label outside a list that has `other`. A label that could mean something else is asked for.
        Four plans of four were written again for a tag such as "random_forest" (live, 2026-12-28). Returns what changed."""
        changes: list[str] = []
        _settle(self._schemas[name], data, name, changes)
        return changes

    def describe(self, name: str, omit: tuple[str, ...] = ()) -> str:
        """Compact, token-cheap description of a schema for the prompt, without the top-level fields in `omit`."""
        lines: list[str] = []
        schema = self._schemas[name]
        _describe({**schema, "properties": {k: v for k, v in schema.get("properties", {}).items() if k not in omit}}, 0, lines)
        return "\n".join(lines)


def _matches(kind: str, value) -> bool:
    if kind in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[kind])


def _default(schema: dict):
    """The value a schema gives by itself, None when it gives none."""
    if schema.get("type") != "object":
        return schema.get("default")
    fields = {key: _default(schema.get("properties", {}).get(key, {})) for key in schema.get("required", [])}
    return fields if fields and None not in fields.values() else None


# Other words for a label, each with the labels it stands for: the one the field knows is meant.
SYNONYMS = {
    "dropdown": ("select",), "drop_down": ("select",), "combobox": ("select",), "menu": ("select",),
    "checkbox": ("toggle",), "switch": ("toggle",), "textbox": ("text",), "text_input": ("text",),
    "upload": ("file_input", "user_upload"), "file_upload": ("file_input", "user_upload"), "data_table": ("table",),
    "primary": ("main",), "secondary": ("diagnostic",), "logarithmic": ("log",),
    "unit": ("unit_test",), "integration": ("engine",), "integration_test": ("engine",),
    "ui": ("ui_contract", "ui_contract_test"), "ui_test": ("ui_contract", "ui_contract_test"), "browser": ("browser_check",), "browser_test": ("browser", "browser_check"),
    "ui_contract": ("ui_contract_test",), "scientific": ("scientific_oracle",), "oracle": ("scientific", "scientific_oracle"),
    "regression": ("regressor",), "classification": ("classifier",), "analyse": ("analyze",),
    "pass": ("passed",), "ok": ("passed",), "fail": ("failed",), "skipped": ("not_run",), "critical": ("blocker",),
}


def label(options: list, value) -> str | None:
    """The label of `options` that `value` is another spelling or a plain synonym of, or None."""
    key = name_key(value)
    same = next((option for option in options if name_key(option).replace("_", "") == key.replace("_", "")), None) if key else None
    return same or next((option for option in SYNONYMS.get(key, ()) if option in options), None)


def _settle(schema: dict, value, path: str, changes: list[str]) -> None:
    def spelled(sub: dict, given, where: str):
        meant = label(sub["enum"], given) if "enum" in sub and isinstance(given, str) and given not in sub["enum"] else None
        if meant:
            changes.append(f"{where}: {given[:60]} is {meant}")
        return meant or given

    if isinstance(value, dict):
        for key, sub in schema.get("properties", {}).items():
            if value.get(key) is None and key in schema.get("required", []) and _default(sub) is not None:
                value[key] = deepcopy(_default(sub))
                changes.append(f"{path}.{key}: {value[key] if value[key] != [] else 'none'}, as usual")
            elif key in value:
                value[key] = spelled(sub, value[key], f"{path}.{key}")
            _settle(sub, value.get(key), f"{path}.{key}", changes)
    elif isinstance(value, list):
        labels = schema.get("items", {}).get("enum", [])
        if "other" in labels and any(item not in labels for item in value):
            known = [name for name in dict.fromkeys(re.sub(r"[\s-]+", "_", str(item).strip().lower()) for item in value) if name in labels]
            changes.append(f"{path}: kept {', '.join(known) or 'other'} of {', '.join(map(str, value))[:200]}")
            value[:] = known or ["other"]
        elif labels:
            value[:] = [spelled(schema["items"], item, f"{path}[]") for item in value]
        for item in value:
            _settle(schema.get("items", {}), item, f"{path}[]", changes)


def _check(schema: dict, value, path: str, errors: list[str]) -> None:
    expected = schema.get("type")
    if expected:
        allowed = expected if isinstance(expected, list) else [expected]
        ok = any(_matches(kind, value) for kind in allowed)
        if not ok:
            errors.append(f"{path}: expected {'|'.join(allowed)}")
            return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum']}")
    if isinstance(value, str) and len(value.strip()) < schema.get("minLength", 0):
        errors.append(f"{path}: too short")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: missing")
        for key, sub in schema.get("properties", {}).items():
            if key in value and not (value[key] is None and key not in schema.get("required", [])):  # null = absent when optional
                _check(sub, value[key], f"{path}.{key}", errors)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: needs at least {schema['minItems']} item(s)")
        for index, item in enumerate(value):
            if "items" in schema:
                _check(schema["items"], item, f"{path}[{index}]", errors)


def _describe(schema: dict, depth: int, lines: list[str], key: str = "") -> None:
    pad = "  " * depth
    kind = schema.get("type", "any")
    if isinstance(kind, list):
        kind = "|".join(kind)
    if "enum" in schema:
        kind = "|".join(schema["enum"])
    if kind == "object":
        required = set(schema.get("required", []))
        if key:
            lines.append(f"{pad}{key}: object")
        for name, sub in schema.get("properties", {}).items():
            _describe(sub, depth + (1 if key else 0), lines, name + ("" if name in required else "?"))
    elif kind == "array":
        item = schema.get("items", {})
        if item.get("type") == "object":
            lines.append(f"{pad}{key}: list of")
            _describe(item, depth + 1, lines, "")
        else:
            lines.append(f"{pad}{key}: list of {'|'.join(item['enum']) if 'enum' in item else item.get('type', 'any')}")
    else:
        lines.append(f"{pad}{key}: {kind}")


# -- cross-artifact checks ---------------------------------------------------

def criterion_ids(task_spec: dict) -> list[str]:
    return [item["id"] for item in task_spec.get("acceptance_criteria", [])]


HYPERPARAMETER_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def name_key(name) -> str:
    """How names are compared across artifacts: case, spacing and a trailing "(note)" do not matter."""
    text = re.sub(r"\(.*?\)", " ", str(name or "")).lower()
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def check_research(task_spec: dict, brief: dict) -> list[str]:
    oracle_ids = [c["id"] for c in task_spec["acceptance_criteria"] if c["verification"] == "scientific_oracle"]
    # Left out altogether it is a forgotten form field, not a forgotten check: `oracle` is there. Three live plans of thirteen paid a second call for it.
    missing = [i for i in oracle_ids if i not in brief["covers"]] if "covers" in brief else []
    errors = [f"research_brief.covers must include scientific_oracle criteria: {', '.join(missing)}"] if missing else []
    for param in brief["hyperparameters"]:
        if not HYPERPARAMETER_NAME.match(param["name"]):
            suggested = name_key(param["name"])[:40] or "name"
            errors.append(f"hyperparameters: name '{param['name'][:60]}' must be a short snake_case identifier such as '{suggested}'; "
                          "put the tab, units and explanation in `effect`")
    return errors


IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def _hyperparameter_errors(brief: dict, tabs: list[dict], where: str) -> list[str]:
    """Every exposed hyperparameter needs a control; a control counts by its `hyperparameter` or, failing that, its id."""
    controls = {name_key(c.get("hyperparameter")) for tab in tabs for c in tab["controls"] if c.get("hyperparameter")}
    controls |= {name_key(c.get("id")) for tab in tabs for c in tab["controls"]}
    named = sorted({c.get("hyperparameter") for tab in tabs for c in tab["controls"] if c.get("hyperparameter")})
    return [f"hyperparameter '{param['name']}' (ui_control '{param['ui_control']}') has no control: add a control with "
            f"\"hyperparameter\": \"{param['name']}\" to a tab of the {where} (controls now name: {', '.join(named) or 'none'})"
            for param in brief["hyperparameters"] if param["ui_control"] != "none" and name_key(param["name"]) not in controls]


def no_questions(ui: dict) -> bool:
    """The Designer says the user wants no questions page, in one word or a sentence (a live plan was sent back four times for the sentence)."""
    return bool(re.search(r"question|quiz", " ".join(map(str, ui.get("left_out") or [])), re.I))


def check_ui(task_spec: dict, brief: dict, ui: dict, existing: set[str] | None = None) -> list[str]:
    """The Designer's ui_spec. `existing` (the module's files) means it only describes an addition."""
    errors: list[str] = []
    names = [section["name"] for section in ui["sections"]]
    for name in names:
        if not IDENTIFIER.match(name):
            errors.append(f"sections: name '{name}' must be a lowercase file name such as 'storyline' (it becomes templates/fragment/<name>.html)")
    if len(set(names)) != len(names):
        errors.append("sections: names must be unique")
    if existing is None:
        if "questions" not in names and not no_questions(ui):
            errors.append("sections: a new module ends with 'questions' (check your understanding); only when the user asked for none, "
                          "name it in `left_out`")
    ids = [tab["id"] for tab in ui["tabs"]]
    if len(set(ids)) != len(ids):
        errors.append("tabs: ids must be unique")
    for tab in ui["tabs"]:
        if not IDENTIFIER.match(tab["id"]):
            errors.append(f"tabs: id '{tab['id']}' must be a lowercase identifier such as 'train' (it becomes tabs/<id>_tab.py)")
    return errors + _hyperparameter_errors(brief, ui["tabs"], "ui_spec")


def ui_remarks(ui: dict, existing: set[str] | None = None) -> list[str]:
    """What a page design does otherwise than usual, said in the plan. It can be built, and the person may have asked for exactly that, so
    it is never sent back."""
    names = [section["name"] for section in ui["sections"]]
    said = [] if existing is not None or (len(names) > 1 and names[0] == "storyline") else [
        "The page does not begin with a storyline section followed by at least one more, as modules usually do."]
    return said + [f"The tab '{tab['title']}' has {len(tab['plots'])} plots, which is a lot for one screen." for tab in ui["tabs"] if len(tab["plots"]) > MAX_PLOTS_PER_TAB]


def check_design(task_spec: dict, brief: dict, design: dict, existing: set[str] | None = None, ui: dict | None = None) -> list[str]:
    """`existing` is the set of module files already built; passing it means this design extends a module.

    `ui` is the Designer's ui_spec: its tabs and sections need files. Runs from before the Designer
    carried tabs in the design itself."""
    errors: list[str] = []
    mapped = {item["criterion_id"] for item in design["criteria_map"]}
    for cid in criterion_ids(task_spec):
        if cid not in mapped:
            errors.append(f"criteria_map: no implementation mapped for {cid}")
    tabs = (ui or {}).get("tabs") or design.get("tabs") or []
    if ui is None:
        errors += _hyperparameter_errors(brief, tabs, "design")
    paths = {f["path"] for f in design["files"]}
    for path in sorted(paths):
        if not safe_relative_path(path):
            errors.append(f"files: {path} is not allowed: no hidden files (such as .gitkeep), absolute paths or '..'; a folder needs no placeholder file")
        elif Path(path).suffix not in WRITABLE_SUFFIXES and path not in (existing or set()):
            errors.append(f"files: {path} has a file type the Builder cannot write (allowed: {', '.join(sorted(WRITABLE_SUFFIXES))})")
    known = paths | (existing or set())
    nested = sorted(p for p in paths if re.search(r"^[^/]+/(tabs|engine|templates|tests)/", p))
    if nested:
        top = nested[0].split("/")[0]
        errors.append(f"files: paths are relative to the module folder, so drop the '{top}/' in front "
                      f"(write '{nested[0][len(top) + 1:]}', not '{nested[0]}')")
    tab_files = sorted(p for p in known if p.startswith("tabs/"))
    for tab in tabs:
        if f"tabs/{tab['id']}_tab.py" not in known and f"tabs/{tab['id']}.py" not in known:
            errors.append(f"tab '{tab['id']}' has no file: add {{\"path\": \"tabs/{tab['id']}_tab.py\", \"role\": \"tab\", "
                          f"\"responsibility\": \"the {tab['id']} tab of the ui_spec\"}} to files "
                          f"(files under tabs/ now: {', '.join(tab_files) or 'none'})")
    for section in (ui or {}).get("sections", []):
        page = f"templates/fragment/{section['name']}.html"
        if page not in known:
            errors.append(f"section '{section['name']}' has no file: add {{\"path\": \"{page}\", \"role\": \"page\", "
                          f"\"responsibility\": \"the {section['name']} section of the ui_spec\"}} to files")
    for path in sorted((paths & PLATFORM_FILES) - (existing or set())):  # a module's own flask_app.py may be changed
        errors.append(f"files: {path} is written by the platform; leave it out of the design")
    if existing is None:
        if not any(p.startswith("engine/") for p in paths):
            errors.append("files: science code must live under engine/")
        entries = [f["path"] for f in design["files"] if f["role"] == "entry"]
        if len(entries) != 1 or "/" in entries[0] or not entries[0].endswith(".py") or entries[0] in PLATFORM_FILES:
            errors.append("files: exactly one entry file at the module root: the Bokeh app script, named after the module (e.g. Gas_Laws.py)")
        if "templates/index.html" not in paths:
            errors.append("files: templates/index.html is required (it extends the design kit's base.html)")
        if not any(p.startswith("templates/fragment/") and p.endswith(".html") for p in paths):
            errors.append("files: at least one page section templates/fragment/<name>.html is required (storyline, questions)")
    if not any(p.startswith("tests/") for p in paths):
        errors.append("files: tests/ is required")
    return errors


def check_test_plan(task_spec: dict, brief: dict, plan: dict) -> list[str]:
    errors: list[str] = []
    covered = {cid for case in plan["cases"] for cid in case["criterion_ids"]}
    # A criterion a person checks belongs in not_runnable, where the skill puts it: live plans that did so were rejected.
    by_hand = " ".join(plan["not_runnable"])
    covered |= {c["id"] for c in task_spec.get("acceptance_criteria", []) if c.get("verification") == "manual" and re.search(rf"\b{re.escape(c['id'])}\b", by_hand)}
    for cid in criterion_ids(task_spec):
        if cid not in covered:
            errors.append(f"no test case covers {cid}")
    if not any(case["edge_case"] for case in plan["cases"]):
        errors.append("cases: at least one edge case is required")
    # A change to the look of a page has no science to check: asking for an oracle there made agents invent one.
    if not plan["oracle_checks"] and any(c.get("verification") == "scientific_oracle" for c in task_spec.get("acceptance_criteria", [])):
        errors.append("oracle_checks: at least one independent oracle check is required")
    return errors


# Plots that show a picture rather than a quantity with a size.
IMAGE_KINDS = re.compile(r"image|heat.?map|matrix|raster|picture", re.I)


def _pins_a_size(entry: dict, cases: set[str]) -> bool:
    return entry.get("case_id") in cases and str(entry.get("expected") if entry.get("expected") is not None else "").strip() != ""


def fill_size(entry: dict) -> str | None:
    """Work out a plot's size, or the number a case expects, from its `expression` and write it as `expected`. A live plan (2026-12-28)
    had Earth's range, 40.7 m, for a throw on Jupiter, where it is 16.1 m: a correct module would have failed that test. A formula that
    cannot be worked out is dropped. Returns what was corrected, for the run's records."""
    if "expression" not in entry:
        return None
    name, value, given = entry.get("plot") or entry.get("id"), evaluate(entry["expression"]), entry.get("expected")
    if value is None:
        return f"{name}: dropped a formula that cannot be worked out ({entry.pop('expression')[:80]})"
    value = float(f"{value:.10g}")
    try:
        number, numbers = float(given), []
    except (TypeError, ValueError):
        number, numbers = None, [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(given or ""))]

    def close(n: float) -> bool:
        return abs(n - value) <= 0.02 * abs(value) or (n == 0 and abs(value) < 1e-12)  # sin(pi) is not exactly 0

    if number == 0 and close(number) or any(map(close, numbers)):
        return None  # right as it is; words such as "about 16.1 m" stay
    entry["expected"] = value
    return None if given is None or (number is not None and close(number)) else f"{name}: expected {str(given)[:60]} -> {value:g} ({entry['expression'][:80]})"


def unchecked_magnitudes(ui: dict | None, plan: dict, qa: dict | None = None) -> list[tuple[str, str]]:
    """(plot id, why) for each plotted quantity whose size no test pins; `why` is empty when the plan does not say.

    A live Ising module (2026-12-22) plotted a susceptibility 65,536 times too large and passed 20 tests that checked its
    sign and where it peaks. With `qa`, a size whose test did not pass counts as unchecked too."""
    cases = {c["id"] for c in plan.get("cases", [])}
    entries = {name_key(m["plot"]): m for m in plan.get("magnitudes") or []}
    status = {r["case_id"]: r["status"] for r in (qa or {}).get("results", [])}
    found = []
    for plot in [p for tab in (ui or {}).get("tabs", []) for p in tab.get("plots", [])]:
        if IMAGE_KINDS.search(plot.get("kind", "")):
            continue
        entry = entries.get(name_key(plot["id"]), {})
        if _pins_a_size(entry, cases):
            if qa and status.get(entry["case_id"]) != "passed":
                found.append((plot["id"], f"its test {entry['case_id']} did not pass or run"))
        else:
            found.append((plot["id"], str(entry.get("skip_reason") or "").strip()))
    return list(dict.fromkeys(found))


def magnitude_lines(ui: dict | None, plan: dict, qa: dict | None = None) -> list[str]:
    """For the plan and the build summary; nothing for a plan made before magnitudes were asked for."""
    if "magnitudes" not in plan:
        return []
    names = {p["id"]: f"{tab.get('title') or tab['id']}: {str(p.get('question_answered') or p['id'].replace('_', ' ')).rstrip('.')}" for tab in (ui or {}).get("tabs", []) for p in tab.get("plots", [])}
    return [names.get(plot, plot) + (f" ({why.rstrip('.')})" if why else "") for plot, why in unchecked_magnitudes(ui, plan, qa)]


def renumber_cases(plan: dict, taken: set[str]) -> dict[str, str]:
    """Give a planned case another number when a test the module already has carries its name; {old id: new id}. Every plan counts from
    T-UI-01, so the tests of an earlier feature passed for this one's: they covered its criteria, and could not be removed with
    the part they test (live, 2026-12-28)."""
    stem = lambda case_id: re.sub(r"[^a-z0-9]+", "_", case_id.lower()).strip("_")
    used = lambda case_id: any(name == f"test_{stem(case_id)}" or name.startswith(f"test_{stem(case_id)}_") for name in taken)
    ids, changed = [str(c.get("id")) for c in plan.get("cases", []) if isinstance(c, dict)], {}
    for old in ids:
        if not used(old):
            continue
        head, digits = re.fullmatch(r"(.*?)(\d*)", old, re.S).groups()
        number = int(digits or 1)
        while True:
            number += 1
            new = f"{head}{str(number).zfill(len(digits))}" if digits else f"{head}-{number}"
            if not used(new) and new not in ids and new not in changed.values():
                break
        changed[old] = new
    if changed:
        pattern = re.compile(r"(?<![\w-])(" + "|".join(re.escape(old) for old in sorted(changed, key=len, reverse=True)) + r")(?![\w-])")

        def moved(value):
            if isinstance(value, str):
                return pattern.sub(lambda m: changed[m.group(1)], value)
            if isinstance(value, list):
                return [moved(item) for item in value]
            return {key: moved(item) for key, item in value.items()} if isinstance(value, dict) else value

        plan.update(moved(plan))
    return changed


def merge_magnitudes(plan: dict, answer) -> dict:
    """The accepted plan with the sizes (and the cases that test them) from the one follow-up question."""
    merged = {**plan, "cases": list(plan["cases"]), "magnitudes": list(plan.get("magnitudes") or [])}
    if not isinstance(answer, dict):
        return merged
    tidy_names("test_plan", answer)
    known = {c["id"] for c in merged["cases"]}
    merged["cases"] += [c for c in answer.get("cases") or [] if isinstance(c, dict) and c.get("id") not in known]
    new = {name_key(m["plot"]): m for m in answer.get("magnitudes") or []}
    merged["magnitudes"] = [m for m in merged["magnitudes"] if name_key(m["plot"]) not in new] + list(new.values())
    return merged


def check_plan(task_spec: dict, brief: dict, plan: dict) -> list[str]:
    errors: list[str] = []
    listed = {item["criterion_id"] for item in plan["success_definition"]}
    for cid in criterion_ids(task_spec):
        if cid not in listed:
            errors.append(f"success_definition: missing acceptance criterion {cid}")
    if plan["algorithm"]["name"].strip().lower() != brief["method"]["name"].strip().lower():
        errors.append(f"algorithm.name must equal research_brief.method.name exactly: '{brief['method']['name']}'")
    return errors


def whose(criterion: dict) -> str:
    """Who a criterion comes from, in words for the plan; empty for a plan made before this was recorded."""
    if "source" not in criterion:
        return ""
    bound = binding_numbers(criterion)
    if any(not forms & bound for forms in _number_forms(criterion.get("statement", ""))):
        return "our estimate where the number is not yours" if bound else "our estimate, not a number you gave"
    return "you asked for this" if criterion["source"] == "user" else "our suggestion"


SHORT_WORDS = 22  # a bullet for a person; the skill asks for 12
# "AC4", "T-E05", "O-02", also in brackets. With a hyphen only: O2 and T1 are things a lesson speaks of.
_REFERENCE = re.compile(r"\s*\([^()]*\b(?:AC-?\d+|[TO]-[A-Z]?\d+)\b[^()]*\)|\b(?:AC-?\d+|[TO]-[A-Z]?\d+)\b\s*[:,]?")


def tidy_short(plan) -> None:
    """The part of a plan a person reads (`short`), as it was written but never in the way: what is not a usable line is left out,
    references to criteria and test cases go, a long line is cut, and nothing is ever sent back for it. Without it the console
    shortens the plan's own sentences."""
    if not isinstance(plan, dict) or "short" not in plan:
        return
    given = plan["short"] if isinstance(plan["short"], dict) else {}

    def line(text) -> str:
        words = _REFERENCE.sub(" ", text).split() if isinstance(text, str) else []
        return " ".join(words[:SHORT_WORDS]).rstrip(" ,;:") + ("\u2026" if len(words) > SHORT_WORDS else "") if words else ""

    def lines(key: str, most: int) -> list[str]:
        items = given.get(key) if isinstance(given.get(key), list) else []
        return [text for text in map(line, items) if text][:most]

    checks = {str(c.get("criterion_id")): line(c.get("text")) for c in given.get("checks") or [] if isinstance(c, dict)} if isinstance(given.get("checks"), list) else {}
    short = {"will_do": lines("will_do", 8), "checks": [{"criterion_id": key, "text": text} for key, text in checks.items() if text], "watch": lines("watch", 4)}
    if any(short.values()):
        plan["short"] = short
    else:
        del plan["short"]


def render_plan(task_spec: dict, plan: dict, unchecked: list[str] = (), remarks: list[str] = ()) -> str:
    """Deterministic, user-facing rendering of the project plan (no model tokens). `remarks`: what the agents left open."""
    def bullets(items):
        return "\n".join(f"- {item}" for item in items) if items else "- None"

    origin = {c["id"]: whose(c) for c in task_spec["acceptance_criteria"]}
    success = "\n".join(f"- {s['criterion_id']}: {s['statement']} (measured by: {s['how_measured']})"
                        + (f" [{origin[s['criterion_id']]}]" if origin.get(s["criterion_id"]) else "") for s in plan["success_definition"])
    if any("our estimate" in text for text in origin.values()):
        success += "\nAn estimate was made before anything ran. If it turns out to be wrong for this module, it can be corrected, and the build summary says so."
    return (
        f"PROJECT PLAN: {task_spec['title']}\n\n{plan['summary']}\n\n"
        f"What the module will do\n{bullets(plan['what_it_does'])}\n\n"
        f"Algorithm: {plan['algorithm']['name']}\n{plan['algorithm']['why']}\n\n"
        f"How success is defined\n{success}\n\n"
        f"What you can do with the MVP\n{bullets(plan['mvp_user_capabilities'])}\n\n"
        f"Out of scope\n{bullets(plan['out_of_scope'])}\n\n"
        f"How it will be built\n{bullets(plan['build_overview'])}\n\n"
        f"How it will be verified\n{bullets(plan['verification_overview'])}\n\n"
        + (f"Plots whose size no test will confirm (check them by eye)\n{bullets(unchecked)}\n\n" if unchecked else "") +
        f"Risks and open points\n{bullets(plan['risks'])}\n\n"
        + (f"Open remarks (the module can be built with these)\n{bullets(remarks)}\n\n" if remarks else "") +
        "Nothing has been built or run yet. Approve this plan to start the build."
    )


# -- build phase ------------------------------------------------------------

ALLOWED_SUFFIXES = {".py", ".html", ".css", ".js", ".txt", ".md", ".json", ".sh", ".cfg", ".toml"}
WRITABLE_SUFFIXES = ALLOWED_SUFFIXES | {".csv", ".tsv"}  # a small table to learn from can be written; it is data, never read as code
# Boilerplate the platform writes when a module lacks it (see layout.py); never part of a design.
PLATFORM_FILES = {"flask_app.py", "command.txt", "templates/base.html", "static/css/module.css", "module_theme.py", "module_tabs.py"}
LOOKS = {"module_theme.py", "static/css/module.css"}  # what a person may ask to look different
MAX_FILE_CHARS = 200_000
MAX_SET_CHARS = 600_000


def safe_relative_path(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    return bool(path) and not path.startswith(("/", "~")) and "\\" not in path and all(p not in ("", ".", "..") for p in parts) \
        and not any(p.startswith(".") for p in parts)


def strip_folder_prefix(artifact, folder: str | None) -> list[str]:
    """Paths are relative to the module folder. Agents sometimes write `<Folder>/engine/x.py` or `./engine/x.py`:
    fix that in place (a design_spec's or file_set's `files[].path` and `delete`) instead of rejecting the artifact.
    Returns the paths that were changed."""
    if not isinstance(artifact, dict):
        return []
    prefixes = ["./"] + ([f"{folder}/"] if folder else [])
    changed = []

    def fix(path):
        if not isinstance(path, str):
            return path
        for prefix in prefixes:
            if path.startswith(prefix) and len(path) > len(prefix):
                changed.append(path)
                return path[len(prefix):]
        return path

    for item in artifact.get("files", []) if isinstance(artifact.get("files"), list) else []:
        if isinstance(item, dict) and "path" in item:
            item["path"] = fix(item["path"])
    if isinstance(artifact.get("delete"), list):
        artifact["delete"] = [fix(p) for p in artifact["delete"]]
    return changed


FOLDER_ROLES = {"tests": "test", "tabs": "tab", "templates": "page", "engine": "engine", "static": "static", "data": "data"}
ROLES = {*FOLDER_ROLES.values(), "entry", "config"}  # as design_spec lists them


def tidy_names(name: str, artifact) -> list[str]:
    """Fix by code what a repair round would only rename: a hyphenated section name, a hyperparameter written as a
    label, a design entry that is just a folder (`data/`). Returns what changed, for the run's records."""
    changes: list[str] = []
    if not isinstance(artifact, dict):
        return changes

    def rename(items, pattern, kind, key="name"):
        if not isinstance(items, list):
            return
        taken = {str(i.get(key)) for i in items if isinstance(i, dict)}
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get(key), str) or pattern.match(item[key]):
                continue
            fixed = name_key(item[key])[:40].strip("_")
            if fixed[:1].isdigit():  # "2D view"
                fixed = f"{kind}_{fixed}"[:40].strip("_")
            if fixed and pattern.match(fixed) and fixed not in taken:
                changes.append(f"{kind} '{item[key][:60]}' -> '{fixed}'")
                taken.add(fixed)
                item[key] = fixed

    if name == "research_brief":
        rename(artifact.get("hyperparameters"), HYPERPARAMETER_NAME, "hyperparameter")
    elif name == "ui_spec":
        rename(artifact.get("sections"), IDENTIFIER, "section")
        rename(artifact.get("tabs"), IDENTIFIER, "tab", "id")
        for tab in artifact.get("tabs") if isinstance(artifact.get("tabs"), list) else []:
            plots = [p for p in tab.get("plots") or [] if isinstance(p, dict)] if isinstance(tab, dict) and isinstance(tab.get("plots"), list) else []
            if plots and not any(p.get("role") == "main" for p in plots):
                plots[0]["role"] = "main"
                changes.append(f"tab '{tab.get('id')}': its first plot is the main one")
    elif name == "design_spec" and isinstance(artifact.get("files"), list):
        folders = [f for f in artifact["files"] if isinstance(f, dict) and str(f.get("path", "")).endswith("/")]
        if folders:
            changes.append("dropped folder entries " + ", ".join(str(f["path"]) for f in folders))
            artifact["files"] = [f for f in artifact["files"] if f not in folders]
        files = [f for f in artifact["files"] if isinstance(f, dict) and isinstance(f.get("path"), str)]
        entry = any(f.get("role") == "entry" for f in files)
        scripts = [f["path"] for f in files if f.get("role") not in ROLES and "/" not in f["path"] and f["path"].endswith(".py") and f["path"] not in PLATFORM_FILES]
        for item in files:  # what a file is for shows in its folder: "script", "module" or no role at all is not worth a second answer
            if item.get("role") not in ROLES:
                if item["path"] in scripts and not entry and len(scripts) > 1:
                    continue  # which of them is the app is for the agent to say
                role = "entry" if item["path"] in scripts and not entry else FOLDER_ROLES.get(item["path"].split("/")[0], "config")
                changes.append(f"{item['path'][:80]}: its role is {role}, not {str(item.get('role'))[:40]}")
                item["role"] = role
    elif name == "test_plan" and "magnitudes" in artifact:
        # Optional, so a malformed entry must never cost the plan: it is dropped and its plot reads as not checked.
        rows = artifact["magnitudes"] if isinstance(artifact["magnitudes"], list) else []
        kept = [{k: v if isinstance(v, (str, int, float)) and not isinstance(v, bool) and k in ("at", "expected", "tolerance") else str(v)
                 for k, v in row.items() if v is not None} for row in rows if isinstance(row, dict) and isinstance(row.get("plot"), str)]
        if len(kept) != len(rows) or not isinstance(artifact["magnitudes"], list):
            changes.append("dropped magnitudes that name no plot")
        artifact["magnitudes"] = kept
        changes += filter(None, map(fill_size, kept))
    elif name == "task_spec":
        # `quote` is a help, never a reason to reject; whose a criterion is, code decides (brief.mark_sources).
        for criterion in artifact.get("acceptance_criteria") if isinstance(artifact.get("acceptance_criteria"), list) else []:
            if isinstance(criterion, dict):
                criterion.pop("source", None)
                if not isinstance(criterion.get("quote", ""), str):
                    del criterion["quote"]
    if name == "test_plan" and isinstance(artifact.get("cases"), list):
        # Live plans (2026-12) lost a round to `"layer": "unit"` (the engine layer) and to `"manual"`, which is no layer:
        # such a case is one for not_runnable.
        by_hand = []
        for case in [c for c in artifact["cases"] if isinstance(c, dict)]:
            layer = str(case.get("layer", "")).strip().lower()
            if layer in ("unit", "unit_test"):
                case["layer"] = "engine"
                changes.append(f"case {case.get('id')}: layer '{layer}' -> 'engine'")
            elif layer == "manual":
                by_hand.append(case)
            for key in [k for k in ("expression", "expected") if k in case and (isinstance(case[k], bool) or not isinstance(case[k], (str, int, float)))]:
                del case[key]  # both are optional: one of another kind never costs the plan
            if "expression" in case:
                case["expression"] = str(case["expression"])
                changes += filter(None, [fill_size(case)])
        if by_hand and isinstance(artifact.get("not_runnable", []), list):
            artifact["cases"] = [c for c in artifact["cases"] if not any(c is moved for moved in by_hand)]
            artifact["not_runnable"] = artifact.get("not_runnable", []) + [
                f"{c.get('id')} ({', '.join(map(str, c.get('criterion_ids') or []))}), checked by a person: {c.get('description', '')}" for c in by_hand]
            changes.append("moved to not_runnable (checked by a person): " + ", ".join(str(c.get("id")) for c in by_hand))
    return changes


MISSING_FILE = re.compile(r"has no file: add (\{.*?\}) to files")


def match_part_names(design, ui: dict | None, existing: set[str] | None = None) -> list[str]:
    """The Designer calls a tab `corr`, the Builder plans `tabs/correlation_tab.py` for it: the same part under two names. Give
    the file the tab's name, here and wherever the design mentions it. Adding "the missing file" instead made a second tab
    that showed the same thing (live, 2026-12-27). Returns what was renamed."""
    if not isinstance(design, dict) or not ui or not isinstance(design.get("files"), list):
        return []
    paths = {f["path"] for f in design["files"] if isinstance(f, dict) and isinstance(f.get("path"), str)}
    known, renamed = paths | (existing or set()), []
    for folder, ending, names in (("tabs/", "_tab.py", [t["id"] for t in ui.get("tabs", [])]), ("templates/fragment/", ".html", [s["name"] for s in ui.get("sections", [])])):
        missing = [n for n in names if f"{folder}{n}{ending}" not in known and f"{folder}{n}.py" not in known]
        spare = [p[len(folder):-len(ending)] for p in sorted(paths - (existing or set())) if p.startswith(folder) and p.endswith(ending) and p[len(folder):-len(ending)] not in names]
        for name in missing:
            alike = [s for s in spare if s.startswith(name) or name.startswith(s) or name in s.split("_") or s in name.split("_")]
            other = alike[0] if len(alike) == 1 else spare[0] if len(missing) == len(spare) == 1 else None
            if other is None:
                continue
            spare.remove(other)
            pairs = [(f"{folder}{other}{ending}", f"{folder}{name}{ending}"), *([(f"{other}_tab", f"{name}_tab")] if folder == "tabs/" else [])]
            text = json.dumps(design, ensure_ascii=False)
            for old, new in pairs:
                text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old)}", new, text)
            design.clear()
            design.update(json.loads(text))
            renamed.append(f"{pairs[0][0]} is {pairs[0][1]}")
    return renamed


def add_missing_files(design, errors: list[str]) -> list[str]:
    """A design rejected only because files its tabs and sections need are not listed: each error already prints the exact
    entry, so add it by code instead of asking for the whole design again. Returns the paths added."""
    entries = [MISSING_FILE.search(error) for error in errors]
    if not errors or not all(entries) or not isinstance(design, dict) or not isinstance(design.get("files"), list):
        return []
    added = [json.loads(match.group(1)) for match in entries]
    design["files"] += added
    return [entry["path"] for entry in added]


def hidden_placeholder(path: str) -> bool:
    """`data/.gitkeep`, `.DS_Store`: a hidden file name in otherwise ordinary folders."""
    parts = path.replace("\\", "/").split("/")
    return parts[-1].startswith(".") and safe_relative_path("/".join(parts[:-1] + [parts[-1].lstrip(".") or "x"]))


NO_SUCH_TAB = ": the approved plan has no such tab; it puts this into "


def unplanned_tabs(file_set: dict, design: dict, existing: set[str] | None = None) -> list[str]:
    """New tabs that the approved plan does not have: most often the same plots a second time, under another name."""
    known = {entry["path"] for entry in design["files"]} | (existing or set())
    return sorted({f["path"] for f in file_set["files"] if re.fullmatch(r"tabs/\w+_tab\.py", f["path"])} - known)


def check_file_set(file_set: dict, design: dict | None = None, existing: set[str] | None = None) -> list[str]:
    """Deterministic checks on a file_set. Pass `design` for the first build (every designed file must exist)."""
    errors: list[str] = []
    seen: set[str] = set()
    total = 0
    for item in file_set["files"]:
        path = item["path"]
        if not safe_relative_path(path):
            errors.append(f"{path}: path must be relative, inside the module, with no '..' or hidden folders")
            continue
        if Path(path).suffix not in WRITABLE_SUFFIXES:
            errors.append(f"{path}: file type not allowed (use {', '.join(sorted(WRITABLE_SUFFIXES))})")
        if path in seen:
            errors.append(f"{path}: listed twice")
        seen.add(path)
        total += len(item["content"])
        if len(item["content"]) > MAX_FILE_CHARS:
            errors.append(f"{path}: file too large")
        if not item["content"].strip():
            errors += [f"{path}: file is empty"] if Path(path).name != "__init__.py" else []  # that one often is
        elif path.endswith(".py"):
            try:
                ast.parse(item["content"].removeprefix("\ufeff"))
            except (SyntaxError, ValueError) as error:  # ValueError: a null character, before Python 3.12
                line, text = getattr(error, "lineno", None), (getattr(error, "text", None) or "").strip()[:120]
                errors.append(f"{path}{f', line {line}' if line else ''}: Python cannot read this file ({getattr(error, 'msg', None) or error})"
                              + (f" at `{text}`" if text else ""))
    if total > MAX_SET_CHARS:
        errors.append("file_set is too large")
    for path in file_set.get("delete", []):
        if existing is not None and path not in existing:
            errors.append(f"delete: {path} does not exist")
    if design is not None:
        for entry in design["files"]:
            # A design entry that could never be written (a hidden placeholder, a data file type) is not required.
            writable = safe_relative_path(entry["path"]) and Path(entry["path"]).suffix in WRITABLE_SUFFIXES
            # In a feature the design also lists existing files it builds on; only new ones must be written.
            if writable and entry["path"] not in seen and entry["path"] not in (existing or set()):
                errors.append(f"design file not written: {entry['path']}")
        # Live (2026-12-27): the approved plan put two plots into an existing tab; the Builder made a second tab instead, the visual
        # review missed them in the planned one, and the module ended with the same plots in both.
        waiting = sorted(p for p in {entry["path"] for entry in design["files"]} if p.startswith("tabs/") and p.endswith("_tab.py") and p not in seen)
        for path in unplanned_tabs(file_set, design, existing) if waiting else []:
            errors.append(f"{path}{NO_SUCH_TAB}{', '.join(waiting)}. Return that file, complete, with the new "
                          "controls and plots added to it, and leave this one out")
    return errors


def case_test_name(case_id: str) -> str:
    return "test_" + re.sub(r"[^a-z0-9]+", "_", case_id.lower()).strip("_")


def _name_words(name: str) -> list[str]:
    """`T-ENG-07` and `test_tc_eng_07_seed` begin alike: [eng, 7]. The 2d of `test_2d_grid` is a word, not case 2."""
    words = [str(int(w)) if w.isdigit() else w for w in re.findall(r"[a-z]+|[0-9]+[a-z]*", name.lower())]
    while words and words[0] in ("test", "t", "tc", "case"):
        words.pop(0)
    return words


def tests_of_cases(cases: list[dict], tests: dict[str, str]) -> dict[str, list[str]]:
    """{case id: the tests that check it}. `tests`: each test's name with its docstring. A test says so by its name or by writing
    the case's ID. Read loosely: with every test written, 20 of 40 cases of a live plan counted as having none, because
    case T07 had become `test_tc_eng_07_...` (2026-12-29)."""
    begin, found = {case["id"]: _name_words(case["id"]) for case in cases}, {}
    number = lambda words: next((at for at, word in enumerate(words) if word.isdigit()), len(words))
    named = {name: _name_words(name) for name in tests}
    whole = {name: max((words for words in begin.values() if words and has[:len(words)] == words), key=len, default=None) for name, has in named.items()}
    for case, words in begin.items():
        short = words[:number(words) + 1]
        alone = sum(other[:len(short)] == short for other in begin.values()) == 1  # `T07_seed` is known by its number, `AC8-seed` beside `AC8-size` is not

        def same(name: str, has: list[str]) -> bool:
            if whole[name] is not None:  # it carries the whole ID of a case: it is that one's and no other's
                return words == whole[name]
            if (alone and short and has[:len(short)] == short):
                return True
            at = number(has)  # the layer added to a number, or written out: `E7` and `eng_07`
            return alone and at == 1 < len(has) and len(short) in (1, 2) and has[1] == short[-1] and (len(short) == 1 or has[0].startswith(short[0]) or short[0].startswith(has[0]))

        written = re.compile(rf"(?<![\w-]){re.escape(case)}(?![\w-])", re.I)
        found[case] = [name for name, text in tests.items() if same(name, named[name]) or written.search(text or "")]
    return found


def testable_cases(plan: dict) -> list[dict]:
    """The planned cases a test of the module can check: a browser is not there, and the platform itself opens the app."""
    by_hand = " ".join(map(str, plan.get("not_runnable") or []))
    return [case for case in plan.get("cases", []) if case.get("layer") not in ("browser", "smoke")
            and not re.search(rf"(?<![\w-]){re.escape(case['id'])}(?![\w-])", by_hand)]


def test_functions(source: str) -> dict[str, tuple[str, ast.AST, ast.Module]]:
    """{name: (its lines with the comments right above it, the function, the file)}."""
    source = source.removeprefix("\ufeff")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {}
    lines, found = source.split("\n"), {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            first = node.lineno - 1
            while first and lines[first - 1].lstrip().startswith(("#", "@")):
                first -= 1
            found[node.name] = ("\n".join(lines[first:node.end_lineno]), node, tree)
    return found


def _said(text: str, function) -> str:
    """The docstring and comments of a test: `T1 = 300` in its code is a temperature and not case T1."""
    return "\n".join([ast.get_docstring(function) or "", *re.findall(r"#.*", text)])


def _written_tests(file_set: dict) -> dict[str, dict]:
    return {item["path"]: test_functions(item.get("content") or "") for item in file_set.get("files", [])
            if item["path"].startswith("tests/") and item["path"].endswith(".py")}


# What a feature's plan says of the module it extends is checked by the tests that are there.
AS_BEFORE = re.compile(r"\b(existing|earlier|unchanged|untouched|regression|as before|still (pass|work)\w*)\b", re.I)


def untested_cases(file_set: dict, plan: dict | None, extends: bool = False) -> list[str]:
    """One line for the Builder when its first answer leaves planned cases without a test: 15 of 29 in one live build, which nobody saw before the
    Tester's report. `extends`: the plan is for an addition to a module that has tests."""
    cases = testable_cases(plan or {})
    has = tests_of_cases(cases, {name: _said(text, function) for tests in _written_tests(file_set).values() for name, (text, function, _) in tests.items()})
    left = [case for case in cases if not has[case["id"]] and not (extends and AS_BEFORE.search(re.sub(r"[_-]", " ", case["id"]) + " " + str(case.get("description", ""))))]
    if not left:
        return []
    return ["tests/: these planned cases have no test: " + ", ".join(f"{case['id']} ({case_test_name(case['id'])}_<what>)" for case in left)
            + ". Write one test method for each under that name, in a new file under tests/. A case that a test of yours checks already needs only "
              "its ID in that test's docstring"]


EQUAL = {"assertAlmostEqual", "assertEqual", "isclose", "allclose", "assert_allclose", "assert_almost_equal"}  # their first two arguments are compared


def _plain(node, known: dict) -> float | None:
    """The number an expression of constants stands for, None when it is computed from anything else."""
    names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} & set(known)
    text = re.sub(r"\b(?:math|np|numpy)\.", "", ast.unparse(node))
    for name in names:
        text = re.sub(rf"(?<![\w.]){name}\b", f"({known[name]!r})", text)
    return evaluate(text)


def _allowed(check, value: float, right: float, known: dict, given_in: list[float]) -> bool:
    """The number a test expects is no wrong one: within its own tolerance, the same in another unit (63 % for 0.63), or an input of the formula."""
    room = [0.01 * abs(right)]
    if isinstance(check, ast.Call):
        kind = getattr(check.func, "attr", getattr(check.func, "id", ""))
        given = [(k.arg, k.value) for k in check.keywords] + ([("places" if kind == "assertAlmostEqual" else "rtol", check.args[2])] if kind in EQUAL and len(check.args) > 2 else [])
        given += [("limit", side) for side in check.args[1:]] if kind not in EQUAL else []
    else:
        given = [("limit", side) for node in ast.walk(check) if isinstance(node, ast.Compare) for side in node.comparators]
    relative = any(isinstance(node, ast.Div) for node in ast.walk(check))
    for name, node in given:
        if (size := _plain(node, known)) is None:
            continue
        if name in ("places", "decimal"):
            room.append(0.5 * 10 ** -min(max(size, -300), 300))
        elif name in ("rel_tol", "rtol") or (name == "limit" and relative):
            room.append(size * abs(value))
        elif name in ("delta", "abs_tol", "atol", "limit"):
            room.append(size)
    if abs(value - right) <= max(room) or any(abs(value - given) <= 1e-3 * abs(given) for given in given_in):
        return True
    power = math.log10(value / right) if value and right and value / right > 0 else 0.5
    return abs(power - round(power)) < 0.005


def wrong_numbers(file_set: dict, plan: dict | None) -> list[str]:
    """One line for each planned case that works its number out from a formula while its tests expect one other number. A correct module
    was repaired again and again for a velocity of 0.31 where 4.33 is right (live, 2026-12-28). Only tests that compare with one
    plain number are read; those that compute what they expect, or check several things, are left alone."""
    cases, found = (plan or {}).get("cases", []), []
    tests = {name: (path, *parts) for path, functions in _written_tests(file_set).items() for name, parts in functions.items()}
    of = tests_of_cases(cases, {name: _said(text, function) for name, (_, text, function, _) in tests.items()})
    for case in cases:
        right = case.get("expected")
        if not case.get("expression") or not isinstance(right, (int, float)):
            continue
        expects, numbers, computes = [], [], False
        inputs = [float(number) for number in re.findall(r"\d+(?:\.\d+)?(?:e[-+]?\d+)?", case["expression"])]
        for name in of[case["id"]]:
            path, _, function, tree = tests[name]
            known: dict[str, float] = {}
            for node in [*tree.body, *ast.walk(function)]:
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and (value := _plain(node.value, known)) is not None:
                    known[node.targets[0].id] = value
            numbers += [value for node in ast.walk(function) if isinstance(node, ast.expr) and (value := _plain(node, known)) is not None]
            for call in [n for n in ast.walk(function) if isinstance(n, (ast.Call, ast.Assert))]:
                kind = getattr(call.func, "attr", getattr(call.func, "id", "")) if isinstance(call, ast.Call) else "assert"
                pairs = [call.args[:2]] if kind in EQUAL and len(call.args) >= 2 else [
                    (n.left, n.right) for n in ast.walk(call) if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub)] if kind.startswith("assert") else []
                for pair in pairs:
                    if any(isinstance(side, ast.Constant) and isinstance(side.value, str) or getattr(getattr(side, "func", None), "id", "") == "len" for side in pair):
                        continue  # a text or a count is not the number
                    plain = [value for side in pair if (value := _plain(side, known)) is not None]
                    if kind == "assertEqual" and len(plain) == 1 and plain[0].is_integer() and not float(right).is_integer():
                        continue  # a count too
                    expects += [(value, f"{path}, line {call.lineno}: {name}") for value in plain] if len(plain) == 1 else []
                    computes |= len(plain) == 1 and _allowed(call, plain[0], right, known, inputs)
                    computes |= not plain
        if len({value for value, _ in expects}) == 1 and expects[0][0] and not computes and not any(abs(n - right) <= max(0.01 * abs(right), 1e-9) for n in numbers):
            value, where = expects[0]
            found.append(f"{where} expects {value:g}, but case {case['id']} works out {right:g} from {case['expression'][:120]}. Correct the number in the test; when that "
                         "formula is not what the test measures, say so in its docstring and keep the test")
    return found


def worked_out(plan: dict | None, names: set[str]) -> str:
    """For whoever repairs or judges these tests: the numbers their planned cases expect, as worked out by code."""
    cases = [case for case in (plan or {}).get("cases", []) if case.get("expression") and case.get("expected") is not None]
    of = tests_of_cases((plan or {}).get("cases", []), dict.fromkeys(names, "")) if cases else {}
    return "\n".join(f"- {', '.join(of[case['id']])}: {case['expected']}, worked out from {case['expression'][:200]}" for case in cases if of[case["id"]])


def check_kit_usage(file_set: dict) -> list[str]:
    """A new module's page uses the design kit instead of its own shell and styles."""
    errors = []
    for item in file_set["files"]:
        path, text = item["path"], item["content"]
        if path == "templates/index.html" and not re.search(r"{%\s*extends\s+[\"']base\.html[\"']\s*%}", text):
            errors.append('templates/index.html must start with {% extends "base.html" %} and set the `title` and `heading` blocks '
                          "(the design kit draws the page and embeds the app)")
        if path.startswith("templates/fragment/") and re.search(r"<style|<script", text, re.I):
            errors.append(f"{path}: no <style> or <script> in a section; use the design kit's sv-* classes")
    return errors


def _names(text: str) -> set[str]:
    """What a Python file defines at its top level."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    names = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    return names | {target.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
                    for target in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(target, ast.Name)}


def uses_new_names(file_set: dict, now: Path, kit: str) -> bool:
    """Does the code written use something of the present kit that this module's own copy lacks?"""
    new = _names(kit) - _names(Path(now).read_text(encoding="utf-8", errors="replace"))
    asked = " ".join(part for item in file_set.get("files", []) if item["path"].endswith(".py")
                     for found in re.findall(r"^[ \t]*from module_theme import (\([^)]*\)|[^\n]*)|\bmodule_theme\.(\w+)", item.get("content") or "", re.M) for part in found)
    return any(re.search(rf"\b{name}\b", asked) for name in new)


SCIENCE = {"sklearn", "scipy", "torch", "statsmodels", "pysindy", "xgboost", "lightgbm", "tensorflow", "jax", "sympy"}


def science_in_tabs(file_set: dict, module: Path) -> list[str]:
    """A tab that starts to compute for itself: the user had to move such code into an engine by hand after every new feature. A tab that
    did so before is left as it is."""
    def imported(text: str) -> set[str]:
        try:
            nodes = list(ast.walk(ast.parse(text)))
        except SyntaxError:
            return set()
        names = {a.name.split(".")[0] for n in nodes if isinstance(n, ast.Import) for a in n.names}
        return SCIENCE & (names | {(n.module or "").split(".")[0] for n in nodes if isinstance(n, ast.ImportFrom)})

    found = []
    for item in file_set.get("files", []):
        if item["path"].startswith("tabs/") and item["path"].endswith(".py"):
            old = Path(module) / item["path"]
            before = imported(old.read_text(encoding="utf-8", errors="replace")) if old.is_file() else set()
            if new := sorted(imported(item.get("content") or "") - before):
                found.append(f"{item['path']} imports {', '.join(new)}: put the calculation in a function under engine/ with its own test, and let the tab call it")
    return found


def tabs_without_panel(file_set: dict) -> list[str]:
    """Tabs of a new module whose controls lie loose above the plots (a live k-nearest-neighbours module, 2026-12-28)."""
    return [f"{item['path']}: put its settings and buttons in control_panel(...) and return tab_layout(panel, main plot, further parts..., intro=...) from module_theme; "
            "draw observations with draw_points and fitted curves with draw_model"
            for item in file_set.get("files", []) if re.match(r"tabs/\w+_tab\.py$", item["path"]) and not re.search(r"\b(tab_layout|control_panel)\s*\(", item.get("content") or "")
            and re.search(r"\bfigure\s*\(", item.get("content") or "") and re.search(r"\b(Button|Slider|Select|Spinner|RadioButtonGroup)\s*\(", item.get("content") or "")]


def drop_kit_files(file_set: dict, module: Path, new: bool = False, look: bool = False) -> list[str]:
    """Take the platform's own files (the kit every module shares) out of what the Builder wrote: a feature once returned
    `module_tabs.py`, and two teammates with different copies of it would conflict in a file neither of them needs to know.
    In a `new` module the kit is not there yet, and what the Builder writes in its place would stay: a "placeholder" of
    `module_theme.py` left a k-means module with plots past the edge of a narrow window, and no fix could reach the cause (live, 2026-12-28).
    The theme of a module that exists may be extended: asked for larger axis labels, the Builder put the sizes there as planned, the file was
    dropped, and it spent four minutes on the ImportError in its tabs (live, 2026-12-28). It must keep every name it had.
    `look`: the person or the plan asks for another look, so the page's stylesheet may change too."""
    module = Path(module)

    def ours(item) -> bool:
        path = item.get("path") if isinstance(item, dict) else None
        if path not in PLATFORM_FILES:
            return False
        now = (module / path).read_text(encoding="utf-8", errors="replace") if (module / path).is_file() else None
        if now is None:
            return new
        if "Module Foundry" not in now[:4_000]:  # the developer's own file
            return False
        if path == "module_theme.py":
            return not _names(now) <= _names(item.get("content") or "")
        return not (look and path in LOOKS)

    dropped = [f["path"] for f in file_set.get("files", []) if ours(f)]
    if dropped:
        file_set["files"] = [f for f in file_set["files"] if f["path"] not in dropped]
    return dropped


TAB_LINE = re.compile(r"^TAB\s*=\s*\{", re.M)
SECTION_LINE = re.compile(r'\s*\{#\s*section:\s*order=(\d+)')
SECTION_LIST = re.compile(r"(\{%-?\s*set\s+sections\s*=\s*\[)(.*?)(\]\s*-?%\})", re.S)
TAB_COUNT = re.compile(r"assertEqual\((\s*len\([\w.]*\btabs\)\s*,\s*\d+\s*[,)])")


def register_parts(file_set: dict, ui: dict | None, module: Path) -> list[str]:
    """Make every tab and page section of the ui_spec appear in the module without editing a shared file.

    Three people added a feature to one module at the same time (live, 2026-12-27): the two who added a tab edited the
    same lines of the entry file and the same tab count in a test, which Git cannot merge, and none of the pages the three
    wrote was ever in the menu. So a tab carries its own title and order (`TAB = {...}`, see module_tabs.py), a section
    its own label and order (first line of the fragment), and a test asks for at least so many tabs. A module whose
    index.html lists its sections gets the new ones added to that list. Returns what was changed."""
    files, changed, module = {f["path"]: f for f in file_set.get("files", [])}, [], Path(module)

    def current(path: str) -> str:
        if path in files:
            return files[path].get("content") or ""
        return (module / path).read_text(encoding="utf-8", errors="replace") if (module / path).is_file() else ""

    entries = [p for p in files if "/" not in p and p.endswith(".py")] + [p.name for p in module.glob("*.py")]
    self_registering = any("build_tabs(" in current(p) for p in entries if p not in PLATFORM_FILES)
    if self_registering:
        folder = module / "tabs"
        orders = [int(m.group(1)) for p in (folder.glob("*_tab.py") if folder.is_dir() else []) if f"tabs/{p.name}" not in files
                  for m in [re.search(r'"order"\s*:\s*(\d+)', p.read_text(encoding="utf-8", errors="replace"))] if m]
        order = max(orders, default=0) // 10 * 10
        for tab in (ui or {}).get("tabs", []):
            path = f"tabs/{tab['id']}_tab.py"
            order += 10
            if path in files and not TAB_LINE.search(current(path)):
                line = f'TAB = {{"title": {json.dumps(tab["title"], ensure_ascii=False)}, "order": {order}}}'
                files[path]["content"] = current(path).rstrip("\n") + f"\n\n\n{line}\n"
                changed.append(f"{path}: registered as tab '{tab['title']}'")
            elif path in files and (line := TAB_LINE.search(current(path))) and not re.search(r"""["']order["']""", current(path)[line.end():].split("}")[0]):
                # Without its place the app sorts tabs by name: "Growth" stood before "Stepping", the tab to start with (live, 2026-12-28).
                old = re.search(r"""["']order["']\s*:\s*(\d+)""", (module / path).read_text(encoding="utf-8", errors="replace")) if (module / path).is_file() else None
                files[path]["content"] = current(path)[:line.end()] + f'"order": {old.group(1) if old else order}, ' + current(path)[line.end():]
                changed.append(f"{path}: takes its place in the plan's order")
    index = "templates/index.html"
    had = SECTION_LIST.search((module / index).read_text(encoding="utf-8", errors="replace")) if index in files and (module / index).is_file() else None
    extends = re.search(r"\{%-?\s*extends[^%]*%\}", current(index))
    if had and extends and not SECTION_LIST.search(current(index)):  # without its list the page has no menu at all
        files[index]["content"] = current(index)[:extends.end()] + "\n" + had[0] + current(index)[extends.end():]
        changed.append(f"{index}: keeps the list of its sections")
    listed = SECTION_LIST.search(current(index))
    folder = module / "templates" / "fragment"
    orders = {p.name: int(m.group(1)) for p in (folder.glob("*.html") if folder.is_dir() else [])
              for m in [SECTION_LINE.match(p.read_text(encoding="utf-8", errors="replace"))] if m}
    order = max((n for name, n in orders.items() if name != "questions.html"), default=0) // 10 * 10
    for section in (ui or {}).get("sections", []):
        name, path = section["name"], f"templates/fragment/{section['name']}.html"
        if path not in files:
            continue
        label = str(section.get("label") or name).replace('"', "'")
        if listed:
            text = current(index)
            found = SECTION_LIST.search(text)
            if not re.search(rf"[\"']{re.escape(name)}[\"']", found.group(2)):
                items = re.findall(r"\([^()]*\)", found.group(2))
                last = [i for i in items if re.match(r"\(\s*[\"']questions[\"']", i)]
                items = [i for i in items if i not in last] + [f'("{name}", "{label}")'] + last
                text = text[:found.start()] + found.group(1) + ", ".join(items) + found.group(3) + text[found.end():]
                if index not in files:
                    files[index] = {"path": index, "content": text}
                    file_set["files"].append(files[index])
                files[index]["content"] = text
                changed.append(f"{index}: section '{label}' added to the menu")
        elif self_registering and not SECTION_LINE.match(current(path)):
            if f"{name}.html" in orders:  # rewritten: it keeps its place
                place = orders[f"{name}.html"]
            else:
                order += 10
                place = 900 if name == "questions" else order
            files[path]["content"] = f'{{# section: order={place} label="{label}" #}}\n' + current(path)
            changed.append(f"{path}: registered as section '{label}'")
    for path, item in files.items():
        if path.startswith("tests/") and path.endswith(".py") and TAB_COUNT.search(item.get("content") or ""):
            item["content"] = TAB_COUNT.sub(r"assertGreaterEqual(\1", item["content"])
            changed.append(f"{path}: counts at least so many tabs, since a teammate may add one")
    return changed


MARKUP = re.compile(r"\\\(.*?\\\)|\\\[.*?\\\]|\\begin\{(\w+\*?)\}.*?\\end\{\1\}|{%.*?%}|{{.*?}}|{#.*?#}|<!--.*?-->|<(script|style|code|pre)\b.*?</\2>|<[^>]*>", re.S)
POWER = re.compile(r"(?<=[A-Za-z0-9)])\^(\d{1,3}|[A-Za-z])\b")
MONEY = '<span class="tex2jax_ignore">$</span>'


def _plain_text(text: str) -> str:
    """Text of a page as a learner should read it: n^2 with its power raised, and `$` that stands for money, kept away from MathJax. As in Pandoc, `$` opens a formula only when no space follows it, and closes
    one only when no space stands before it and no digit follows."""
    out, at = [], 0
    while (start := text.find("$", at)) >= 0:
        double = text.startswith("$$", start)
        end = text.find("$$" if double else "$", start + (2 if double else 1))
        formula = end > 0 and (double or (text[start + 1:end].strip() == text[start + 1:end] != "" and "\n\n" not in text[start:end]
                                          and not text[end + 1:end + 2].isdigit()))
        out.append(POWER.sub(r"<sup>\1</sup>", text[at:start]) + (text[start:end + (2 if double else 1)] if formula else "$$" if double else MONEY))
        at = end + (2 if double else 1) if formula else start + (2 if double else 1)
    return "".join(out) + POWER.sub(r"<sup>\1</sup>", text[at:])


# Common English words that other languages do not have ("a", "in", "no" and "on" are left out).
ENGLISH_WORDS = set("the of and is to for with that it at by from this are be or not each how which when if you your one than its have does what "
                    "shows show use between both only more into after same they then their".split())
# Common words of other languages in Latin letters. Few English words alone prove nothing: short instructions, a table or a list of references have few.
OTHER_WORDS = set("de la el los las del que en un una es se por para con der die das und ist ein eine nicht mit von auf den le les des et est une dans "
                  "pour qui il di che per sono non della os dos ao uma com na het een van zijn og er det som til av att och yang dan ini untuk dari jest ve bir".split())
ENGLISH_LEAST, OTHER_LEAST, WORDS_LEAST = 0.10, 0.12, 60  # measured: English plans 0.12 and more (700), English pages 0.18 and more (122); Spanish and Vietnamese ones 0.09 and less
NOT_PROSE = {"id", "quote", "reference", "references", "source", "sources", "path", "expression", "tags", "notes"}  # names, remarks among the agents, and what the person said


UNSPACED = "[\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff]"  # Thai, Japanese, Chinese: written without spaces, so a character counts as a word


def _in_english(text: str) -> bool:
    """By the share of common English words. A short text says too little, and names or a quotation in another language do no harm."""
    words = re.findall(rf"{UNSPACED}|[^\W\d_]+", text.lower())
    if len(words) < WORDS_LEAST or sum(word in ENGLISH_WORDS for word in words) >= ENGLISH_LEAST * len(words):
        return True
    return sum(word in OTHER_WORDS or not word.isascii() for word in words) < OTHER_LEAST * len(words)


def _sentences(value) -> list[str]:
    if isinstance(value, dict):
        return [text for key, part in value.items() if key not in NOT_PROSE for text in _sentences(part)]
    if isinstance(value, list):
        return [text for part in value for text in _sentences(part)]
    if not isinstance(value, str) or value.count(" ") < 3 and not re.search(UNSPACED, value):  # a name or a label
        return []
    return [re.sub(r"\$[^$]*\$|`[^`]*`|[!-~]*[_/=(){}\\][!-~]*", " ", value)]  # without formulas and code


def plan_language(artifact) -> list[str]:
    """What the agents plan is in English, whatever language the person writes in: the module is written from it."""
    return [] if _in_english(" ".join(_sentences(artifact))) else [
        "the text is not in English: write every title, sentence, label and question of it in English (what the person said stays as they said it)"]


def _page_text(html: str) -> str:
    html = re.sub(r"(?s)<(script|style|code|pre)\b.*?</\1>|\{#.*?#\}|\{%.*?%\}|\{\{.*?\}\}|<!--.*?-->|\$\$.*?\$\$|\\\(.*?\\\)|\\\[.*?\\\]", " ", html)
    return re.sub(r"<[^>]*>|&\w+;", " ", html)


def foreign_pages(texts: dict[str, str]) -> list[str]:
    """The pages (path -> html) whose text is in another language than English."""
    return sorted(path for path, html in texts.items() if path.endswith(".html") and not _in_english(_page_text(html)))


def tidy_pages(file_set: dict) -> list[str]:
    """What a page would show as typed or typeset by mistake: "the gap between n^2 and n log n" (live, 2026-12-28), and two prices in one
    sentence ("from $1,000 to $1,629"), which MathJax reads as one formula. Returns the pages changed."""
    changed = []
    for item in file_set.get("files", []):
        text = item.get("content") or ""
        if not (item["path"].startswith("templates/") and item["path"].endswith(".html") and re.search(r"[$^]", text)) or item["path"] in PLATFORM_FILES:
            continue
        parts, at = [], 0
        for tag in MARKUP.finditer(text):
            parts += [_plain_text(text[at:tag.start()]), tag[0]]
            at = tag.end()
        new = "".join(parts) + _plain_text(text[at:])
        if new != text:
            item["content"] = new
            changed.append(item["path"])
    return changed


SMALL_PLOT = 450  # px: a plot this narrow (a square lattice, an image) keeps the size the Builder chose


def stretch_layout(file_set: dict) -> list[str]:
    """Let a new module's plots fill the page: in `tabs/`, a wide fixed-width figure becomes stretch_width, and so does a
    row or column that sets no size; the controls column gets room for its widgets' margins. Two 960px plots in a row pushed whole apps past the right edge (live HMM, 2026-12-22),
    which cost a visual round to fix each time. Returns the files changed."""
    changed = []
    for item in file_set.get("files", []):
        text = item.get("content") or ""
        if not (item["path"].startswith("tabs/") and item["path"].endswith(".py")):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        data, starts = text.encode("utf-8"), [0]
        for line in text.encode("utf-8").split(b"\n"):
            starts.append(starts[-1] + len(line) + 1)
        edits = []  # (start, end, replacement) in bytes, which is what ast's col_offset counts
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or any(k.arg is None for k in call.keywords):
                continue
            name, keywords = getattr(call.func, "id", getattr(call.func, "attr", "")), {k.arg: k for k in call.keywords}
            if "sizing_mode" in keywords:
                continue
            if name == "figure" and "width" in keywords and not {"match_aspect", "aspect_ratio"} & set(keywords):  # a board or a map keeps its shape
                width = keywords["width"]
                if not (isinstance(width.value, ast.Constant) and isinstance(width.value.value, int) and width.value.value <= SMALL_PLOT):
                    edits.append((starts[width.lineno - 1] + width.col_offset, starts[width.end_lineno - 1] + width.end_col_offset, b'sizing_mode="stretch_width"'))
            elif name == "column" and "width" in keywords and isinstance(keywords["width"].value, ast.Name) and keywords["width"].value.id == "CONTROL_WIDTH":
                # Controls as wide as their column lost their right edge under its margins in every module.
                width = keywords["width"].value
                edits.append((starts[width.end_lineno - 1] + width.end_col_offset,) * 2 + (b" + 20",))
            elif name in ("row", "column") and isinstance(call.func, ast.Name) and call.args and "width" not in keywords:
                end = starts[call.end_lineno - 1] + call.end_col_offset - 1  # before the closing bracket
                comma = b"" if data[:end].rstrip().endswith(b",") else b", "
                edits.append((end, end, comma + b'sizing_mode="stretch_width"'))
        if not edits:
            continue
        for start, end, new in sorted(edits, reverse=True):
            data = data[:start] + new + data[end:]
        try:
            ast.parse(data)
        except SyntaxError:  # never trade a working file for a wider plot
            continue
        item["content"] = data.decode("utf-8")
        changed.append(item["path"])
    return changed


SEED_NAMES = re.compile(r"seed|random_state", re.I)


def _number(node, constants: dict):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _number(node.operand, constants)
        return -value if value is not None else None
    return None


LAYOUT_LISTS = {"children", "tabs", "renderers", "select_tools", "tools"}


def _always_true(node) -> bool:
    """`... or True`, `x == x`: written as a check, but it cannot fail."""
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, ast.BoolOp):
        return (any if isinstance(node.op, ast.Or) else all)(_always_true(value) for value in node.values)
    return isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq) \
        and ast.dump(node.left) == ast.dump(node.comparators[0])


def _checks_nothing(statement) -> bool:
    if isinstance(statement, ast.Assert):
        return _always_true(statement.test)
    call = statement.value if isinstance(statement, ast.Expr) else None
    return isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "assertTrue" and bool(call.args) and _always_true(call.args[0])


def _test_facts(source: str, names: set[str]) -> dict[str, dict]:
    """For each named test function: the seeds it uses, and its statements as (code, text, numbers), with the numbers it
    takes from constants and from the file's own helpers. A line that cannot fail is left out. Unparsable source gives {}."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    constants, functions = {}, {}
    for owner in (tree, *(node for node in tree.body if isinstance(node, ast.ClassDef))):
        for node in owner.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions[node.name] = node
            value = _number(node.value, constants) if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None else None
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]) if value is not None else []:
                if isinstance(target, ast.Name):
                    constants[target.id if owner is tree else f"self.{target.id}"] = value

    def numbers(nodes, reached: frozenset = frozenset()) -> list[float]:
        found = []
        for node in nodes:
            # A position (`children[0]`, `row[2]`) says where a value is, never what is measured; a slice of data does.
            places = {id(n) for sub in ast.walk(node) if isinstance(sub, ast.Subscript) and not isinstance(sub.slice, ast.Slice)
                      for n in ast.walk(sub.slice)}
            for inner in ast.walk(node):
                value = _number(inner, constants)
                if value is not None and not isinstance(inner, ast.UnaryOp) and id(inner) not in places:
                    found.append(round(float(value), 10))
                name = (inner.func.attr if isinstance(inner.func, ast.Attribute) and getattr(inner.func.value, "id", "") in ("self", "cls")
                        else getattr(inner.func, "id", "")) if isinstance(inner, ast.Call) else ""
                if name in functions and name not in reached:
                    found += numbers(functions[name].body, reached | {name})
        return found

    found = {}
    for node in ast.walk(tree):
        if not (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names):
            continue
        seeds, lines = [], []
        for inner in ast.walk(node):
            if isinstance(inner, ast.Name) and inner.id in constants and SEED_NAMES.search(inner.id):
                seeds.append(constants[inner.id])
            if isinstance(inner, ast.keyword) and inner.arg and SEED_NAMES.search(inner.arg):
                seeds.append(_number(inner.value, constants))
            if isinstance(inner, ast.Call):
                func = inner.func.attr if isinstance(inner.func, ast.Attribute) else getattr(inner.func, "id", "")
                if (SEED_NAMES.search(func) or func in ("default_rng", "RandomState", "Random")) and inner.args:
                    seeds.append(_number(inner.args[0], constants))
            if isinstance(inner, ast.stmt) and inner is not node and not _checks_nothing(inner):
                own = [part for part in ast.iter_child_nodes(inner) if not isinstance(part, (ast.stmt, ast.excepthandler))]  # of a loop, its first line
                lines.append(("".join(map(ast.dump, own)), ast.unparse(inner).splitlines()[0][:160], tuple(sorted(numbers(own)))))
        found[node.name] = {"lines": lines, "seeds": sorted((x for x in seeds if x is not None), key=float)}
    return found


# A name with digits (L2, R^2, PC1, AC3, x0) or a dimension (3D) is read whole, so its digits are never a number.
NUMBER = re.compile(r"[^\W\d_]\w*(?:\^\d+)?|\d+D\b|(\d+(?:\.\d+)?(?:[eE]-?\d+)?)\s*(%|per ?cent\b)?")


def _number_forms(text: str) -> list[set[float]]:
    """Each number of a text in the ways it can be written: a percentage also as a fraction (15% -> 15 and 0.15)."""
    return [{float(m[1]), round(float(m[1]) / 100, 10)} if m[2] else {float(m[1])} for m in NUMBER.finditer(text or "") if m[1]]


GROUPED = re.compile(r"(?<![\d.,(\[])[1-9]\d{0,2}(?:,\d{3})+(?![\d,])")  # 10,000 steps; (1,100) is an interval


def statement_numbers(statement: str) -> set[float]:
    """The numbers a criterion states."""
    return set().union(*_number_forms(GROUPED.sub(lambda m: m[0].replace(",", ""), statement or "")))


def said_numbers(words: str) -> set[float]:
    """The numbers in a person's own words, where 0,08 can also mean 0.08."""
    return statement_numbers(words) | statement_numbers(re.sub(r"(\d),(\d)", r"\1.\2", words or ""))


def binding_numbers(criterion: dict) -> set[float]:
    """The numbers of a criterion that a repair may not change: those the person gave. A number the planner made up is an
    estimate; a live build (2026-12-28) spent 12 rounds on one of 1e-6 that nobody had asked for. `source` and `quote` are set
    by code (brief.mark_sources); a plan from before that keeps every number it states."""
    stated = statement_numbers(criterion.get("statement", ""))
    if "source" not in criterion:
        return stated
    return stated & said_numbers(criterion.get("quote", "")) if criterion["source"] == "user" else set()


def _all_numbers(source: str) -> set[float]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    return {round(float(n.value), 10) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool)}


def redesign_drops(before: str, after: str, stated: set[float]) -> list[float]:
    """A test file rewritten to measure the right quantity (a design fault) may replace its tests, but must keep every
    number the criterion states that it used: those it lost."""
    return sorted((_all_numbers(before) & stated) - _all_numbers(after))


TEST_GONE = "the test is gone"


def weakened_tests(before: str, after: str, failing: set[str], stated: set[float] = frozenset()) -> dict[str, str]:
    """{test: what was lost} for the failing criterion tests a repair changed in what they measure: removed, given another
    seed, or with a line that no longer holds a number the criterion itself states (its threshold). That is the
    developer's decision, not a repair; a test whose other numbers change (a more accurate reference, a fixed call) is an
    ordinary repair, which the Tester rules on.

    Compared line by line. Counted over the whole test, the same right correction was refused ten times because it also
    dropped a leftover `... < 1e-9 or True`, one of five uses of the tolerance (projectile motion, live, 2026-12-28); and
    a tolerance could be swapped for a looser number the test already used."""
    old, new = _test_facts(before, failing), _test_facts(after, failing)
    weakened = {}
    for name, facts in old.items():
        if name not in new:
            weakened[name] = TEST_GONE
            continue
        if facts["seeds"] != new[name]["seeds"]:
            weakened[name] = "its random seed is another one"
            continue
        kept = lambda lines, others: [line for line in lines if (line[0], line[2]) not in {(o[0], o[2]) for o in others}]
        was, now = kept(facts["lines"], new[name]["lines"]), kept(new[name]["lines"], facts["lines"])
        tied = lambda lines: Counter(n for _, _, numbers in lines for n in numbers if n in stated)
        lost = tied(was) - tied(now)
        if lost:
            text = next(text for _, text, numbers in was if set(numbers) & set(lost))
            weakened[name] = f"`{text}` is gone or no longer uses {', '.join(f'{n:g}' for n in sorted(lost))}"
    return weakened


def check_criterion_proposal(proposal: dict, failing_ids: list[str], output: str) -> list[str]:
    """The measured value must come from the real output, and only a failing criterion may be renegotiated."""
    errors = []
    if proposal["criterion_id"] not in failing_ids:
        errors.append(f"criterion_id must be one of the failing criteria: {', '.join(failing_ids)}")
    numbers = re.findall(r"-?\d+(?:\.\d+)?", proposal.get("measured", ""))
    if not numbers or not all(n in output for n in numbers):
        errors.append("measured must quote numbers that appear in the test output")
    if proposal["verdict"] == "threshold" and not proposal.get("proposed", "").strip():
        errors.append("a threshold proposal needs `proposed`")
    return errors


def unproven(test_plan: dict, qa: dict, tests: list[dict]) -> list[str]:
    """Cases reported as passed that no test checks: none is named after the case, and the evidence names none."""
    has = tests_of_cases(testable_cases(test_plan), {t["name"]: t.get("doc", "") for t in tests})
    names, said = {t["name"] for t in tests}, {r["case_id"]: r for r in qa["results"] if r["status"] == "passed"}
    return [case for case, named in has.items() if case in said and not named and not names & set(re.findall(r"\btest_?\w*", said[case]["evidence"]))]


BAD = ("FAIL", "ERROR", "timeout", "unexpected success")  # results of a test that did not pass


def settle_cases(test_plan: dict, qa: dict, tests: list[dict], own: set[str] | None = None) -> bool:
    """The status of each planned case is that of the tests named after it, whatever the Tester wrote: "not run" stood beside a test that had
    passed, and "blocked" over builds that worked (audit, 2026-12-29). `own`: the tests that may belong to this plan (a feature's T1 is not the
    T1 of the module it extends). Returns whether anything was changed."""
    status: dict[str, str] = {}
    for test in tests:  # of two tests of one name, the worse one
        if own is None or test["name"] in own:
            status[test["name"]] = test["status"] if status.get(test["name"], "ok") == "ok" or test["status"] in BAD else status[test["name"]]
    named = tests_of_cases(test_plan.get("cases", []), {t["name"]: t.get("doc", "") for t in tests if t["name"] in status})
    by_test, before = {case["id"] for case in testable_cases(test_plan)}, [dict(entry) for entry in qa["results"]]
    reported = {entry["case_id"] for entry in qa["results"]}
    qa["results"] += [{"case_id": case, "status": "not_run", "evidence": "left out of the report"} for case, of in named.items() if of and case not in reported]
    for entry in qa["results"]:
        of = named.get(entry["case_id"]) or [name for name in dict.fromkeys(re.findall(r"\btest\w*", entry["evidence"])) if name in status and entry["status"] == "passed"]
        if any(status[name] in BAD for name in of):
            now = "failed"
        elif of and all(status[name] == "ok" for name in of):  # what the browser showed is not for a test to deny
            now = "passed" if entry["case_id"] in by_test or entry["status"] != "failed" else "failed"
        else:
            now = "not_run" if of or entry["status"] == "blocked" else entry["status"]
        if now != entry["status"]:
            entry.update(status=now, **({"evidence": ", ".join(f"{name}: {status[name]}" for name in of[:6])} if of else {}))
    return qa["results"] != before


def check_qa(test_plan: dict, qa: dict, tests: list[dict] | None = None) -> list[str]:
    errors: list[str] = []
    if tests and (without := unproven(test_plan, qa, tests)):
        errors.append(f"results: no test is named after {', '.join(without)}. Write the whole name of the test that shows it into `evidence`, or report not_run")
    reported = {r["case_id"] for r in qa["results"]}
    for case in test_plan["cases"]:
        if case["id"] not in reported:
            errors.append(f"results: no result for test case {case['id']}")
    return errors


def render_build_summary(task_spec: dict, qa: dict | None, files: list[str], checks: dict, version: str, points: int = 0) -> str:
    """User-facing result of a build, written by code from evidence rather than by a model. `points`: what is listed as not right yet."""
    lines = [f"Build {version}: {len(files)} files written. Automated checks: {'PASSED' if checks['passed'] else 'every test passes, but a plot or table is hard to read' if checks.get('hard_to_read') else 'FAILED'}."]
    if qa:
        label = {"passed": "passed", "failed": "FAILED", "blocked": "blocked", "not_run": "not run"}
        lines.append("")
        lines.append("Evidence per test case:")
        for result in qa["results"]:
            lines.append(f"- {result['case_id']}: {label[result['status']]} — {result['evidence']}")
        for defect in qa["defects"]:
            lines.append(f"- DEFECT [{defect['severity']}] {defect['actual']} (expected: {defect['expected']})")
        open_cases = [r["case_id"] for r in qa["results"] if r["status"] == "not_run"]
        if checks["passed"] and not points and open_cases:
            lines.append(f"{'' if qa['defects'] else 'Nothing failed. '}{len(open_cases)} planned check(s) have no test yet ({', '.join(open_cases)}): try them by hand, or ask for their tests to be added.")
    lines += ["", "Tell me what to change (layout, labels, colours, plots, defaults) and the Builder will edit the module and re-run the checks."]
    return "\n".join(lines)
