---
name: intake-and-scoping
description: Turn a user request into a task_spec with testable acceptance criteria; decide when a question is allowed.
owner: project_manager
---
# Intake and scoping

Produce a `task_spec` that the Researcher, Builder and Tester can work from without reading the chat.

**Stack is fixed:** a Bokeh app embedded in a Flask page whose sections (storyline, about, questions) teach around it. Default capabilities are `train`, `test`, `predict`. Do not reopen the stack.

**Objectives** are observable ("explain why a fitted equation does or does not generalize"), not "understand X". One to three objectives.

**Tags** drive which reference material later agents receive. Choose only the ones that truly apply.

**Acceptance criteria** (up to 8). Each is atomic, observable and has an ID (`AC1`...) and one verification method: `unit_test`, `ui_contract_test`, `browser_check`, `scientific_oracle`, `manual`. For a new module, or a change to what is computed, include: (a) a scientific correctness check using `scientific_oracle`; (b) invalid input shows a visible error and never crashes; (c) all tabs build and every control callback runs; (d) description pages match the controls. A change to the display only (layout, labels, colours, axes, a plot that looks wrong) gets one to three criteria on what the person will see and what must stay as it is: no scientific criterion and no accuracy limit. Never write a criterion you cannot map to a verification method.

**Whose criterion.** When it comes from the user, copy their exact words, numbers included, into `quote`. Leave `quote` out of what you add yourself; the plan then shows it as an estimate. Add a number only when the check needs one, with a wide margin. A curve drawn from points misses a formula's peak, zero or end point by up to one step: never ask it for formula accuracy (such as 1e-6); compare at the drawn points, or allow 1% or more.

**Questions.** Ask at most ONE question, and only if the answer changes the data source, the required output, or an acceptance criterion. Otherwise record an assumption in `assumptions` and continue. Never ask about methods, packages or layout.

**A confirmed brief** (when one is given) was agreed with the user before planning, and it replaces guessing. Take the audience, data, depth and scope from its decisions, and copy its assumptions. Do not ask about anything it settles; the one question is then only for two confirmed points that cannot both hold, naming both. Every feature to build gets its own criterion that says what the learner sees or does (one may stand for at most two features; up to 14 criteria are fine then), listed in `feature_criteria` as `{"feature_id": "F1", "criterion_ids": ["AC3"]}`. Features the user left out stay out.

**Budget.** Set `constraints.max_train_seconds` from the audience (interactive learners: 20 or less) and `budget.max_repair_cycles` to 2 unless the user said otherwise.

Do not choose the algorithm. If the user named one, record it as a constraint in `constraints.notes`.

Never change a number the user stated (a threshold, a range, a default) on your own. If it looks unreachable or inconsistent, that is the one question to ask, with the reason and a proposed value; do not move it into assumptions.
