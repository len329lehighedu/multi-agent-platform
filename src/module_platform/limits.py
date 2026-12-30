"""Tests that miss a limit by a little, where the limit is the platform's own guess from before anything ran.

29 live failures asked more than the method, the grid or the sample size can give, and an engine even got a special case to
satisfy one of them (2026-12-29). The way out, a changed test that the Tester approves, came after repairs of code that was
right. So the Tester is asked first (build._limits_first); this module finds such tests and writes a corrected limit into them."""

from __future__ import annotations

import ast
import math
import re

from .artifacts import binding_numbers, said_numbers, tests_of_cases

NEAR = 10  # times the limit: a real defect is most often further off
_NUMBER = r"(?:np\.float(?:64|32)\()?(-?\d+(?:\.\d+)?(?:e[-+]?\d+)?)\)?"
ORDER = re.compile(rf"{_NUMBER} not (less|greater) than (?:or equal to )?{_NUMBER}(?![\w.])")
APART = re.compile(rf"{_NUMBER} != {_NUMBER} within (?:(\d+) places|{_NUMBER} delta) \({_NUMBER} difference\)")
ORDERED = {"assertLess": "less", "assertLessEqual": "less", "assertGreater": "greater", "assertGreaterEqual": "greater"}

WORDED = {word: str(number) for number, word in enumerate("one two three four five six seven eight nine ten".split(), 1)} | {"half a": "0.5", "a": "1"}
RAISED = str.maketrans("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b", "0123456789-")


def _in_digits(words: str) -> str:
    """"One percent" and "10^-3" as 1% and 1e-3: a limit the user gave in such a way is not ours to correct."""
    words = re.sub(rf"\b({'|'.join(WORDED)})[ -]+(?=per ?cent)", lambda m: WORDED[m[1].lower()] + " ", words or "", flags=re.I)
    return re.sub(r"\b10\s*(?:\^|\*\*)?\s*[({]?(-\d+)[)}]?", r"1e\1", words.translate(RAISED))


def _constant(node) -> float | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _constant(node.operand)
        return None if value is None else -value
    return float(node.value) if isinstance(node, ast.Constant) and type(node.value) in (int, float) else None


def _place(source: str, test: str, kind: str, limit: float) -> tuple[ast.Call, ast.expr] | None:
    """The one assertion of the test that writes this limit out, and where in it. A limit that is worked out, comes from a constant
    other tests share, or stands there twice is left to a repair."""
    try:
        function, = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == test]
    except (SyntaxError, ValueError):  # not one such test: two classes may each have a test of this name
        return None
    found = []
    for call in [n for n in ast.walk(function) if isinstance(n, ast.Call)]:
        name = getattr(call.func, "attr", "")
        if ORDERED.get(name) == kind and len(call.args) >= 2:
            found += [(call, call.args[1])] if _constant(call.args[1]) == limit else []
        elif kind in ("places", "delta") and name == "assertAlmostEqual":
            given = next((k.value for k in call.keywords if k.arg == kind), call.args[2] if kind == "places" and len(call.args) > 2 else None)
            if given is None and kind == "places" and limit == 7 and len(call.args) == 2 and not any(k.arg == "delta" for k in call.keywords):
                found.append((call, None))
            elif given is not None and _constant(given) == limit:
                found.append((call, given))
    return found[0] if len(found) == 1 else None


def near(tests: list[dict], sources: dict[str, str], spec: dict, plan: dict, words: str, far: bool = False) -> list[dict]:
    """The failing `tests` (records of run_checks) that miss an estimated limit by less than NEAR times: {"test", "path", "kind", "measured",
    "limit"}. `sources`: the test files that may be corrected. `words`: all the user wrote; a number they gave is never an estimate. `far`: also
    those that miss it by more."""
    given, found = said_numbers(_in_digits(words)), []
    cases, criteria = plan.get("cases", []), {c["id"]: c for c in spec.get("acceptance_criteria", [])}
    for test in tests:
        path = next((p for p in sources if p.removesuffix(".py").split("/")[-1] == str(test.get("where", "")).split(".")[0]), None)
        if test.get("status") != "FAIL" or path is None:
            continue
        of = tests_of_cases(cases, {test["name"]: test.get("doc", "")})
        ids = {i for case in cases if of[case["id"]] for i in case.get("criterion_ids", [])} | {
            i for i in criteria if re.search(rf"(?<![A-Za-z0-9]){re.escape(i)}(?![A-Za-z0-9])", f"{test['name'].replace('_', ' ')} {test.get('doc', '')}", re.I)}
        if any(binding_numbers({**criteria[i], **{key: _in_digits(criteria[i].get(key, "")) for key in ("statement", "quote")}}) for i in ids if i in criteria):
            continue
        order, apart = ORDER.search(str(test.get("error", ""))), APART.search(str(test.get("error", "")))
        if order:
            kind, measured, limit = order[2], float(order[1]), float(order[3])
            written = limit
        elif apart:
            kind, measured = "places" if apart[3] else "delta", float(apart[5])
            written = float(apart[3] or apart[4])
            limit = 0.5 * 10 ** -written if kind == "places" else written
        else:
            continue
        if limit == 0 or not far and not 1 / NEAR <= measured / limit <= NEAR or given & {round(written, 10), round(limit, 10), round(limit * 100, 10)}:
            continue
        if _place(sources[path], test["name"], kind, written):
            found.append({"test": test["name"], "path": path, "kind": kind, "measured": measured, "limit": limit, "written": written})
    return found


def moved(source: str, miss: dict, right) -> str | None:
    """The test file with the limit the Tester worked out; None when that one is no number, no wider, still missed, or not near the old one."""
    if isinstance(right, bool) or not isinstance(right, (int, float)) or not math.isfinite(right):
        return None
    right = float(f"{right:g}")  # as it is written below
    greater = miss["kind"] == "greater"
    if not (right < miss["limit"] and right <= miss["measured"] if greater else right > miss["limit"] and right >= miss["measured"]) or not 1 / NEAR / 2 <= right / miss["limit"] <= NEAR * 2:
        return None
    place = _place(source, miss["test"], miss["kind"], miss["written"])
    if place is None:
        return None
    call, given = place
    lines = source.encode("utf-8").splitlines(keepends=True)
    at = lambda line, column: sum(map(len, lines[:line - 1])) + column
    data, new = b"".join(lines), f"{right:g}"
    if miss["kind"] != "places":
        start, end = at(given.lineno, given.col_offset), at(given.end_lineno, given.end_col_offset)
    else:  # places say how many digits agree: the difference allowed is said as a delta
        call.args, call.keywords = call.args[:2], [*(k for k in call.keywords if k.arg != "places"), ast.keyword("delta", ast.Constant(right))]
        start, end, new = at(call.lineno, call.col_offset), at(call.end_lineno, call.end_col_offset), ast.unparse(call)
    return (data[:start] + new.encode("utf-8") + data[end:]).decode("utf-8")
