"""Guided setup: the brief the user and the platform agree on before anything is planned.

Most people start with one line and do not know what they could ask for, so the agents used to guess. A run created with
`"setup": true` first gets a brief: what the topic is about, features to choose from, and questions with a recommended
answer. The user answers, asks for another round, or confirms; planning starts from the confirmed brief.

The model writes the brief; code keeps it. Choices the user made are carried from round to round here, never by the
model, and a "the user said so" without the user's words becomes an assumption. The whole state is in the run's events
(the data of `brief.proposed` is the full brief), so a restart loses nothing.

What the model is told is one file, config/agents/guided-setup.md. The contract is docs/api-contract.md, "Guided setup".
"""

from __future__ import annotations

from copy import deepcopy
import json
import re
import time
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

from . import artifacts as checks
from . import healing
from .domain import Message, RunRecord, RunStatus
from .providers.base import ModelRequest
from .skills import estimate_tokens
from .workspaces import file_index, module_files, provided_files, provided_files_note

if TYPE_CHECKING:
    from .workflow import PlanningWorkflow

ASKER, MANAGER = "researcher", "project_manager"  # the Researcher knows the subject; its tier is the strong model
ARTIFACT = "setup_brief"
MAX_ROUNDS = 3
THIN_WORDS = 40  # a request this short leaves nearly every decision open
MAX_FEATURES, MAX_QUESTIONS, MAX_FOLLOW_UPS, MAX_LINES = 12, 10, 6, 8
SHARED = 2  # features one criterion may stand for alone; more, and passing it says little about any of them
LEVELS = ("core", "recommended", "advanced")
LEVEL_WORDS = {"must": "core", "essential": "core", "basic": "core", "required": "core", "optional": "advanced", "extra": "advanced"}
IN_THE_FORM = re.compile(r"^(other|others|something else|not sure|i('m| am) not sure|(i )?(don.?t|do not) know.*|none of (these|the above))$", re.I)

FORMAT = """
Reply with one JSON object and nothing else:
{"message": "plain text for the user", "artifact": <the brief described below>}
The `artifact` has these fields (`?` = optional):
"""


# -- reading a run ------------------------------------------------------------

def _last(run: RunRecord, *types: str):
    return next((e for e in reversed(run.events) if e.type in types), None)


def _planning(run: RunRecord) -> bool:
    return any(e.type == "workflow.started" for e in run.events)


def in_setup(run: RunRecord) -> bool:
    """The run was created for a guided setup and planning has not started."""
    created = _last(run, "run.created")
    return bool(created and created.data.get("setup")) and not _planning(run)


def _proposed_with_answers(run: RunRecord) -> tuple[dict | None, list[dict]]:
    """The last brief proposed, and what the user sent on it since (a round that is still being written has one)."""
    event = _last(run, "brief.proposed")
    if event is None:
        return None, []
    return event.data, [e.data for e in run.events if e.type == "brief.answered" and e.sequence > event.sequence]


def latest(run: RunRecord) -> dict | None:
    """The brief as the API shows it: the confirmed one, or the last one proposed with every choice the user has sent."""
    agreed = confirmed(run)
    if agreed is not None:
        return agreed
    brief, replies = _proposed_with_answers(run)
    if replies:
        brief = deepcopy(brief)
        for reply in replies:
            _keep_choices(brief, reply)
    return brief


def is_open(run: RunRecord) -> bool:
    return in_setup(run) and _last(run, "brief.proposed") is not None


def confirmed(run: RunRecord) -> dict | None:
    event = _last(run, "brief.confirmed")
    return event.data["brief"] if event else None


def _carried(run: RunRecord) -> dict:
    """The open brief with the answers of a round that a restart cut short applied to it."""
    brief, replies = _proposed_with_answers(run)
    for reply in replies:
        brief = apply(brief, reply)
    return brief


# -- the user's choices -------------------------------------------------------

def read_reply(payload: dict, brief: dict) -> dict:
    """The body of POST /runs/{id}/brief, checked against the open brief. A wrong id is refused rather than dropped:
    a choice that vanishes silently is worse than an error."""
    action = str(payload.get("action", "")).strip()
    if action not in ("confirm", "refine"):
        raise ValueError("action must be confirm or refine")
    features, answers, other = (payload.get(name) or {} for name in ("features", "answers", "other"))
    unsure = payload.get("unsure") or []
    if not isinstance(features, dict) or not all(isinstance(v, bool) for v in features.values()):
        raise ValueError("features must map feature ids to true or false")
    if not isinstance(answers, dict) or not isinstance(other, dict) or not isinstance(unsure, list):
        raise ValueError("answers and other must map question ids to answers, and unsure must be a list of question ids")
    known = {f["id"] for f in brief["features"]}
    asked = {q["id"]: q for q in [*brief["settled"], *brief["questions"]]}
    unknown = [i for i in features if i not in known] + [str(i) for i in [*answers, *other, *unsure] if str(i) not in asked]
    if unknown:
        raise ValueError(f"this brief has no {', '.join(unknown)}")
    picked, own = {}, {key: _text(value, 500) for key, value in other.items() if _text(value)}
    for key, value in answers.items():
        values = list(dict.fromkeys(_text(v, 500) for v in (value if isinstance(value, list) else [value]) if _text(v)))
        options = {o["value"] for o in asked[key].get("options", [])}
        if values:
            picked[key] = [v for v in values if v in options]
            words = [v for v in values if v not in options]  # an answer that is no option is the user's own
            if words and key not in own:
                own[key] = "; ".join(words)
    notes = str(payload.get("notes") or "").strip()[:4000]
    for key, text in own.items():  # an earlier console repeated these answers in the notes
        notes = re.sub(rf"^My answer to .{re.escape(asked[key]['question'])}.: {re.escape(text)}$", "", notes, flags=re.M).strip()
    return {"action": action, "features": features, "answers": {k: v for k, v in picked.items() if v}, "unsure": list(dict.fromkeys(map(str, unsure))),
            "other": own, "notes": notes}


def _keep_choices(brief: dict, reply: dict) -> None:
    """Record what the user sent in the brief itself (`answers`, `other`, `unsure`, each feature's `selected`)."""
    for feature in brief["features"]:
        feature["selected"] = reply["features"].get(feature["id"], feature["selected"])
    for key in {*reply["answers"], *reply["other"]}:
        for name in ("answers", "other"):
            brief[name].pop(key, None)
            if key in reply[name]:
                brief[name][key] = reply[name][key]
    brief["unsure"] = list(reply["unsure"])


def _decided(question: dict, picked: list[str], own: str = "") -> dict:
    """A question with its answer. The form comes with the recommendation picked, so an answer equal to it is recorded as
    the recommendation: the user kept it, but did not say it."""
    labels = {o["value"]: o["label"] for o in question.get("options", [])}
    mine = bool(own) or (bool(picked) and set(picked) != set(question.get("recommended", [])))
    values = picked if picked or own else question["recommended"]
    return {**question, "values": values, "own": own, "answer": "; ".join([labels.get(v, v) for v in values] + ([own] if own else [])),
            "source": "user" if mine else "recommended"}


def apply(brief: dict, reply: dict) -> dict:
    """The brief with the user's choices in it: answered questions become settled, a question left alone takes the
    recommendation (labelled as such), and one the user is unsure about stays open until the brief is confirmed."""
    brief = deepcopy(brief)
    confirm, answers, other, unsure = reply["action"] == "confirm", reply["answers"], reply["other"], reply["unsure"]
    _keep_choices(brief, reply)
    settled, still_open = [], []
    for item in brief["settled"]:
        if item["id"] in unsure and item.get("options") and not confirm:
            still_open.append({k: v for k, v in item.items() if k not in ("values", "own", "answer", "source", "said")})
        elif item["id"] in answers or item["id"] in other:
            settled.append(_decided(item, answers.get(item["id"], []), other.get(item["id"], "")))
        else:
            settled.append(item)
    for question in brief["questions"]:
        if question["id"] not in unsure:
            settled.append(_decided(question, answers.get(question["id"], []), other.get(question["id"], "")))
        elif confirm:
            settled.append(_decided(question, []))
        else:
            still_open.append(question)
    # A confirmed brief keeps its last questions, for a form that shows what was asked; `settled` has every decision.
    brief.update(settled=settled, questions=brief["questions"] if confirm else still_open, complete=confirm or not still_open,
                 status="confirmed" if confirm else "proposed", changes=[])
    return brief


# -- tidying what the model wrote ---------------------------------------------

def _key(text) -> str:
    """How titles and questions are compared: case, spacing and punctuation do not matter (any alphabet)."""
    return re.sub(r"\W+", "_", str(text or "").casefold()).strip("_")


def _text(value, limit: int = 600) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def _words(title: str) -> set[str]:
    return {word for word in _key(title).split("_") if len(word) > 3}


def _items(raw, name: str) -> list:
    value = raw.get(name)
    return value if isinstance(value, list) else []


def _lines(raw, name: str) -> list[str]:
    return list(dict.fromkeys(filter(None, (_text(item, 300) for item in _items(raw, name)))))[:MAX_LINES]


def stated(said: str, text: str) -> bool:
    """Whether the quoted words are the user's: found as written, or nearly all of them used."""
    quoted, words = re.findall(r"\w+", said.casefold()), re.findall(r"\w+", text.casefold())
    if not quoted:
        return False
    if f" {' '.join(quoted)} " in f" {' '.join(words)} ":
        return True
    return len(quoted) > 2 and sum(word in set(words) for word in quoted) / len(quoted) >= 0.8


def _next_id(prefix: str, taken: set[str]) -> str:
    numbers = [int(m.group(1)) for m in (re.fullmatch(rf"{prefix}(\d+)", str(t)) for t in taken) if m]
    fresh = f"{prefix}{max(numbers, default=0) + 1}"
    taken.add(fresh)
    return fresh


def _options(raw: dict) -> list[dict]:
    options, taken = [], set()
    for item in _items(raw, "options"):
        item = item if isinstance(item, dict) else {"label": item}
        label = _text(item.get("label")) or _text(item.get("value"))
        if not label or IN_THE_FORM.match(label.rstrip(".")):  # every question has free text and "I don't know yet" already
            continue
        value = _key(item.get("value") or label)[:40] or f"option_{len(options) + 1}"
        if value in taken:
            if any(_key(o["label"]) == _key(label) for o in options):
                continue
            value = f"{value}_{len(options) + 1}"
        taken.add(value)
        options.append({"value": value, "label": label, "explain": _text(item.get("explain"))})
    return options[:8]


def _question(raw, changes: list[str]) -> dict | None:
    """One question in the contract's shape, or None when it cannot be asked (no text, or nothing to choose from)."""
    if not isinstance(raw, dict) or len(_text(raw.get("question"))) < 5:
        changes.append("dropped a question without text")
        return None
    question, options = _text(raw["question"]), _options(raw)
    wanted = raw.get("recommended")
    wanted = [_text(w) for w in (wanted if isinstance(wanted, list) else [wanted]) if _text(w)]
    by_name = {**{_key(o["label"]): o["value"] for o in options}, **{o["value"]: o["value"] for o in options}}
    recommended = []
    for want in wanted:
        value = by_name.get(_key(want)) or by_name.get(_key(want)[:40])
        if value is None and len(options) < 8:  # it recommends something it did not list: make it an option
            value = _key(want)[:40] or f"option_{len(options) + 1}"
            options.append({"value": value, "label": want, "explain": ""})
            by_name[value] = value
            changes.append(f"'{question[:60]}': added the recommended answer '{want[:60]}' to the options")
        if value and value not in recommended:
            recommended.append(value)
    if not options:
        changes.append(f"dropped '{question[:60]}': it has no options")
        return None
    if not recommended:
        recommended = [options[0]["value"]]
        changes.append(f"'{question[:60]}': nothing was recommended, so its first option is")
    return {"id": _text(raw.get("id"), 20), "group": _text(raw.get("group"), 60) or "Your module", "question": question,
            "why": _text(raw.get("why")), "options": options, "recommended": recommended,
            # Two recommendations for one decision only make sense when both can hold.
            "multiple": raw.get("multiple") is True or len(recommended) > 1,
            **({"settles": [str(i) for i in _items(raw, "settles")]} if _items(raw, "settles") else {})}


def _level(raw) -> str:
    text = _key(raw)
    return next((level for level in LEVELS if level in text), None) or next((v for k, v in LEVEL_WORDS.items() if k in text), "recommended")


def _merge_features(raw: dict, before: dict | None, notes: str, have: set[str], changes: list[str]) -> list[dict]:
    """Earlier features stay as the user set them; the model may reword them and add new ones."""
    features = deepcopy(before["features"]) if before else []
    taken = {f["id"] for f in features}
    for item in _items(raw, "features"):
        item = item if isinstance(item, dict) else {"title": item}
        title = _text(item.get("title"), 120)
        if not title:
            continue
        why = _text(item.get("why"), 300)
        same = next((f for f in features if _key(f["title"]) == _key(title)), None)
        if same is None and before:
            # Its id with a title that shares a word is a rewording; its id on something else entirely is a new feature.
            same = next((f for f in features if f["id"] == item.get("id") and _words(f["title"]) & _words(title)), None)
        if same is not None:
            if not before:
                changes.append(f"dropped the repeated feature '{title}'")
                continue
            same.update(title=title, **({"why": why} if len(why) > 2 else {}))
            if isinstance(item.get("selected"), bool) and item["selected"] != same["selected"] and stated(_text(item.get("said")), notes):
                same["selected"] = item["selected"]
            continue
        if _key(title) in have:
            changes.append(f"dropped '{title}': the module already has it")
            continue
        level = _level(item.get("level"))
        features.append({"id": _next_id("F", taken), "title": title, "why": why if len(why) > 2 else title, "level": level,
                         "selected": item.get("selected") is True or level != "advanced"})
    while len(features) > MAX_FEATURES:
        extra = next((f for f in reversed(features) if not f["selected"]), None)
        if extra is None and before:
            break  # the user chose them all
        extra = extra or features[-1]
        features.remove(extra)
        changes.append(f"dropped the feature '{extra['title']}': at most {MAX_FEATURES}")
    return features


def tidy(raw, before: dict | None, said_by_user: str, notes: str = "", size: dict | None = None,
         have: set[str] = frozenset()) -> tuple[dict | None, list[str], list[str]]:
    """The model's brief merged with what the user already decided: (brief, what to ask the model to improve, changes made).

    Whatever has one clear reading is fixed here instead of spending a repair call on it."""
    if not isinstance(raw, dict):
        return None, ["artifact: a setup_brief object is required (reply with one JSON object that has an `artifact` field)"], []
    size, changes, weak = size or {}, [], []
    before = deepcopy(before)
    settled = deepcopy(before["settled"]) if before else []
    waiting = deepcopy(before["questions"]) if before else []  # what the user is unsure about
    taken = {i["id"] for i in settled + waiting}
    assumptions = _lines(raw, "assumptions")

    for item in _items(raw, "settled"):
        if not isinstance(item, dict) or not _text(item.get("question")) or not _text(item.get("answer")):
            continue
        question, answer, said = _text(item["question"]), _text(item["answer"]), _text(item.get("said"))
        earlier = next((s for s in settled if s["id"] == item.get("id") or _key(s["question"]) == _key(question)), None)
        if earlier is not None:
            if stated(said, notes):  # the user's note changes an earlier choice
                earlier.update(answer=answer, values=[], own=answer, source="user", said=said)
                before["answers"].pop(earlier["id"], None)
                before["other"][earlier["id"]] = answer
        elif stated(said, said_by_user):
            settled.append({"id": _next_id("S", taken), "group": _text(item.get("group"), 60) or "Your request", "question": question,
                            "answer": answer, "values": [], "own": answer, "source": "request", "said": said})
        else:
            assumptions.append(f"{question} {answer}")
            changes.append(f"'{question[:60]}' is an assumption: the request does not say it")

    questions, again, repeated = [], [], []
    for item in _items(raw, "questions"):
        question = _question(item, changes)
        if question is None:
            continue
        if any(_key(q["question"]) == _key(question["question"]) for q in again + questions):
            changes.append(f"dropped the repeated question '{question['question'][:60]}'")
            continue
        unsure = next((q for q in waiting if q["id"] == question["id"] or _key(q["question"]) == _key(question["question"])), None)
        if unsure is not None:
            waiting.remove(unsure)
            question["id"] = unsure["id"]
            again.append(question)
            continue
        decided = next((s for s in settled if _key(s["question"]) == _key(question["question"])), None)
        if decided is None and question["id"]:
            decided = next((s for s in settled if s["id"] == question["id"]), None)
        if decided is not None:
            vague = decided["source"] == "user" and bool(decided["own"])
            if _key(decided["question"]) == _key(question["question"]) and not vague:
                repeated.append(decided["id"])
                continue
            question.setdefault("settles", [decided["id"]])  # a follow-up on an answer the user already gave
        question["id"] = _next_id("Q", taken)
        questions.append(question)
    if repeated:
        changes.append(f"dropped questions already decided: {', '.join(repeated)}")
    for question in waiting:
        weak.append(f"questions: the user is unsure about {question['id']} ('{question['question'][:80]}'): return it with id {question['id']}, "
                    "explained in simpler words with an example from their topic")
    questions = waiting + again + questions  # what the user is unsure about comes first and is never cut
    limit = max(MAX_FOLLOW_UPS if before else size.get("questions", (0, MAX_QUESTIONS))[1], len(waiting) + len(again))
    if len(questions) > limit:
        changes.append(f"kept the first {limit} of {len(questions)} questions")
        questions = questions[:limit]
    known = {s["id"] for s in settled}
    for question in questions:
        if "settles" in question:
            question["settles"] = [i for i in question["settles"] if i in known]
            if not question["settles"]:
                del question["settles"]

    features = _merge_features(raw, before, notes, have, changes)
    least_features, least_questions = size.get("features", (1, 0))[0], size.get("questions", (0, 0))[0]
    if len(features) < least_features:
        weak.append(f"features: propose at least {least_features} (now {len(features)})")
    if len(questions) < least_questions:
        weak.append(f"questions: the request leaves most decisions open, so ask at least {least_questions} (now {len(questions)})")
    news = [{"text": _text(item.get("text"), 300), "why": _text(item.get("why"), 300)} for item in _items(raw, "changes")
            if isinstance(item, dict) and _text(item.get("text"))] if before else []
    before = before or {}
    brief = {"round": before.get("round", 0) + 1, "status": "proposed", "complete": not questions,
             "topic": _text(raw.get("topic"), 160) or before.get("topic", ""),
             "understanding": _text(raw.get("understanding"), 900) or before.get("understanding", ""),
             "features": features, "questions": questions, "settled": settled, "changes": news[:MAX_LINES],
             # The user's choices so far; a question that was explained again is a fresh one, not still "unsure".
             "answers": before.get("answers", {}), "other": before.get("other", {}), "unsure": [q["id"] for q in waiting],
             "assumptions": list(dict.fromkeys(assumptions))[:MAX_LINES] or before.get("assumptions", []),
             "out_of_scope": _lines(raw, "out_of_scope") or before.get("out_of_scope", [])}
    return brief, weak, changes


# -- what planning gets from the confirmed brief ------------------------------

WHOSE = {"user": "the user's choice", "request": "said in the request", "recommended": "recommended, and the user kept it"}


def compact(brief: dict) -> str:
    """The confirmed brief for the planning agents, in a few hundred tokens."""
    questions = {s["id"]: s["question"] for s in brief["settled"]}
    lines = ["Confirmed brief. The user agreed to it before planning; build on it and do not ask about it again.",
             f"Topic: {brief['topic']}", f"The lesson: {brief['understanding']}", "Features to build:"]
    lines += [f"- {f['id']} {f['title']}: {f['why']}" for f in brief["features"] if f["selected"]] or ["- (none chosen)"]
    left_out = [f["title"] for f in brief["features"] if not f["selected"]]
    if left_out:
        lines.append(f"Offered and not wanted (leave out): {'; '.join(left_out)}")
    if brief["settled"]:
        lines.append("Decisions:")
    for item in brief["settled"]:
        over = [questions[i] for i in item.get("settles", []) if i in questions]
        lines.append(f"- {item['question']} {item['answer']} ({WHOSE[item['source']]}"
                     + (f"; where they differ this goes before: {' / '.join(over)}" if over else "") + ")")
    if brief["assumptions"]:
        lines.append("Assumptions the user saw: " + "; ".join(brief["assumptions"]))
    if brief["out_of_scope"]:
        lines.append("Out of scope: " + "; ".join(brief["out_of_scope"]))
    return "\n".join(lines)


ASK_ONLY_CONFLICTS = ("The confirmed brief settles the user's side: do not ask about anything in it or that a sensible reading of it answers. "
                      "Ask exactly one question (and set artifact to null) only if two confirmed points cannot both hold, or a number in "
                      "them cannot be reached; name the two points and recommend a way out. Otherwise set question to null and return the artifact.")
MAP_FEATURES = ("The task_spec also needs `feature_criteria`: for every feature to build, its id (F1...) and the ids of the acceptance "
                "criteria that show it is there.")


def _selected(brief: dict) -> list[dict]:
    return [f for f in brief["features"] if f["selected"]]


def link_features(brief: dict, task_spec: dict) -> None:
    """Put `feature_criteria` in its shape: known features and criteria only, each with the feature's title so later
    readers need no brief. Accepts a plain {"F1": ["AC1"]} too."""
    raw = task_spec.get("feature_criteria")
    if isinstance(raw, dict):
        raw = [{"feature_id": key, "criterion_ids": value} for key, value in raw.items()]
    criteria = [c.get("id") for c in _items(task_spec, "acceptance_criteria") if isinstance(c, dict)]
    linked: dict[str, list[str]] = {}
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            ids = item.get("criterion_ids")
            ids = ids if isinstance(ids, list) else [ids]
            linked.setdefault(str(item.get("feature_id")), []).extend(i for i in ids if i in criteria)
    task_spec["feature_criteria"] = [{"feature_id": f["id"], "feature": f["title"], "criterion_ids": list(dict.fromkeys(linked[f["id"]]))}
                                     for f in _selected(brief) if linked.get(f["id"])]


def feature_gaps(brief: dict, task_spec: dict) -> list[str]:
    """What to ask the Project Manager for: chosen features no criterion checks, or that only share one with many others."""
    linked = {item["feature_id"]: item["criterion_ids"] for item in task_spec["feature_criteria"]}
    names = {f["id"]: f"{f['id']} '{f['title']}'" for f in _selected(brief)}
    missing = [name for fid, name in names.items() if fid not in linked]
    gaps = [f"feature_criteria: no acceptance criterion for {name}: add one that says what the learner sees or does, and list it"
            for name in missing]
    alone: dict[str, list[str]] = {}
    for fid, ids in linked.items():
        if len(ids) == 1:
            alone.setdefault(ids[0], []).append(names[fid])
    gaps += [f"feature_criteria: {cid} alone stands for {', '.join(found)}: give each its own criterion, so passing it shows that feature"
             for cid, found in alone.items() if len(found) > SHARED]
    # One line per problem reaches the agent, and only the first few lines do: put the missing ones into one when many.
    return ([f"feature_criteria: no acceptance criterion for {', '.join(missing)}: add one for each that says what the learner sees or "
             "does, and list it"] + gaps[len(missing):]) if len(missing) > 3 else gaps


def add_criteria(brief: dict, task_spec: dict) -> list[str]:
    """Write the criterion for a chosen feature the Project Manager left out even when asked, so no choice is lost."""
    linked = {item["feature_id"] for item in task_spec["feature_criteria"]}
    taken = {c["id"] for c in task_spec["acceptance_criteria"]}
    added = []
    for feature in _selected(brief):
        if feature["id"] in linked:
            continue
        cid = _next_id("AC", taken)
        task_spec["acceptance_criteria"].append({"id": cid, "verification": "ui_contract_test",
                                                 "statement": f"The learner can use '{feature['title']}' in the module: {feature['why']}"})
        task_spec["feature_criteria"].append({"feature_id": feature["id"], "feature": feature["title"], "criterion_ids": [cid]})
        added.append(f"{cid}: {feature['title']}")
    return added


def persons_words(run: RunRecord) -> str:
    """Everything the person said or agreed to before the plan: the goal, their messages, and the confirmed setup."""
    agreed = confirmed(run)
    chosen = [f"{item['question']} {item['answer']}" for item in agreed["settled"]] + [f["title"] for f in _selected(agreed)] if agreed else []
    return "\n".join([run.goal, *(m.content for m in run.messages if m.role == "user"), *chosen])


def mark_sources(task_spec: dict, said: str) -> None:
    """Write on each criterion whether it is the person's (`source`: "user", with their words in `quote`) or the planner's.
    Code decides: the agent's quote counts only when the person really wrote it, numbers included. A number of theirs that the
    agent did not quote is looked up too, since it must stay as they gave it."""
    theirs = checks.said_numbers(said)
    for criterion in task_spec["acceptance_criteria"]:
        statement, quote = criterion["statement"], criterion.pop("quote", None) or ""
        quotes = [quote] if stated(quote, said) and checks.said_numbers(quote) <= theirs else []
        missing = checks.statement_numbers(statement) & theirs - checks.said_numbers(" ".join(quotes))
        for sentence in re.split(r"(?<=[.!?;])\s+|\n", said) if missing else []:
            found = checks.said_numbers(sentence) & missing
            # "3 tabs" is no source for "3 significant digits": a small whole number also needs a word in common.
            if found and (any(n > 9 or n % 1 for n in found) or _words(sentence) & _words(statement)):
                quotes.append(sentence.strip())
                missing -= found
        criterion["source"] = "user" if quotes else "planner"
        if quotes:
            criterion["quote"] = " ... ".join(quotes)


def feature_report(run: RunRecord, known: dict, qa: dict | None, tests: list[dict] | None) -> list[dict]:
    """For each feature the user chose: whether it is there and how that was checked, read from the criteria, the test
    plan's cases and the Tester's results (or, without a QA report, the tests named after those cases)."""
    from .build import case_test_name  # build imports workflow, which imports this module

    agreed = confirmed(run)
    if agreed is None:
        return []
    linked = {item["feature_id"]: item["criterion_ids"] for item in known.get("task_spec", {}).get("feature_criteria", [])}
    results = {r["case_id"]: r for r in (qa or {}).get("results", [])}
    report = []
    for feature in _selected(agreed):
        criteria = linked.get(feature["id"], [])
        checked = []
        for case in known.get("test_plan", {}).get("cases", []):
            if not set(case.get("criterion_ids", [])) & set(criteria):
                continue
            found = results.get(case["id"])
            if found is None and qa is None:
                stem = case_test_name(case["id"])
                named = [t for t in tests or [] if t["name"] == stem or t["name"].startswith(stem + "_")]
                if named:
                    found = {"status": "passed" if all(t["status"] == "ok" for t in named) else "failed", "evidence": ", ".join(t["name"] for t in named)}
            checked.append({"case_id": case["id"], "status": found["status"] if found else "not_run", "evidence": found["evidence"] if found else ""})
        states = {c["status"] for c in checked}
        status = "partly" if {"passed", "failed"} <= states else "there" if "passed" in states else "not_working" if "failed" in states else "not_checked"
        report.append({"id": feature["id"], "title": feature["title"], "status": status, "criterion_ids": criteria, "checked_by": checked})
    return report


def render_features(report: list[dict]) -> str:
    """The build summary's lines on the features the user chose."""
    lines = ["The features you chose:"]
    for item in report:
        criteria = ", ".join(item["criterion_ids"]) or "no criterion"
        shown = [c for c in item["checked_by"] if c["status"] == ("failed" if item["status"] in ("partly", "not_working") else "passed")]
        evidence = "; ".join(f"{c['case_id']}: {_text(c['evidence'], 160)}" for c in shown[:2])
        lines.append(f"- {item['title']}: " + {
            "there": f"built, and {'tests check' if len(shown) > 1 else 'a test checks'} it ({', '.join(c['case_id'] for c in shown[:4]) or criteria})",
            "partly": f"built, but a check fails: {evidence}",
            "not_working": f"does not work yet: {evidence}",
            "not_checked": "built, but no test tried it; look at it yourself in the Module tab",
        }[item["status"]])
    return "\n".join(lines)


# -- the setup conversation ---------------------------------------------------

class GuidedSetup:
    """Runs the rounds of a brief on top of the planning workflow (its providers, store and one-worker-per-run claim)."""

    def __init__(self, workflow: PlanningWorkflow, prompt: Path):
        self.w = workflow
        self.prompt = Path(prompt)

    # -- entry points ------------------------------------------------------

    def chat(self, run_id: str, content: str) -> RunRecord:
        """A chat message during the setup: the first one asks for the brief, a later one is a note on it."""
        if is_open(self.w.orchestrator.store.get(run_id)):
            return self.answer(run_id, {"action": "refine", "notes": content})
        self.w.claim(run_id)
        try:
            run = self.w.orchestrator.store.get(run_id)
            if not in_setup(run) or is_open(run):
                raise ValueError("this run's setup has moved on; reload it")
            self._check_provider(run)
            run = self.w.orchestrator.receive_message(run_id, content)
            run.append_event("brief.started", {"round": 1})
            self._start(run, self._prepare, (run_id, None, None))
        except Exception:
            self.w.release(run_id)
            raise
        return run

    def answer(self, run_id: str, payload: dict) -> RunRecord:
        """POST /runs/{id}/brief: `confirm` starts planning, `refine` asks for the next round."""
        self.w.claim(run_id)
        try:
            run = self.w.orchestrator.store.get(run_id)
            if not is_open(run):
                raise ValueError("this run has no open brief")
            before = _carried(run)
            reply = read_reply(payload, before)
            self._check_provider(run)
            if reply["notes"]:
                run = self.w.orchestrator.receive_message(run_id, reply["notes"])
            run.append_event("brief.answered", {"round": before["round"], **reply})
            after = apply(before, reply)
            if reply["action"] == "confirm":
                run.append_event("brief.confirmed", {"round": after["round"], **{k: reply[k] for k in ("features", "answers", "unsure", "other", "notes")},
                                                     "brief": after})
                self.w.begin(run)
                self._start(run, self.w._execute, (run_id, 0))
            elif before["round"] >= MAX_ROUNDS:
                self._reopen(run, after, f"That was the last of {MAX_ROUNDS} rounds. Your choices and notes are kept and go to the team with "
                                         "the brief; confirm it to start the plan.")
                self.w.release(run_id)
            else:
                self._start(run, self._prepare, (run_id, after, reply))
        except Exception:
            self.w.release(run_id)
            raise
        return run

    def recover(self) -> None:
        """After a restart: a setup that was waiting for the model has no worker any more, so give it back to the user.
        One that another running platform on the same data is working on is left alone."""
        server = self.w.orchestrator.store.server
        for run in self.w.orchestrator.store.list():
            if run.status != RunStatus.ACTIVE or not in_setup(run):
                continue
            event = _last(run, "brief.started", "brief.proposed", "brief.answered")
            if server.alive(run.process):
                continue
            if event and event.type == "brief.answered":
                self._reopen(run, _carried(run), "The platform was restarted before the next round was ready. Your choices are kept: ask for "
                                                 "another round, or confirm the brief to start the plan.")
            elif event and event.type == "brief.started":
                run.status = RunStatus.AWAITING_USER
                run.append_message(Message.create("agent", "The platform was restarted before the setup was ready. Send any message and I start it again.", agent_id=MANAGER))
                self.w.orchestrator.store.save(run)

    # -- one round ---------------------------------------------------------

    def _check_provider(self, run: RunRecord) -> None:
        provider = self.w._provider_id(run)
        if provider not in self.w.providers:
            raise ValueError(f"provider is not available: {provider}")

    def _start(self, run: RunRecord, target, args: tuple) -> None:
        run.status = RunStatus.ACTIVE
        self.w.orchestrator.store.save(run)
        Thread(target=target, args=args, daemon=True).start()

    def _reopen(self, run: RunRecord, brief: dict, text: str) -> None:
        """Give the brief back with the user's choices in it and no new round."""
        run.append_message(Message.create("agent", text, agent_id=MANAGER))
        run.append_event("brief.proposed", brief)
        run.status = RunStatus.AWAITING_USER
        self.w.orchestrator.store.save(run)

    def _prepare(self, run_id: str, before: dict | None, reply: dict | None) -> None:
        """Worker: the next brief, or a way on without it. A setup never ends a run: it exists to help the user."""
        from .workflow import StoppedByUser  # workflow imports this module

        planning = False
        try:
            self._round_healing(run_id, before, reply)
        except StoppedByUser:
            self.w.stopped(run_id)
        except Exception as error:
            run = self.w.orchestrator.store.get(run_id)
            run.append_event("brief.skipped", {"round": before["round"] + 1 if before else 1, "reason": str(error)[:400]})
            if before is not None:
                self._reopen(run, before, "I could not prepare another round this time. Your choices are kept: confirm the brief to start the "
                                          "plan, or ask again.")
            else:
                run.append_message(Message.create("agent", "I could not prepare the setup questions this time, so the team plans straight from "
                                                           "your request. You still see the plan before anything is built.", agent_id=MANAGER))
                self.w.begin(run)
                self.w.orchestrator.store.save(run)
                planning = True
                self.w._execute(run_id, 0)  # releases the run
        finally:
            if not planning:
                self.w.release(run_id)

    def _round_healing(self, run_id: str, before: dict | None, reply: dict | None) -> None:
        note = ""
        for turn in range(healing.AUTO_RETRIES + 1):
            try:
                return self._round(run_id, before, reply, note)
            except Exception as error:
                if turn == healing.AUTO_RETRIES or not healing.retryable(error):
                    raise
                note = healing.note(error)
                self.w._emit(run_id, "workflow.retried", {"step": "setup", "agent_id": ASKER, "auto": True, "error": str(error)[:400],
                                                          **({"note": note} if note else {})})
                healing.pause(error, turn)

    def _round(self, run_id: str, before: dict | None, reply: dict | None, note: str) -> None:
        from .workflow import ArtifactRejected, _add_usage, parse_agent_reply  # workflow imports this module

        run = self.w.orchestrator.store.get(run_id)
        said = "\n".join([run.goal, *(m.content for m in run.messages if m.role == "user")])
        size = self._size(run, said, before)
        system = self._system(run, before, size)
        messages = [{"role": "user", "content": (note + "\n\n" if note else "") + self._context(run, before, reply)}]
        have = {_key(title) for title in self._built_features(run)}
        self.w._emit(run_id, "agent.started", {"agent_id": ASKER, "step": "setup", "skills": ["guided-setup"], "references": [],
                                               "prompt_tokens_est": estimate_tokens(system)})
        usage, started, kept = {}, time.monotonic(), None
        for attempt in (1, 2):
            response = self.w.providers[self.w._provider_id(run)].generate(ModelRequest(
                run_id, ASKER, system, tuple(messages),
                metadata={"json": True, "tier": "strong", "key": ARTIFACT, "project_id": run.project_id, "round": size["round"]}))
            _add_usage(usage, response.usage)
            answer = parse_agent_reply(response)
            raw = answer["artifact"]
            if raw is None and isinstance(response.structured_output, dict) and "features" in response.structured_output:
                raw = response.structured_output  # the brief itself, without the message around it
                answer["message"] = _text(raw.get("understanding"))
            brief, weak, changes = tidy(raw, before, said, reply["notes"] if reply else "", size, have)
            errors = weak if brief is None else self.w.schemas.validate(ARTIFACT, brief)
            if not errors:
                kept = (brief, answer["message"], changes)  # good enough to use, even when a second try asks for more
            if not errors and (not weak or attempt == 2):
                break
            self.w._emit(run_id, "artifact.rejected", {"agent_id": ASKER, "name": ARTIFACT, "attempt": attempt, "errors": (errors or weak)[:8],
                                                       "path": self.w._keep_rejected(run_id, ARTIFACT, attempt, raw)})
            messages += [{"role": "assistant", "content": response.text},
                         {"role": "user", "content": "The brief failed these checks. Return the full corrected JSON object.\n- " + "\n- ".join((errors or weak)[:8])}]
        if kept is None:
            self.w._emit(run_id, "agent.billed", {"agent_id": ASKER, "step": "setup", "artifact": ARTIFACT, "usage": usage, "outcome": "rejected"})
            raise ArtifactRejected(f"{ARTIFACT} rejected after repair: {'; '.join(errors[:3])}")
        brief, message, changes = kept
        run = self.w.orchestrator.store.get(run_id)
        if changes:
            run.append_event("artifact.tidied", {"agent_id": ASKER, "name": ARTIFACT, "changes": changes[:12]})
        count = len(brief["questions"])
        closing = ("Nothing is open: confirm the brief to start the plan." if not count else
                   f"{count} question{'s' if count > 1 else ''} in the Brief tab. Leave any of them and I use my recommendation.")
        run.append_message(Message.create("agent", f"{message}\n\n{closing}", agent_id=ASKER))
        run.append_event("agent.completed", {"agent_id": ASKER, "step": "setup", "artifact": ARTIFACT, "usage": usage, "attempts": attempt,
                                             "latency_ms": int((time.monotonic() - started) * 1000)})
        run.append_event("brief.proposed", brief)
        run.status = RunStatus.AWAITING_USER
        self.w.orchestrator.store.save(run)

    # -- what the model reads ----------------------------------------------

    @staticmethod
    def _size(run: RunRecord, said: str, before: dict | None) -> dict:
        """How much this round should bring. A short request leaves most decisions open; an addition to a module, few."""
        words = max(len(run.goal.split()), *(len(m.content.split()) for m in run.messages if m.role == "user"), 0) if run.messages else len(run.goal.split())
        thin, addition = words <= THIN_WORDS, run.kind == "feature"
        size = {"round": before["round"] + 1 if before else 1, "words": words, "thin": thin}
        if before:
            return {**size, "features": (1, MAX_FEATURES), "questions": (0, MAX_FOLLOW_UPS)}
        return {**size, "features": (2, 6) if addition else (6, MAX_FEATURES),
                "questions": ((3, 5) if addition else (6, MAX_QUESTIONS)) if thin else (0, 5 if addition else MAX_QUESTIONS)}

    def _system(self, run: RunRecord, before: dict | None, size: dict) -> str:
        """The prompt file's introduction and the sections this round needs."""
        intro, *rest = re.split(r"^## ", self.prompt.read_text(encoding="utf-8").strip(), flags=re.M)
        sections = {part.split("\n", 1)[0].strip(): part.split("\n", 1)[1].strip() for part in rest}
        wanted = [("Next round" if before else "Short request" if size["thin"] else "Detailed request")]
        wanted += ["Last round"] if size["round"] == MAX_ROUNDS else []
        wanted += ["Adding to an existing module"] if run.kind == "feature" else []
        values = {"words": size["words"], "round": size["round"], "rounds": MAX_ROUNDS, "questions_max": size["questions"][1],
                  "questions": "{} to {}".format(*size["questions"]), "features": "{} to {}".format(*size["features"])}
        round_ = "\n\n".join(f"## {name}\n\n{sections[name]}" for name in wanted)
        for name, value in values.items():
            round_ = round_.replace("{" + name + "}", str(value))
        return f"{intro.strip()}\n\n{FORMAT.strip()}\n{self.w.schemas.describe(ARTIFACT)}\n\n{round_}"

    def _context(self, run: RunRecord, before: dict | None, reply: dict | None) -> str:
        users = [m.content for m in run.messages if m.role == "user"]
        request = users[0] if users else run.goal
        parts = []
        if run.kind == "feature":
            parts.append(self._module_note(run))
        elif run.module_path:
            note = provided_files_note(Path(run.module_path), provided_files(run)).strip()
            parts += [note] if note else []
        parts.append(f"The user's request:\n{request}" + (f"\n(project goal: {run.goal})" if run.goal.strip() != request.strip() else ""))
        if before is None:
            if len(users) > 1:  # sent again after a restart
                parts.append("They added:\n" + "\n".join(f"- {u}" for u in users[1:]))
        else:
            parts.append(self._so_far(before, reply or {}))
        parts.append("Reply in English with the JSON object described in your instructions.")
        return "\n\n".join(parts)

    @staticmethod
    def _so_far(before: dict, reply: dict) -> str:
        """The brief with the user's choices, as text: what is decided, what they are unsure about, what they wrote."""
        lines = [f"Topic: {before['topic']}", "Features they want: " + ("; ".join(f"{f['id']} {f['title']}" for f in before["features"] if f["selected"]) or "none"),
                 "Features they do not want: " + ("; ".join(f"{f['id']} {f['title']}" for f in before["features"] if not f["selected"]) or "none"),
                 "Decided so far:"]
        lines += [f"- {s['id']} {s['question']} -> {s['answer']} ({WHOSE[s['source']]})" for s in before["settled"]] or ["- nothing yet"]
        if before["questions"]:
            lines.append("They are unsure about these; come back to each with the same id:")
            lines += [json.dumps({k: q[k] for k in ("id", "group", "question", "why", "options", "recommended", "multiple")}, ensure_ascii=False)
                      + (f" (they typed: {before['other'][q['id']]})" if q["id"] in before["other"] else "") for q in before["questions"]]
        if before["assumptions"]:
            lines.append("Your assumptions so far: " + "; ".join(before["assumptions"]))
        if reply.get("notes"):
            lines.append(f"Their notes in this round:\n{reply['notes']}")
        return "\n".join(lines)

    def _earlier(self, run: RunRecord) -> list[RunRecord]:
        return [r for r in reversed(self.w.orchestrator.store.list())
                if r.project_id == run.project_id and r.id != run.id and any(e.type == "build.completed" for e in r.events)]

    def _built_features(self, run: RunRecord) -> list[str]:
        if run.kind != "feature":
            return []
        return [f["title"] for r in self._earlier(run) for f in _selected(confirmed(r) or {"features": []})]

    def _module_note(self, run: RunRecord) -> str:
        """What the module already is, so the setup asks about the addition only."""
        from .workflow import condense

        earlier, module = self._earlier(run), Path(run.module_path)
        lines = ["The existing module."]
        if earlier:
            lines += ["Built so far:"] + [f"- {r.goal[:300]}" for r in earlier]
        for r in earlier:
            known = self.w.artifacts(r)
            if "task_spec" in known:
                lines.append(f"Written for: {known['task_spec']['learner_audience']}; data: {known['task_spec']['data']['description']}")
            if "ui_spec" in known:
                lines.append("Tabs, controls and plots: " + json.dumps(condense("ui_spec", known["ui_spec"])["tabs"], ensure_ascii=False, separators=(",", ":")))
        if module_files(module):
            lines += ["Files:", file_index(module, limit=60)]
        return "\n".join(lines)[:12000]
