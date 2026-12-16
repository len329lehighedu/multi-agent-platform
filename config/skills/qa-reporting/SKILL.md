---
name: qa-reporting
description: Evidence-based QA statuses, defect format and the readiness verdict.
owner: tester
---
# QA reporting

Each case result is `passed`, `failed`, `blocked` or `not_run`. `passed` requires evidence: the exact command and the relevant output, or a measured number with its tolerance. Opinion is not evidence. A test the case map names for a case, reported `ok`, is that evidence: mark the case `passed` and cite the test; you need not see its assertions or numbers. `not_run` is only for a case no test exercises. Lines from the platform's check hook are the app's own error messages, not defects by themselves.

**Defects.** One per root cause: `id`, `severity` (`blocker`, `major`, `minor`), `owner` (`builder` for structure, UI or performance; `researcher` for scientific or method errors; `project_manager` for ambiguous requirements), the trigger, `expected` and `actual`.

**Verdict.**
- `ready_for_review` only if every mandatory criterion has a passed case. A `minor` defect (a look the Designer would polish) is listed but never changes the verdict.
- `needs_repair` if any mandatory case failed and repair budget remains.
- `blocked` if a mandatory case cannot run. A `manual` criterion (a person reads the pages) never blocks: give its steps; the developer does them in review.

The platform's own browser check, when it is given, is evidence for browser cases (cite what it saw), and the Designer's screenshot review for a layout or description check. A mandatory criterion that is unverified blocks readiness; do not downgrade it. After a repair, re-run the failing cases and close defects only on new evidence.

Never edit application code and never relax a criterion. When the capability is missing (for example no browser), say so and give reproducible manual steps.
