---
name: page-design
description: The learner's page around the app: which sections, in what order, and what each one teaches (after the SINDy module).
owner: designer
---
# Page design

The page is a navigation bar of sections above a light-blue band where the chosen section shows, with the interactive app below it. The platform's design kit draws the shell; you decide the sections and what each says.

**Sections, in this order** (2 to 7; `name` is a lowercase file name, `label` the short nav text):
- `storyline` (label "About"), always first: the question the module answers in one sentence, the problem in plain words, the method as 3 to 5 numbered steps, two or three "why it matters" points, and a link down to the app.
- `method` (label: the name of the method THIS module teaches, in one to three words, such as "True period" for a module on pendulum periods; "Method" when it has none): the science with equations, from the idea to what each hyperparameter changes. Equations in LaTeX between `\( \)` or `\[ \]`, in headings, cards and answers too: a command such as `\sqrt` outside them shows as typed.
- One guide per tab that needs explaining (`train`, `test`...): what each control does and how to read each plot, in the tab's order.
- `questions` (label "Questions"), always last: 4 to 10 check-your-understanding questions grouped by step, each with a short answer revealed on click. Ask about what learners will see in the plots (why the error grows, why extrapolation fails), not definitions. Leave it out only when the user asked for no questions, and say so in `left_out`.

**Adding to an existing module.** One new section for the whole feature, named after it (label: the feature's short name), holding its idea, how to use its tab and two or three questions. Do not add a second storyline, method or questions page, and do not rewrite the existing ones.

**Writing.** Address the learner ("you"), short paragraphs, one idea each, bold only key terms. Every claim about a result comes from the module's own behaviour; never invent a number.

**Outline, not prose.** For each section give 3 to 8 outline points; the Builder writes the HTML with the kit's classes (`sv-page`, `sv-hero`, `sv-steps`, `sv-cards`, `sv-equation`, `sv-qa`).
